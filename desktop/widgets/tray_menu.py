"""시스템 트레이 아이콘과 컨텍스트 메뉴를 관리한다."""

import logging

from PySide6.QtCore import QMetaObject, QObject, Qt, Signal, Slot
from PySide6.QtWidgets import QApplication, QMenu, QStyle, QSystemTrayIcon

from desktop.main_window import MainWindow

_LOGGER = logging.getLogger(__name__)


class SystemTray(QObject):
    """메인 창과 설정 열기, 오버레이와 뉴스 표시 제어, 앱 종료를 제공한다."""

    settingsRequested = Signal()

    def __init__(self, app: QApplication, window: MainWindow) -> None:
        """트레이를 준비하고 앱 종료 시 정리하도록 연결한다."""
        super().__init__()
        self._app = app
        self._window = window
        self._icon: QSystemTrayIcon | None = None
        self._menu: QMenu | None = None
        self._overlayConnections: list[QMetaObject.Connection] = []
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
        """트레이 메뉴를 구성하고 오버레이와 뉴스 표시의 상태를 반영한다."""
        window = self._window
        menu.addAction("메인 창 열기", self._showMainWindow)
        settingsAction = menu.addAction("설정")
        settingsAction.triggered.connect(self.settingsRequested)
        menu.addSeparator()
        showAction = menu.addAction("오버레이 표시", window.showOverlay)
        hideAction = menu.addAction("오버레이 숨기기", window.hideOverlay)
        menu.addSeparator()
        pauseAction = menu.addAction("뉴스 표시 일시정지", window.pauseNewsDisplay)
        resumeAction = menu.addAction("뉴스 표시 재개", window.resumeNewsDisplay)
        menu.addSeparator()
        menu.addAction("앱 종료", self._app.quit)

        overlay = window.overlayWindow

        def syncActions() -> None:
            """현재 오버레이와 뉴스 표시 상태에서 실행할 수 있는 항목을 활성화한다."""
            newsPaused = window.isNewsDisplayPaused()
            showAction.setEnabled(window.canShowOverlay())
            hideAction.setEnabled(window.canHideOverlay())
            pauseAction.setEnabled(not newsPaused)
            resumeAction.setEnabled(newsPaused)

        menu.aboutToShow.connect(syncActions)
        self._overlayConnections.append(overlay.visibilityChanged.connect(syncActions))
        self._overlayConnections.append(window.overlayControlsChanged.connect(syncActions))
        for action in (showAction, hideAction, pauseAction, resumeAction):
            action.triggered.connect(syncActions)
        syncActions()

    def _releaseResources(self) -> None:
        """신호 연결을 해제하고 아이콘과 메뉴를 다음 Qt 이벤트에서 삭제한다."""
        # 오버레이와 메인 창은 트레이가 사라진 뒤에도 남을 수 있다.
        for connection in self._overlayConnections:
            QObject.disconnect(connection)
        self._overlayConnections.clear()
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
