"""데스크톱 앱의 기본 창."""

import logging
from pathlib import Path

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QApplication, QMainWindow

from desktop.animations.frames import loadFrames
from desktop.animations.presentation import OverlayPresentation
from desktop.overlay_window import OverlayWindow
from desktop.system.do_not_disturb import DoNotDisturbState
from desktop.widgets.news_card import NewsCard, openArticle
from desktop.widgets.news_hover import NewsHover
from shared.schemas import NextItem

WINDOW_TITLE = "뉴스 시각화"
WINDOW_SIZE = (800, 600)
_LOGGER = logging.getLogger(__name__)


class MainWindow(QMainWindow):
    """뉴스 시각화 앱의 메인 창."""

    overlayControlsChanged = Signal()

    def __init__(self) -> None:
        """메인 창을 초기화하고 숨겨진 오버레이를 준비한다."""
        super().__init__()
        self.setWindowTitle(WINDOW_TITLE)
        self.resize(*WINDOW_SIZE)
        self._closeToTray = False
        self._dnd = DoNotDisturbState()
        self._hasPendingInitialOverlay = False
        self._overlayWindow = OverlayWindow()
        # 독립 창인 오버레이는 앱이 종료될 마지막 창을 결정하지 않는다.
        self._overlayWindow.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self._presentation = OverlayPresentation(self._overlayWindow, self)
        self._presentation.finished.connect(self.hideOverlay)
        self._article: NextItem | None = None
        self._newsCard = NewsCard()
        self._newsCard.openRequested.connect(self._openCurrentArticle)
        self._newsHover = NewsHover(self._overlayWindow, self._newsCard, self)
        self._newsHover.hoverChanged.connect(self._setHoverPaused)

        app = QApplication.instance()
        assert app is not None
        app.aboutToQuit.connect(self._closeOverlay)

    @property
    def overlayWindow(self) -> OverlayWindow:
        """현재 관리 중인 오버레이를 반환한다."""
        return self._overlayWindow

    @property
    def newsCard(self) -> NewsCard:
        """현재 오버레이에 연결된 뉴스 카드를 반환한다."""
        return self._newsCard

    def canShowOverlay(self) -> bool:
        """트레이에서 오버레이 표시를 선택할 수 있는지 반환한다."""
        return self._dnd.canShowOverlay() and not self._overlayWindow.isVisible()

    def canHideOverlay(self) -> bool:
        """현재 오버레이나 자동 복구 대기 상태를 숨길 수 있는지 반환한다."""
        return (
            self._overlayWindow.isVisible()
            or self._dnd.hasPendingRestore()
            or self._hasPendingInitialOverlay
        )

    def showInitialOverlay(self) -> None:
        """개발용 첫 표시를 요청하고 전체화면이면 해제까지 기다린다."""
        if self._dnd.isFullscreen():
            self._hasPendingInitialOverlay = True
            self.overlayControlsChanged.emit()
        else:
            self.showOverlay()

    def showOverlay(self) -> None:
        """전체화면 상태를 확인한 뒤 기존 오버레이를 표시한다."""
        if self.canShowOverlay():
            self._hasPendingInitialOverlay = False
            self._presentation.start()
            self._overlayWindow.show()

    def hideOverlay(self) -> None:
        """오버레이를 숨기고 예정된 자동 복구를 취소한다."""
        isRestoreCancelled = self.canHideOverlay() and not self._overlayWindow.isVisible()
        self._hasPendingInitialOverlay = False
        self._dnd.cancelOverlayRestoration()
        self._overlayWindow.hide()
        self._presentation.stop()
        if isRestoreCancelled:
            self.overlayControlsChanged.emit()

    @Slot(bool)
    def setFullscreen(self, isActive: bool) -> None:
        """전체화면 진입·해제에 맞춰 기존 오버레이를 숨기거나 복구한다."""
        isVisible = self._dnd.setFullscreen(isActive, self._overlayWindow.isVisible())
        if not isActive and self._hasPendingInitialOverlay:
            self.showOverlay()
            return
        if isVisible is None:
            self.overlayControlsChanged.emit()
        elif isVisible:
            self._presentation.resume()
            self._overlayWindow.show()
        else:
            self._presentation.pause()
            self._overlayWindow.hide()

    def toggleOverlay(self) -> None:
        """오버레이를 전환하거나 전체화면 중 자동 복구를 취소한다."""
        if self.canHideOverlay():
            self.hideOverlay()
        else:
            self.showOverlay()

    def isNewsDisplayPaused(self) -> bool:
        """앱 실행 중 뉴스 이미지 갱신을 일시정지했는지 반환한다."""
        return self._dnd.isNewsDisplayPaused()

    def pauseNewsDisplay(self) -> None:
        """현재 오버레이를 유지한 채 새로운 뉴스 이미지 갱신을 막는다."""
        self._dnd.setNewsDisplayPaused(True)

    def resumeNewsDisplay(self) -> None:
        """이후에 들어오는 뉴스 이미지 갱신을 허용한다."""
        self._dnd.setNewsDisplayPaused(False)

    def updateNewsImage(self, imagePath: str | Path) -> bool:
        """GUI 스레드에서 이미지를 적용하면 True, 일시정지 중이면 False를 반환한다."""
        if self.isNewsDisplayPaused():
            return False
        self._overlayWindow.setImage(imagePath)
        self._presentation.useStaticImage()
        self._article = None
        self._newsHover.setArticle(None)
        return True

    def updateNewsFrames(self, directory: str | Path, article: NextItem | None = None) -> bool:
        """유효한 프레임 세트를 적용하고 읽기 실패 시 기존 표시를 유지한다."""
        if self.isNewsDisplayPaused():
            return False
        try:
            frames = loadFrames(directory)
        except (OSError, ValueError) as error:
            _LOGGER.warning("오버레이 프레임 세트를 불러오지 못했습니다: %s", error)
            return False
        self._presentation.setFrames(frames)
        self._article = article
        self._newsHover.clear()
        self._newsHover.setArticle(article)
        if self._overlayWindow.isVisible():
            self._presentation.start()
        return True

    def setCloseToTray(self, enabled: bool) -> None:
        """트레이로 다시 열 수 있는 동안 메인 창만 숨기도록 한다."""
        self._closeToTray = enabled

    def closeEvent(self, event: QCloseEvent) -> None:
        """메인 창을 숨기고 트레이가 꺼져 있으면 오버레이도 닫는다."""
        super().closeEvent(event)
        if event.isAccepted() and not self._closeToTray:
            self._closeOverlay()

    @Slot()
    def _closeOverlay(self) -> None:
        """종료 시 표시 예약과 오버레이 리소스를 정리한다."""
        self._hasPendingInitialOverlay = False
        self._dnd.cancelOverlayRestoration()
        self._presentation.stop()
        self._newsHover.close()
        self._newsCard.close()
        self._overlayWindow.closeIfNeeded()

    @Slot(bool)
    def _setHoverPaused(self, isHovered: bool) -> None:
        """전체화면 복구 대기 중에는 카드 닫기가 재생을 재개하지 않게 한다."""
        if self._overlayWindow.isVisible() and not self._dnd.isFullscreen():
            self._presentation.setHoverPaused(isHovered)

    @Slot()
    def _openCurrentArticle(self) -> None:
        """사용자가 누른 카드의 원문을 열고 실패하면 카드에 알린다."""
        if self._article is not None:
            self._newsCard.setOpenError(not openArticle(self._article.url))
