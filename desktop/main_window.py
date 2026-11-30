"""데스크톱 앱의 기본 창."""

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

    def setCloseToTray(self, enabled: bool) -> None:
        """트레이로 다시 열 수 있는 동안 메인 창만 숨기도록 한다."""
        self._closeToTray = enabled

    def closeEvent(self, event: QCloseEvent) -> None:
        """메인 창을 숨기고 트레이가 꺼져 있으면 오버레이도 닫는다."""
        super().closeEvent(event)
        if event.isAccepted() and not self._closeToTray:
            self._overlayWindow.closeIfNeeded()
