"""Qt 이벤트 루프에서 활성 창의 전체화면 상태를 확인한다."""

from PySide6.QtCore import QCoreApplication, QObject, QTimer, Signal, Slot

from desktop.system.fullscreen import isForegroundFullscreen

_POLL_INTERVAL_MS = 500


class FullscreenMonitor(QObject):
    """GUI 스레드에서 전체화면 상태 변화를 다른 모듈에 알린다."""

    fullscreenChanged = Signal(bool)

    def __init__(self, app: QCoreApplication) -> None:
        """타이머를 준비하고 앱 종료 시 중지하도록 연결한다."""
        super().__init__()
        self._isFullscreen = False
        self._timer = QTimer(self)
        self._timer.setInterval(_POLL_INTERVAL_MS)
        self._timer.timeout.connect(self._checkFullscreen)
        app.aboutToQuit.connect(self.stop)

    def isFullscreen(self) -> bool:
        """마지막으로 확인한 전체화면 상태를 반환한다."""
        return self._isFullscreen

    @Slot()
    def start(self) -> None:
        """첫 상태를 즉시 확인하고 이후 같은 간격으로 확인한다."""
        if self._timer.isActive():
            return
        self._timer.start()
        self._checkFullscreen()

    @Slot()
    def stop(self) -> None:
        """마지막 상태를 유지한 채 더 이상 확인하지 않는다."""
        self._timer.stop()

    @Slot()
    def _checkFullscreen(self) -> None:
        """동작 중일 때만 현재 상태를 확인하고 바뀐 경우 알린다."""
        if not self._timer.isActive():
            return
        isFullscreen = isForegroundFullscreen()
        if isFullscreen != self._isFullscreen:
            self._isFullscreen = isFullscreen
            self.fullscreenChanged.emit(isFullscreen)
