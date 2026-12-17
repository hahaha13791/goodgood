"""데스크톱 앱의 기본 창."""

import logging
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QApplication, QMainWindow

from desktop.animations.frames import loadFrames
from desktop.animations.presentation import OverlayPresentation
from desktop.feed.recent_news import RecentNewsStore
from desktop.overlay_window import OverlayWindow
from desktop.settings.settings_dialog import SettingsDialog
from desktop.settings.settings_store import (
    CONFIG_PATH,
    DEFAULT_SETTINGS,
    AppSettings,
    appDisplayAction,
    saveSettings,
)
from desktop.system.do_not_disturb import DoNotDisturbState, ForegroundState
from desktop.widgets.news_card import NewsCard, openArticle
from desktop.widgets.news_hover import NewsHover
from shared.config import SERVER_URL
from shared.schemas import NextItem

WINDOW_TITLE = "뉴스 시각화"
WINDOW_SIZE = (800, 600)
_LOGGER = logging.getLogger(__name__)


class MainWindow(QMainWindow):
    """뉴스 시각화 앱의 메인 창."""

    overlayControlsChanged = Signal()
    idleDetectionEnabledChanged = Signal(bool)
    newsDisplayEnded = Signal(object, bool)
    newsArticleOpened = Signal(object)
    # 실제로 표시한 기사의 로컬 기록을 저장했을 때 알린다.
    recentNewsChanged = Signal()

    def __init__(
        self,
        settings: AppSettings = DEFAULT_SETTINGS,
        *,
        configPath: Path = CONFIG_PATH,
        serverUrl: str = SERVER_URL,
        recentNews: RecentNewsStore | None = None,
    ) -> None:
        """메인 창을 초기화하고 숨겨진 오버레이를 준비한다."""
        super().__init__()
        self.setWindowTitle(WINDOW_TITLE)
        self.resize(*WINDOW_SIZE)
        self._appSettings = settings
        self._configPath = configPath
        self._serverUrl = serverUrl
        self._recentNews = recentNews
        self._settingsDialog: SettingsDialog | None = None
        self._closeToTray = False
        self._dnd = DoNotDisturbState()
        self._foregroundState = ForegroundState()
        self._hasPendingInitialOverlay = False
        self._overlayWindow = OverlayWindow()
        self._overlayWindow.frameAvailabilityChanged.connect(self.overlayControlsChanged)
        # 독립 창인 오버레이는 앱이 종료될 마지막 창을 결정하지 않는다.
        self._overlayWindow.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self._presentation = OverlayPresentation(
            self._overlayWindow, self, screenId=settings.overlay_screen_id
        )
        self._presentation.finished.connect(self._finishNewsDisplay)
        self._article: NextItem | None = None
        self._scheduledArticle: NextItem | None = None
        self._newsCard = NewsCard()
        self._newsCard.openRequested.connect(self._openCurrentArticle)
        self._newsHover = NewsHover(
            self._overlayWindow, self._newsCard, self, displayWorkArea=self._presentation.workArea
        )
        self._newsHover.hoverChanged.connect(self._setHoverPaused)
        self._presentation.workAreaChanged.connect(self._newsHover.refreshPosition)
        if not settings.show_over_other_windows:
            self._setShowOverOtherWindows(False)

        app = QApplication.instance()
        assert app is not None
        app.aboutToQuit.connect(self._closeOverlay)
        app.aboutToQuit.connect(self._closeSettingsDialog)
        self._syncOverlayRestrictions()

    @property
    def appSettings(self) -> AppSettings:
        """저장에 성공해 현재 앱에 적용된 설정을 반환한다."""
        return self._appSettings

    @Slot()
    def showSettings(self) -> None:
        """메인 창이 숨겨져 있어도 설정 팝업을 하나만 연다."""
        if self._settingsDialog is None:
            dialog = SettingsDialog(self._appSettings, serverUrl=self._serverUrl)
            dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            dialog.settingsRequested.connect(self._saveAppSettings)
            dialog.finished.connect(self._clearSettingsDialog)
            self._settingsDialog = dialog

        self._settingsDialog.showNormal()
        self._settingsDialog.raise_()
        self._settingsDialog.activateWindow()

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
        return (
            self._appSettings.display_enabled
            and self._dnd.canShowOverlay()
            and self._overlayWindow.hasFrame()
            and not self._overlayWindow.isVisible()
        )

    def canHideOverlay(self) -> bool:
        """현재 오버레이나 자동 복구 대기 상태를 숨길 수 있는지 반환한다."""
        return (
            self._overlayWindow.isVisible()
            or self._dnd.hasPendingRestore()
            or self._hasPendingInitialOverlay
        )

    def canRequestNews(self) -> bool:
        """현재 설정과 방해 금지 상태에서 새 기사를 요청할 수 있는지 반환한다."""
        return (
            self._appSettings.display_enabled
            and self._dnd.canShowOverlay()
            and not self.isNewsDisplayPaused()
        )

    def showInitialOverlay(self) -> None:
        """개발용 첫 표시를 요청하고 자동 숨김이 풀릴 때까지 기다린다."""
        if not self._appSettings.display_enabled or not self._overlayWindow.hasFrame():
            return
        if not self._dnd.canShowOverlay():
            self._hasPendingInitialOverlay = True
            self.overlayControlsChanged.emit()
        else:
            self.showOverlay()

    def showOverlay(self) -> None:
        """현재 표시 제한을 확인한 뒤 기존 오버레이를 표시한다."""
        if self.canShowOverlay():
            self._hasPendingInitialOverlay = False
            self._presentation.start()
            self._overlayWindow.show()

    def hideOverlay(self) -> None:
        """시스템 정리 시 오버레이를 닫고 노출로 기록하지 않는다."""
        self._endOverlay(isShown=False)

    @Slot()
    def dismissOverlay(self) -> None:
        """사용자가 직접 닫으면 표시했던 기사를 노출로 기록한다."""
        self._endOverlay(isShown=True)

    @Slot()
    def _finishNewsDisplay(self) -> None:
        """노출 시간이 끝난 기사도 봤음으로 처리한다."""
        self._endOverlay(isShown=True)

    def _endOverlay(self, *, isShown: bool) -> None:
        article, self._scheduledArticle = self._scheduledArticle, None
        isRestoreCancelled = self.canHideOverlay() and not self._overlayWindow.isVisible()
        self._hasPendingInitialOverlay = False
        self._dnd.cancelOverlayRestoration()
        self._overlayWindow.hide()
        self._presentation.stop()
        if article is not None:
            self._presentation.useStaticImage()
            self._overlayWindow.clearFrame()
            self._article = None
            self._newsHover.setArticle(None)
            self.newsDisplayEnded.emit(article, isShown)
        if isRestoreCancelled:
            self.overlayControlsChanged.emit()

    @Slot(bool)
    def setFullscreen(self, isActive: bool) -> None:
        """다른 전면 앱 정보는 유지하면서 전체화면 상태만 갱신한다."""
        self._foregroundState = replace(self._foregroundState, isFullscreen=isActive)
        self._syncOverlayRestrictions()

    @Slot(object)
    def setForegroundState(self, state: ForegroundState) -> None:
        """전면 앱, 전체화면과 자리 비움 상태를 적용한다."""
        if state.isOwnWindow:
            # 앱 자체 창이 앞에 있어도 세션의 자리 비움은 계속 반영한다.
            if state.isInputIdle == self._foregroundState.isInputIdle:
                return
            state = replace(self._foregroundState, isInputIdle=state.isInputIdle)
        self._foregroundState = state
        self._syncOverlayRestrictions()

    def _syncOverlayRestrictions(self) -> None:
        """자동 숨김과 복구를 한 번 반영하고 트레이와 조회 상태를 갱신한다."""
        state = self._foregroundState
        isAppBlocked = appDisplayAction(self._appSettings, state.executablePath) == "hide"
        isVisible = self._dnd.setRestrictions(
            isFullscreen=state.isFullscreen,
            isAppBlocked=isAppBlocked,
            isOverlayVisible=self._overlayWindow.isVisible(),
            isInputIdle=self._appSettings.idle_detection_enabled and state.isInputIdle,
        )
        if self._dnd.canShowOverlay() and self._hasPendingInitialOverlay:
            self._hasPendingInitialOverlay = False
            self.showOverlay()
        elif (
            isVisible is True
            and self._appSettings.display_enabled
            and self._overlayWindow.hasFrame()
        ):
            self._presentation.resume()
            self._overlayWindow.show()
        elif isVisible is False:
            self._presentation.pause()
            self._overlayWindow.hide()
        self.overlayControlsChanged.emit()

    def toggleOverlay(self) -> None:
        """오버레이를 전환하거나 자동 숨김 중 복구를 취소한다."""
        if self.canHideOverlay():
            self.dismissOverlay()
        else:
            self.showOverlay()

    def isNewsDisplayPaused(self) -> bool:
        """앱 실행 중 뉴스 이미지 갱신을 일시정지했는지 반환한다."""
        return self._dnd.isNewsDisplayPaused()

    def pauseNewsDisplay(self) -> None:
        """현재 오버레이를 유지한 채 새로운 뉴스 이미지 갱신을 막는다."""
        self._dnd.setNewsDisplayPaused(True)
        self.overlayControlsChanged.emit()

    def resumeNewsDisplay(self) -> None:
        """이후에 들어오는 뉴스 이미지 갱신을 허용한다."""
        self._dnd.setNewsDisplayPaused(False)
        self.overlayControlsChanged.emit()

    def updateNewsImage(self, imagePath: str | Path) -> bool:
        """GUI 스레드에서 이미지를 적용하면 True, 일시정지 중이면 False를 반환한다."""
        if not self._appSettings.display_enabled or self.isNewsDisplayPaused():
            return False
        self._overlayWindow.setImage(imagePath)
        self._presentation.useStaticImage()
        self._article = None
        self._newsHover.setArticle(None)
        if self._overlayWindow.isVisible():
            self._presentation.start()
        return True

    def updateNewsFrames(self, directory: str | Path, article: NextItem | None = None) -> bool:
        """유효한 프레임 세트를 적용하고 읽기 실패 시 기존 표시를 유지한다."""
        if not self._appSettings.display_enabled or self.isNewsDisplayPaused():
            return False
        try:
            frames = loadFrames(directory)
        except (OSError, ValueError) as error:
            _LOGGER.warning("오버레이 프레임 세트를 불러오지 못했습니다: %s", error)
            return False
        self._newsHover.clear()
        self._presentation.setFrames(frames)
        self._article = article
        self._newsHover.setArticle(article)
        if self._overlayWindow.isVisible():
            self._presentation.start()
        return True

    def showNewsArticle(self, directory: Path, article: NextItem) -> bool:
        """준비된 로컬 프레임과 처음 받은 기사 정보를 함께 표시한다."""
        if not self.canRequestNews() or not self.updateNewsFrames(directory, article):
            return False
        self._scheduledArticle = article
        self.showOverlay()
        if not self._overlayWindow.isVisible():
            return False
        self._recordRecentNews(article)
        return True

    def _recordRecentNews(self, article: NextItem) -> None:
        """기록 저장에 실패해도 이미 표시된 기사의 노출 흐름을 유지한다."""
        if self._recentNews is None:
            return
        try:
            self._recentNews.recordArticle(article)
        except OSError as error:
            _LOGGER.warning(
                "최근 뉴스에 기사를 저장하지 못했습니다. 기사 ID %s: %s", article.id, error
            )
        else:
            self.recentNewsChanged.emit()

    def setCloseToTray(self, enabled: bool) -> None:
        """트레이로 다시 열 수 있는 동안 메인 창만 숨기도록 한다."""
        self._closeToTray = enabled

    def closeEvent(self, event: QCloseEvent) -> None:
        """메인 창을 숨기고 트레이가 꺼져 있으면 오버레이도 닫는다."""
        super().closeEvent(event)
        if event.isAccepted() and not self._closeToTray:
            self._closeSettingsDialog()
            self._closeOverlay()

    @Slot(object)
    def _saveAppSettings(self, settings: AppSettings) -> None:
        """파일 저장에 성공한 설정을 적용하고 팝업을 닫는다."""
        dialog = self._settingsDialog
        if dialog is None:
            return
        try:
            saveSettings(settings, self._configPath)
        except (OSError, ValueError) as error:
            _LOGGER.warning("데스크톱 설정을 저장하지 못했습니다: %s", error)
            dialog.showSaveError()
            return

        previousSettings = self._appSettings
        self._appSettings = settings
        if previousSettings.display_enabled and not settings.display_enabled:
            self.hideOverlay()
        if previousSettings.show_over_other_windows != settings.show_over_other_windows:
            self._setShowOverOtherWindows(settings.show_over_other_windows)
        self._presentation.setScreenId(settings.overlay_screen_id)
        if previousSettings.idle_detection_enabled != settings.idle_detection_enabled:
            self.idleDetectionEnabledChanged.emit(settings.idle_detection_enabled)
        self._syncOverlayRestrictions()
        dialog.accept()

    def _setShowOverOtherWindows(self, isAboveOthers: bool) -> None:
        """이미지와 카드의 최상위 표시를 바꾸면서 기존 창 위치와 표시 상태를 유지한다."""
        # Qt의 창 재배치 과정에서 생기는 일시적 숨김은 카드 닫기로 처리하지 않는다.
        self._overlayWindow.removeEventFilter(self._newsHover)
        try:
            for window in (self._overlayWindow, self._newsCard):
                isVisible = window.isVisible()
                position = window.pos()
                window.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, isAboveOthers)
                window.move(position)
                if isVisible:
                    window.show()
        finally:
            self._overlayWindow.installEventFilter(self._newsHover)

    @Slot()
    def _clearSettingsDialog(self) -> None:
        """닫힌 팝업의 참조를 해제해 다음 열기에서 최신 값을 읽도록 한다."""
        self._settingsDialog = None

    @Slot()
    def _closeSettingsDialog(self) -> None:
        """앱이 종료될 때 열려 있는 설정 팝업을 닫는다."""
        if self._settingsDialog is not None:
            self._settingsDialog.reject()

    @Slot()
    def _closeOverlay(self) -> None:
        """종료 시 표시 예약과 오버레이 리소스를 정리한다."""
        if self._scheduledArticle is not None:
            self.hideOverlay()
        self._hasPendingInitialOverlay = False
        self._dnd.cancelOverlayRestoration()
        self._presentation.stop()
        self._newsHover.close()
        self._newsCard.close()
        self._overlayWindow.closeIfNeeded()

    @Slot(bool)
    def _setHoverPaused(self, isHovered: bool) -> None:
        """자동 숨김 후 카드가 닫혀도 재생을 재개하지 않는다."""
        if self._overlayWindow.isVisible() and self._dnd.canShowOverlay():
            self._presentation.setHoverPaused(isHovered)

    @Slot()
    def _openCurrentArticle(self) -> None:
        """사용자가 누른 카드의 원문을 열고 실패하면 카드에 알린다."""
        article = self._article
        if article is None:
            return
        isOpened = openArticle(article.url)
        self._newsCard.setOpenError(not isOpened)
        if not isOpened:
            _LOGGER.warning("기사 원문을 열지 못했습니다. 기사 ID %s", article.id)
        elif self._scheduledArticle is article:
            self.newsArticleOpened.emit(article)
