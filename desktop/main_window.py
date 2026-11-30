"""데스크톱 앱의 기본 창."""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QApplication, QMainWindow

from desktop.overlay_window import OverlayWindow

WINDOW_TITLE = "뉴스 시각화"
WINDOW_SIZE = (800, 600)


class MainWindow(QMainWindow):
    """뉴스 시각화 앱의 메인 창."""

    def __init__(self) -> None:
        """메인 창을 초기화하고 숨겨진 오버레이를 준비한다."""
        super().__init__()
        self.setWindowTitle(WINDOW_TITLE)
        self.resize(*WINDOW_SIZE)
        self._closeToTray = False
        self._newsDisplayPaused = False
        self._overlayWindow = OverlayWindow()
        # 독립 창인 오버레이는 앱이 종료될 마지막 창을 결정하지 않는다.
        self._overlayWindow.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)

        app = QApplication.instance()
        assert app is not None
        app.aboutToQuit.connect(self._overlayWindow.closeIfNeeded)

    @property
    def overlayWindow(self) -> OverlayWindow:
        """현재 관리 중인 오버레이를 반환한다."""
        return self._overlayWindow

    def showOverlay(self) -> None:
        """기존 오버레이를 표시한다."""
        self._overlayWindow.show()

    def hideOverlay(self) -> None:
        """이미지를 유지한 채 기존 오버레이를 숨긴다."""
        self._overlayWindow.hide()

    def toggleOverlay(self) -> None:
        """기존 오버레이의 실제 표시 상태를 전환한다."""
        if self._overlayWindow.isVisible():
            self.hideOverlay()
        else:
            self.showOverlay()

    def isNewsDisplayPaused(self) -> bool:
        """앱 실행 중 뉴스 이미지 갱신을 일시정지했는지 반환한다."""
        return self._newsDisplayPaused

    def pauseNewsDisplay(self) -> None:
        """현재 오버레이를 유지한 채 새로운 뉴스 이미지 갱신을 막는다."""
        self._newsDisplayPaused = True

    def resumeNewsDisplay(self) -> None:
        """이후에 들어오는 뉴스 이미지 갱신을 허용한다."""
        self._newsDisplayPaused = False

    def updateNewsImage(self, imagePath: str | Path) -> bool:
        """GUI 스레드에서 이미지를 적용하면 True, 일시정지 중이면 False를 반환한다."""
        if self.isNewsDisplayPaused():
            return False
        self._overlayWindow.setImage(imagePath)
        return True

    def setCloseToTray(self, enabled: bool) -> None:
        """트레이로 다시 열 수 있는 동안 메인 창만 숨기도록 한다."""
        self._closeToTray = enabled

    def closeEvent(self, event: QCloseEvent) -> None:
        """메인 창을 숨기고 트레이가 꺼져 있으면 오버레이도 닫는다."""
        super().closeEvent(event)
        if event.isAccepted() and not self._closeToTray:
            self._overlayWindow.closeIfNeeded()
