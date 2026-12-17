"""전면 프로그램 식별, 실행 앱 목록과 Win32 리소스 정리를 검증한다."""

import ctypes
import os
from contextlib import nullcontext
from dataclasses import replace
from unittest.mock import Mock, call

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from desktop.system import do_not_disturb
from desktop.system.do_not_disturb import (
    ForegroundState,
    FullscreenMonitor,
    RunningApp,
    runningApps,
)

_MONITOR_BOUNDS = do_not_disturb._Rect(0, 0, 1920, 1080)
_WORK_AREA = do_not_disturb._Rect(0, 0, 1920, 1040)
_BROWSER_PATH = r"c:\program files\browser\browser.exe"
_EDITOR_PATH = r"c:\program files\editor\editor.exe"
_EXTERNAL_PID = os.getpid() + 1
_WINDOW = do_not_disturb._WindowInfo(
    _EXTERNAL_PID, "ExternalWindow", 0, False, _WORK_AREA, _WORK_AREA
)


@pytest.fixture
def windowsApi(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """실제 감지 경로에 전달할 활성 창과 프로그램 정보를 준비한다."""
    api = Mock(spec=do_not_disturb._WindowsApi)
    api.getForegroundWindow.return_value = 100
    api.getWindowInfo.return_value = _WINDOW
    api.getMonitorInfo.return_value = do_not_disturb._MonitorInfo(_MONITOR_BOUNDS, _WORK_AREA)
    api.getExecutablePath.return_value = _BROWSER_PATH
    api.physicalCoordinates.side_effect = nullcontext
    monkeypatch.setattr(do_not_disturb, "_getWindowsApi", lambda: api)
    monkeypatch.setattr(do_not_disturb, "isInputIdle", lambda: False)
    return api


def test_monitor_reports_app_switches_independent_of_fullscreen(
    qtApp: QApplication, windowsApi: Mock
) -> None:
    """창과 프로세스 번호가 바뀌어도 같은 경로는 한 앱으로 취급한다."""
    monitor = FullscreenMonitor(qtApp)
    states: list[ForegroundState] = []
    fullscreenStates: list[bool] = []
    monitor.foregroundChanged.connect(states.append)
    monitor.fullscreenChanged.connect(fullscreenStates.append)
    timer = monitor.findChild(QTimer)
    assert timer is not None

    try:
        monitor.start()
        windowsApi.getForegroundWindow.return_value = 200
        windowsApi.getWindowInfo.return_value = replace(_WINDOW, processId=_EXTERNAL_PID + 1)
        windowsApi.getExecutablePath.return_value = "C:/Program Files/Browser/BROWSER.EXE"
        timer.timeout.emit()
        assert states == [ForegroundState(executablePath=_BROWSER_PATH)]

        windowsApi.getForegroundWindow.return_value = 300
        windowsApi.getExecutablePath.return_value = _EDITOR_PATH
        timer.timeout.emit()
        assert states[-1] == ForegroundState(executablePath=_EDITOR_PATH)
        assert len(states) == 2
        assert not fullscreenStates

        windowsApi.getWindowInfo.return_value = replace(
            _WINDOW, bounds=_MONITOR_BOUNDS, clientBounds=_MONITOR_BOUNDS
        )
        timer.timeout.emit()
        assert states[-1] == ForegroundState(isFullscreen=True, executablePath=_EDITOR_PATH)
        assert fullscreenStates == [True]
        assert monitor.isFullscreen()
    finally:
        monitor.stop()


@pytest.mark.parametrize("pathError", (None, OSError("access denied")))
def test_foreground_fullscreen_survives_missing_executable_path(
    windowsApi: Mock, pathError: OSError | None
) -> None:
    """같은 HWND에 대한 위치와 경로를 읽고 경로 오류만으로 전체화면을 해제하지 않는다."""
    windowsApi.getWindowInfo.return_value = replace(
        _WINDOW, bounds=_MONITOR_BOUNDS, clientBounds=_MONITOR_BOUNDS
    )
    windowsApi.getExecutablePath.return_value = None
    windowsApi.getExecutablePath.side_effect = pathError

    assert do_not_disturb._readForegroundState() == ForegroundState(isFullscreen=True)
    windowsApi.getWindowInfo.assert_called_once_with(100)
    windowsApi.getMonitorInfo.assert_called_once_with(100)
    windowsApi.getExecutablePath.assert_called_once_with(_EXTERNAL_PID)
    assert windowsApi.getForegroundWindow.call_count == 2

    assert do_not_disturb.isForegroundFullscreen()
    windowsApi.getExecutablePath.assert_called_once_with(_EXTERNAL_PID)


def test_monitor_ignores_incomplete_focus_transitions(
    qtApp: QApplication, windowsApi: Mock
) -> None:
    """전환 도중 활성 창이 없어지거나 바뀌어도 중간 상태를 알리지 않는다."""
    monitor = FullscreenMonitor(qtApp)
    states: list[ForegroundState] = []
    monitor.foregroundChanged.connect(states.append)
    timer = monitor.findChild(QTimer)
    assert timer is not None
    try:
        monitor.start()
        windowsApi.getForegroundWindow.side_effect = [None, 100, 200, 200, 200]
        windowsApi.getExecutablePath.return_value = _EDITOR_PATH
        timer.timeout.emit()
        timer.timeout.emit()
        assert states == [ForegroundState(executablePath=_BROWSER_PATH)]

        timer.timeout.emit()
        assert states[-1] == ForegroundState(executablePath=_EDITOR_PATH)
        assert len(states) == 2
    finally:
        monitor.stop()


@pytest.mark.parametrize(
    ("window", "expected"),
    (
        (replace(_WINDOW, processId=os.getpid()), ForegroundState(isOwnWindow=True)),
        (replace(_WINDOW, className="WorkerW"), ForegroundState()),
        (None, ForegroundState()),
    ),
)
def test_foreground_distinguishes_own_window_and_shell(
    windowsApi: Mock, window: object, expected: ForegroundState
) -> None:
    """자체 설정 창을 따로 알리고 바탕화면은 기본값으로 처리한다."""
    windowsApi.getWindowInfo.return_value = window

    assert do_not_disturb._readForegroundState() == expected
    windowsApi.getExecutablePath.assert_not_called()
    windowsApi.getMonitorInfo.assert_not_called()


def test_running_apps_deduplicates_paths_and_skips_disappearing_process(windowsApi: Mock) -> None:
    """경로가 같으면 한 번만 표시하고 이름이 같은 별도 프로그램은 유지한다."""
    windowsApi.getVisibleAppProcessIds.return_value = {10, 20, 30, 40, 50}
    windowsApi.getExecutablePath.side_effect = [
        r"C:\Program Files\Browser\Browser.exe",
        "C:/Program Files/Browser/BROWSER.EXE",
        r"D:\Other Browser\Browser.exe",
        None,
        OSError("process closed"),
    ]

    assert runningApps() == (
        RunningApp(_BROWSER_PATH, "Browser.exe"),
        RunningApp(r"d:\other browser\browser.exe", "Browser.exe"),
    )
    assert windowsApi.getExecutablePath.call_args_list == [
        call(pid) for pid in (10, 20, 30, 40, 50)
    ]
    windowsApi.getWindowInfo.assert_not_called()


def test_non_windows_has_no_running_apps(monkeypatch: pytest.MonkeyPatch) -> None:
    """Win32 감지기를 쓸 수 없는 환경에서는 비어 있는 값으로 실행한다."""
    monkeypatch.setattr(do_not_disturb, "_getWindowsApi", lambda: None)

    assert runningApps() == ()
    assert do_not_disturb._readForegroundState() == ForegroundState()


def test_native_app_enumeration_filters_non_app_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    """셸·자체 창·도구 창·숨은 창을 제외하고 일반 탐색기 창은 선택할 수 있다."""
    api = do_not_disturb._WindowsApi.__new__(do_not_disturb._WindowsApi)
    user32 = api._user32 = Mock()
    dwmapi = api._dwmapi = Mock()
    # 일반, 같은 PID 창, 셸 클래스, 자체, 탐색기, 숨김, DWM 숨김, 도구, 닫힌 창, Desktop HWND.
    windows = {
        1: (10, "NormalApp"),
        2: (10, "OtherWindow"),
        3: (20, "Shell_TrayWnd"),
        4: (os.getpid(), "QtSettings"),
        5: (20, "CabinetWClass"),
        6: (30, "HiddenWindow"),
        7: (40, "CloakedWindow"),
        8: (50, "AppTool"),
        9: (60, "ClosedWindow"),
        10: (20, "DesktopWindow"),
    }
    user32.IsWindow.side_effect = lambda hwnd: hwnd != 9
    user32.IsWindowVisible.side_effect = lambda hwnd: hwnd != 6
    user32.GetDesktopWindow.return_value = 10
    user32.GetShellWindow.return_value = 0
    user32.GetWindowLongW.side_effect = lambda hwnd, _index: 0x80 if hwnd == 8 else 0
    user32.EnumWindows.side_effect = lambda callback, data: all(
        callback(hwnd, data) for hwnd in windows
    )

    def setDwm(hwnd: int, _attribute: int, output: object, _size: int) -> int:
        output._obj.value = int(hwnd == 7)
        return 0

    def setPid(hwnd: int, output: object) -> int:
        output._obj.value = windows[hwnd][0]
        return 1

    def setClassName(hwnd: int, output: object, _size: int) -> int:
        output.value = windows[hwnd][1]
        return len(output.value)

    monkeypatch.setattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE, raising=False)
    dwmapi.DwmGetWindowAttribute.side_effect = setDwm
    user32.GetWindowThreadProcessId.side_effect = setPid
    user32.GetClassNameW.side_effect = setClassName

    assert api.getVisibleAppProcessIds() == {10, 20}
    user32.IsIconic.assert_not_called()
    user32.GetWindowInfo.assert_not_called()


