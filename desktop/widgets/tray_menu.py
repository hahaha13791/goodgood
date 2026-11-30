"""시스템 트레이 아이콘과 컨텍스트 메뉴를 관리한다."""

import logging

from PySide6.QtCore import QObject, Qt, Slot
from PySide6.QtWidgets import QApplication, QMenu, QStyle, QSystemTrayIcon

from desktop.main_window import MainWindow

_LOGGER = logging.getLogger(__name__)


class SystemTray(QObject):
    """메인 창, 오버레이와 앱 종료를 제어하는 트레이를 제공한다."""

    def __init__(self, app: QApplication, window: MainWindow) -> None:
        """트레이를 준비하고 앱 종료 시 정리하도록 연결한다."""
        super().__init__()
        self._app = app
        self._window = window
        self._icon: QSystemTrayIcon | None = None
        self._menu: QMenu | None = None
        self._quitOnLastWindowClosed: bool
        app.aboutToQuit.connect(self.stop)

    def start(self) -> bool:
        """트레이를 표시할 수 있을 때만 창을 닫아도 앱을 유지한다."""
        if self._icon is not None:
            return True

        self._quitOnLastWindowClosed = self._app.quitOnLastWindowClosed()
        try:
            if not QSystemTrayIcon.isSystemTrayAvailable():
                _LOGGER.warning("시스템 트레이를 사용할 수 없어 메인 창을 닫으면 앱을 종료합니다.")
                return False

            icon = self._window.windowIcon()
            if icon.isNull():
                icon = self._window.style().standardIcon(QStyle.StandardPixmap.SP_ComputerIcon)
            if icon.isNull():
                raise RuntimeError("시스템 트레이에 표시할 아이콘을 가져올 수 없습니다.")

            self._icon = QSystemTrayIcon(self)
            self._icon.setIcon(icon)
            self._icon.setToolTip(self._window.windowTitle())
            self._menu = QMenu(self._window)
            self._configureMenu(self._menu)
            self._icon.setContextMenu(self._menu)
            self._icon.activated.connect(self._handleActivation)
            self._icon.show()
        except Exception:
            _LOGGER.warning("시스템 트레이 초기화에 실패했습니다.", exc_info=True)
            self._releaseResources()
            return False

        self._app.setQuitOnLastWindowClosed(False)
        self._window.setCloseToTray(True)
        return True

    @Slot()
    def stop(self) -> None:
        """트레이를 제거하고 트레이 활성화 전의 창 종료 동작을 복원한다."""
        if self._icon is None:
            return

        self._releaseResources()
        self._window.setCloseToTray(False)
        self._app.setQuitOnLastWindowClosed(self._quitOnLastWindowClosed)

    def _configureMenu(self, menu: QMenu) -> None:
        """트레이 메뉴를 구성하고 오버레이 항목의 활성 상태를 연결한다."""
        menu.addAction("메인 창 열기", self._showMainWindow)
        menu.addSeparator()
        showAction = menu.addAction("오버레이 표시", self._window.showOverlay)
        hideAction = menu.addAction("오버레이 숨기기", self._window.hideOverlay)
        menu.addSeparator()
        menu.addAction("앱 종료", self._app.quit)
        overlay = self._window.overlayWindow

        def syncOverlayActions() -> None:
            """현재 오버레이 상태에서 실행할 수 있는 항목만 활성화한다."""
            overlayVisible = overlay.isVisible()
            showAction.setEnabled(not overlayVisible)
            hideAction.setEnabled(overlayVisible)

        menu.aboutToShow.connect(syncOverlayActions)
        showAction.triggered.connect(syncOverlayActions)
        hideAction.triggered.connect(syncOverlayActions)
        syncOverlayActions()

    def _releaseResources(self) -> None:
        """아이콘과 메뉴를 숨기고 현재 처리 중인 Qt 이벤트 이후에 삭제한다."""
        if self._icon is not None:
            self._icon.hide()
            self._icon.deleteLater()
            self._icon = None
        if self._menu is not None:
            self._menu.hide()
            self._menu.deleteLater()
            self._menu = None

    def _handleActivation(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        """트레이 아이콘을 더블클릭하면 메인 창을 연다."""
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self._showMainWindow()

    @Slot()
    def _showMainWindow(self) -> None:
        """기존 메인 창의 최소화를 해제하고 앞에 표시한다."""
        if self._window.isMinimized():
            windowState = self._window.windowState()
            self._window.setWindowState(windowState & ~Qt.WindowState.WindowMinimized)
        self._window.show()
        self._window.raise_()
        self._window.activateWindow()
