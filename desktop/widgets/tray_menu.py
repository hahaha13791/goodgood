"""시스템 트레이 아이콘과 컨텍스트 메뉴를 관리한다."""

import logging

from PySide6.QtCore import QMetaObject, QObject, Qt, Signal, Slot
from PySide6.QtWidgets import QApplication, QMenu, QStyle, QSystemTrayIcon

from desktop.feed.recent_news import RecentNewsStore
from desktop.feed.scheduler import ManualRequestOutcome, NewsScheduler
from desktop.main_window import MainWindow
from desktop.widgets.recent_news_dialog import RecentNewsDialog

_LOGGER = logging.getLogger(__name__)
_REQUEST_NOW_LABEL = "지금 뉴스 보기"
_RETRY_LATER_MESSAGE = "잠시 후 다시 시도해 주세요."
_REQUEST_NOW_MESSAGES = {
    ManualRequestOutcome.NO_NEWS: "지금 표시할 뉴스가 없습니다.",
    ManualRequestOutcome.REQUEST_FAILED: f"뉴스를 불러오지 못했습니다. {_RETRY_LATER_MESSAGE}",
    ManualRequestOutcome.IMAGE_UNAVAILABLE: f"뉴스 이미지를 불러오지 못했습니다. {_RETRY_LATER_MESSAGE}",
}


class SystemTray(QObject):
    """메인 창과 설정 열기, 오버레이와 뉴스 표시 제어, 앱 종료를 제공한다."""

    settingsRequested = Signal()

    def __init__(
        self,
        app: QApplication,
        window: MainWindow,
        *,
        scheduler: NewsScheduler | None = None,
        recentNews: RecentNewsStore | None = None,
    ) -> None:
        """트레이를 준비하고 앱 종료 시 정리하도록 연결한다."""
        super().__init__()
        self._app = app
        self._window = window
        self._scheduler = scheduler
        self._recentNews = recentNews
        self._recentNewsDialog: RecentNewsDialog | None = None
        self._icon: QSystemTrayIcon | None = None
        self._menu: QMenu | None = None
        self._menuConnections: list[QMetaObject.Connection] = []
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
        scheduler = self._scheduler
        menu.addAction("메인 창 열기", self._showMainWindow)
        settingsAction = menu.addAction("설정")
        settingsAction.triggered.connect(self.settingsRequested)
        menu.addSeparator()
        showAction = menu.addAction("오버레이 표시", window.showOverlay)
        hideAction = menu.addAction("오버레이 숨기기", window.dismissOverlay)
        menu.addSeparator()
        requestNowAction = menu.addAction(_REQUEST_NOW_LABEL)
        if scheduler is not None:
            requestNowAction.triggered.connect(scheduler.requestNow)
        if self._recentNews is not None:
            menu.addAction("최근 본 뉴스", self._showRecentNews)
            self._menuConnections.append(window.recentNewsChanged.connect(self._refreshRecentNews))
        pauseAction = menu.addAction("뉴스 표시 일시정지", window.pauseNewsDisplay)
        resumeAction = menu.addAction("뉴스 표시 재개", window.resumeNewsDisplay)
        menu.addSeparator()
        menu.addAction("앱 종료", self._app.quit)

        overlay = window.overlayWindow

        def syncActions() -> None:
            """현재 오버레이와 뉴스 표시 상태에서 실행할 수 있는 항목을 활성화한다."""
            isNewsPaused = window.isNewsDisplayPaused()
            showAction.setEnabled(window.canShowOverlay())
            hideAction.setEnabled(window.canHideOverlay())
            requestNowAction.setEnabled(scheduler is not None and scheduler.canRequestNow())
            pauseAction.setEnabled(not isNewsPaused)
            resumeAction.setEnabled(isNewsPaused)

        menu.aboutToShow.connect(syncActions)
        self._menuConnections.append(overlay.visibilityChanged.connect(syncActions))
        self._menuConnections.append(window.overlayControlsChanged.connect(syncActions))
        if scheduler is not None:
            self._menuConnections.append(scheduler.requestAvailabilityChanged.connect(syncActions))
            self._menuConnections.append(
                scheduler.manualRequestFinishedWithoutDisplay.connect(self._showRequestNowMessage)
            )
        for action in (showAction, hideAction, pauseAction, resumeAction):
            action.triggered.connect(syncActions)
        syncActions()

    @Slot(object)
    def _showRequestNowMessage(self, outcome: ManualRequestOutcome) -> None:
        """메뉴에서 요청했지만 뉴스가 표시되지 않은 이유를 트레이로 안내한다."""
        if self._icon is not None:
            self._icon.showMessage(_REQUEST_NOW_LABEL, _REQUEST_NOW_MESSAGES[outcome])

    @Slot()
    def _showRecentNews(self) -> None:
        """메인 창을 열지 않고 저장된 최근 뉴스 창 하나를 보여 준다."""
        if self._recentNews is None:
            return
        if self._recentNewsDialog is None:
            # 메인 창을 최소화해도 Windows가 최근 뉴스 창을 함께 숨기지 않게 한다.
            self._recentNewsDialog = RecentNewsDialog(self._recentNews)
        else:
            self._recentNewsDialog.refreshEntries()
        self._recentNewsDialog.showNormal()
        self._recentNewsDialog.raise_()
        self._recentNewsDialog.activateWindow()

    @Slot()
    def _refreshRecentNews(self) -> None:
        """최근 뉴스 창이 열려 있으면 방금 저장한 기사도 목록에 반영한다."""
        if self._recentNewsDialog is not None and self._recentNewsDialog.isVisible():
            self._recentNewsDialog.refreshEntries()

    def _releaseResources(self) -> None:
        """신호 연결을 해제하고 트레이가 보유한 위젯을 정리한다."""
        # 창과 스케줄러는 트레이가 사라진 뒤에도 남을 수 있다.
        for connection in self._menuConnections:
            QObject.disconnect(connection)
        self._menuConnections.clear()
        if self._icon is not None:
            self._icon.hide()
            self._icon.deleteLater()
            self._icon = None
        if self._menu is not None:
            self._menu.hide()
            self._menu.deleteLater()
            self._menu = None
        if self._recentNewsDialog is not None:
            self._recentNewsDialog.close()
            self._recentNewsDialog.deleteLater()
            self._recentNewsDialog = None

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