@pytest.mark.parametrize("outcome", ("found", "missing", "exception", "no-handle"))
def test_executable_path_query_closes_win32_process_handle(
    monkeypatch: pytest.MonkeyPatch, outcome: str
) -> None:
    """보호된 프로세스는 건너뛰고 열 수 있었던 핸들은 오류가 발생해도 닫는다."""
    kernel32 = Mock()
    kernel32.OpenProcess.return_value = None if outcome == "no-handle" else 0x987

    def query(_handle: int, _flags: int, path: object, _size: object) -> bool:
        if outcome == "exception":
            raise OSError("process closed")
        if outcome == "found":
            path.value = _BROWSER_PATH
            return True
        return False

    kernel32.QueryFullProcessImageNameW.side_effect = query
    monkeypatch.setattr(do_not_disturb, "_getProcessApi", lambda: kernel32)
    api = do_not_disturb._WindowsApi.__new__(do_not_disturb._WindowsApi)

    expected = _BROWSER_PATH if outcome == "found" else None
    assert do_not_disturb._readExecutablePath(api, 77) == expected
    kernel32.OpenProcess.assert_called_once_with(0x1000, False, 77)
    if outcome == "no-handle":
        kernel32.QueryFullProcessImageNameW.assert_not_called()
        kernel32.CloseHandle.assert_not_called()
    else:
        assert kernel32.QueryFullProcessImageNameW.call_args.args[:2] == (0x987, 0)
        kernel32.CloseHandle.assert_called_once_with(0x987)
