"""실제 Qt 타이머에 연결된 전체화면 감지와 종료를 검증한다."""

from collections.abc import Iterator
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QThread, QTimer
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

from desktop import main as desktop_main
from desktop.system import do_not_disturb
from desktop.system.do_not_disturb import ForegroundState, FullscreenMonitor
from desktop.system.hotkeys import HotkeyManager


@pytest.fixture(autouse=True)
def idleDetector(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """테스트를 실행하는 Windows 세션의 실제 입력 상태를 사용하지 않는다."""
    detector = Mock(return_value=False)
    monkeypatch.setattr(do_not_disturb, "isInputIdle", detector)
    return detector


@pytest.fixture
def monitorWithDetector(
    qtApp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[FullscreenMonitor, Mock]]:
    """Win32 조회 결과를 대신 제공하고 테스트 뒤 타이머를 중지한다."""
    detector = Mock(return_value=ForegroundState())
    monkeypatch.setattr(do_not_disturb, "_readForegroundState", detector)
    monitor = FullscreenMonitor(qtApp)
    yield monitor, detector
    monitor.stop()


@pytest.mark.parametrize("initialFullscreen", (False, True))
def test_start_checks_immediately_and_is_idempotent(
    monitorWithDetector: tuple[FullscreenMonitor, Mock], initialFullscreen: bool
) -> None:
    """첫 조회를 바로 하고, 시작을 반복해도 추가 조회하지 않는다."""
    monitor, detector = monitorWithDetector
    detector.return_value = ForegroundState(isFullscreen=initialFullscreen)
    states: list[bool] = []
    monitor.fullscreenChanged.connect(states.append)
    timer = monitor.findChild(QTimer)
    assert timer is not None
    assert not timer.isActive()
    detector.assert_not_called()

    monitor.start()
    monitor.start()

    assert timer.isActive()
    assert timer.interval() == 500
    detector.assert_called_once_with()
    assert monitor.isFullscreen() is initialFullscreen
    assert states == ([True] if initialFullscreen else [])


def test_timer_reports_only_fullscreen_transitions(
    monitorWithDetector: tuple[FullscreenMonitor, Mock],
) -> None:
    """같은 결과를 무시하고 창 전환이나 종료로 바뀐 결과를 알린다."""
    monitor, detector = monitorWithDetector
    detector.side_effect = [
        ForegroundState(isFullscreen=value) for value in (False, False, True, True, False, False)
    ]
    states: list[tuple[bool, bool]] = []
    monitor.fullscreenChanged.connect(lambda value: states.append((value, monitor.isFullscreen())))
    timer = monitor.findChild(QTimer)
    assert timer is not None

    monitor.start()
    for _ in range(5):
        timer.timeout.emit()

    assert detector.call_count == 6
    assert states == [(True, True), (False, False)]


def test_stop_prevents_further_checks_and_can_restart(
    monitorWithDetector: tuple[FullscreenMonitor, Mock],
) -> None:
    """중지를 반복해도 안전하고 재시작 시 현재 상태를 바로 읽는다."""
    monitor, detector = monitorWithDetector
    detector.return_value = ForegroundState(isFullscreen=True)
    states: list[bool] = []
    monitor.fullscreenChanged.connect(states.append)
    timer = monitor.findChild(QTimer)
    assert timer is not None

    monitor.stop()
    monitor.start()
    monitor.stop()
    monitor.stop()
    detector.return_value = ForegroundState()
    timer.timeout.emit()

    assert not timer.isActive()
    detector.assert_called_once_with()
    assert monitor.isFullscreen() is True
    assert states == [True]

    monitor.start()

    assert timer.isActive()
    assert detector.call_count == 2
    assert monitor.isFullscreen() is False
    assert states == [True, False]


def test_idle_changes_even_when_foreground_cannot_be_read(
    monitorWithDetector: tuple[FullscreenMonitor, Mock], idleDetector: Mock
) -> None:
    """전면 창 전환이나 자리 비움 조회 실패로 이전 제한을 잃지 않는다."""
    monitor, detector = monitorWithDetector
    fullscreen = ForegroundState(isFullscreen=True)
    detector.side_effect = [fullscreen, None, None, ForegroundState(isOwnWindow=True)]
    idleDetector.side_effect = [False, True, None, False]
    states: list[ForegroundState] = []
    monitor.foregroundChanged.connect(states.append)
    timer = monitor.findChild(QTimer)
    assert timer is not None

    monitor.start()
    for _ in range(3):
        timer.timeout.emit()

    assert states == [
        fullscreen,
        ForegroundState(isFullscreen=True, isInputIdle=True),
        ForegroundState(isOwnWindow=True),
    ]


def test_disabled_idle_detection_keeps_foreground_checks(
    monitorWithDetector: tuple[FullscreenMonitor, Mock], idleDetector: Mock
) -> None:
    """설정이 꺼져 있으면 입력 조회 없이도 전면 창을 확인한다."""
    monitor, detector = monitorWithDetector
    monitor.setIdleDetectionEnabled(False)
    detector.return_value = ForegroundState(isFullscreen=True)
    idleDetector.return_value = True
    states: list[ForegroundState] = []
    monitor.foregroundChanged.connect(states.append)
    monitor.start()

    idleDetector.assert_not_called()
    assert states == [ForegroundState(isFullscreen=True)]

    monitor.setIdleDetectionEnabled(True)

    idleDetector.assert_called_once_with()
    assert states[-1] == ForegroundState(isFullscreen=True, isInputIdle=True)


def test_main_polls_on_the_gui_thread_and_stops_on_app_quit(
    qtApp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    """앱 진입점이 Qt 이벤트 루프에서 타이머를 유지하고 종료할 때 중지한다."""
    monitors: list[FullscreenMonitor] = []
    detectorThreads: list[QThread] = []
    observedActive: list[bool] = []

    def createMonitor(app: QApplication) -> FullscreenMonitor:
        monitor = FullscreenMonitor(app)
        monitors.append(monitor)
        return monitor

    def detect() -> ForegroundState:
        detectorThreads.append(QThread.currentThread())
        if len(detectorThreads) == 2:
            timer = monitors[0].findChild(QTimer)
            observedActive.append(timer is not None and timer.isActive())
            qtApp.quit()
        return ForegroundState(isFullscreen=True)

    monkeypatch.setattr(do_not_disturb, "_readForegroundState", detect)
    monkeypatch.setattr(do_not_disturb, "_POLL_INTERVAL_MS", 1)
    monkeypatch.setattr(desktop_main, "QApplication", lambda _argv: qtApp)
    monkeypatch.setattr(desktop_main, "FullscreenMonitor", createMonitor)
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", lambda: False)
    monkeypatch.setattr(HotkeyManager, "register", lambda _manager: False)
    watchdog = QTimer()
    watchdog.setSingleShot(True)
    watchdog.timeout.connect(qtApp.quit)
    watchdog.start(5000)
    try:
        assert desktop_main.main() == 0
    finally:
        watchdog.stop()

    (monitor,) = monitors
    timer = monitor.findChild(QTimer)
    assert timer is not None
    assert observedActive == [True]
    assert detectorThreads == [qtApp.thread()] * 2
    assert monitor.isFullscreen() is True
    assert not timer.isActive()
    timer.timeout.emit()
    assert detectorThreads == [qtApp.thread()] * 2
