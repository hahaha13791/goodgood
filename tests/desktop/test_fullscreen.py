"""실제 DLL 호출 없이 활성 창의 전체화면 판별과 Win32 바인딩을 검증한다."""

import ctypes
import os
import subprocess
import sys
from contextlib import nullcontext
from ctypes.wintypes import RECT
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, call

import pytest

from desktop.system import do_not_disturb

FOREGROUND_HWND = 0x1234
SECONDARY_MONITOR = 0x5678
PREVIOUS_DPI_CONTEXT = 0x9ABC
DWMWA_EXTENDED_FRAME_BOUNDS = 9
DWMWA_CLOAKED = 14
WS_CAPTION = 0x00C00000
WS_MAXIMIZE = 0x01000000
WS_OVERLAPPEDWINDOW = 0x00CF0000
WS_POPUP = 0x80000000
WS_THICKFRAME = 0x00040000
PRIMARY_BOUNDS = do_not_disturb._Rect(0, 0, 1920, 1080)
PRIMARY_WORK_AREA = do_not_disturb._Rect(0, 0, 1920, 1040)
SECONDARY_BOUNDS = do_not_disturb._Rect(-2560, -200, 0, 1240)


@pytest.fixture
def windowsApi(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """활성 창과 해당 모니터 정보를 Windows API 대신 제공한다."""
    api = Mock(
        spec=["getForegroundWindow", "getWindowInfo", "getMonitorInfo", "physicalCoordinates"]
    )
    api.physicalCoordinates.side_effect = nullcontext
    api.getForegroundWindow.return_value = FOREGROUND_HWND
    api.getWindowInfo.return_value = do_not_disturb._WindowInfo(
        processId=os.getpid() + 1,
        className="Chrome_WidgetWin_1",
        style=WS_POPUP,
        isMaximized=False,
        bounds=PRIMARY_BOUNDS,
        clientBounds=PRIMARY_BOUNDS,
    )
    api.getMonitorInfo.return_value = do_not_disturb._MonitorInfo(PRIMARY_BOUNDS, PRIMARY_WORK_AREA)
    monkeypatch.setattr(do_not_disturb, "_getWindowsApi", lambda: api)
    return api


@pytest.mark.parametrize(
    ("bounds", "clientBounds", "workArea", "isMaximized"),
    (
        pytest.param(
            do_not_disturb._Rect(100, 100, 1200, 800),
            do_not_disturb._Rect(108, 130, 1192, 792),
            PRIMARY_WORK_AREA,
            False,
            id="normal",
        ),
        pytest.param(
            PRIMARY_WORK_AREA,
            do_not_disturb._Rect(0, 30, 1920, 1040),
            PRIMARY_WORK_AREA,
            True,
            id="maximized-in-work-area",
        ),
        pytest.param(
            PRIMARY_BOUNDS,
            do_not_disturb._Rect(0, 30, 1920, 1080),
            PRIMARY_BOUNDS,
            True,
            id="maximized-with-auto-hide-taskbar",
        ),
    ),
)
def test_framed_window_is_not_fullscreen(
    windowsApi: Mock,
    bounds: do_not_disturb._Rect,
    clientBounds: do_not_disturb._Rect,
    workArea: do_not_disturb._Rect,
    isMaximized: bool,
) -> None:
    """일반 창과 최대화 창은 작업표시줄이 자동 숨김이어도 제외한다."""
    windowsApi.getWindowInfo.return_value = replace(
        windowsApi.getWindowInfo.return_value,
        style=WS_OVERLAPPEDWINDOW | (WS_MAXIMIZE if isMaximized else 0),
        isMaximized=isMaximized,
        bounds=bounds,
        clientBounds=clientBounds,
    )
    windowsApi.getMonitorInfo.return_value = do_not_disturb._MonitorInfo(PRIMARY_BOUNDS, workArea)

    assert do_not_disturb.isForegroundFullscreen() is False


@pytest.mark.parametrize(
    ("bounds", "workArea"),
    (
        pytest.param(PRIMARY_BOUNDS, PRIMARY_WORK_AREA, id="primary-1080p"),
        pytest.param(
            SECONDARY_BOUNDS,
            do_not_disturb._Rect(-2560, -200, 0, 1192),
            id="left-secondary-1440p",
        ),
        pytest.param(
            do_not_disturb._Rect(1920, 0, 5760, 2160),
            do_not_disturb._Rect(1920, 50, 5760, 2160),
            id="right-secondary-4k",
        ),
    ),
)
def test_borderless_window_fills_its_own_monitor(
    windowsApi: Mock, bounds: do_not_disturb._Rect, workArea: do_not_disturb._Rect
) -> None:
    """활성 HWND의 모니터 전체 영역을 해상도와 가상 화면 원점에 맞춰 비교한다."""
    windowsApi.getWindowInfo.return_value = replace(
        windowsApi.getWindowInfo.return_value, bounds=bounds, clientBounds=bounds
    )
    windowsApi.getMonitorInfo.return_value = do_not_disturb._MonitorInfo(bounds, workArea)

    assert do_not_disturb.isForegroundFullscreen() is True
    windowsApi.getWindowInfo.assert_called_once_with(FOREGROUND_HWND)
    windowsApi.getMonitorInfo.assert_called_once_with(FOREGROUND_HWND)


def test_borderless_window_does_not_match_a_different_monitor(windowsApi: Mock) -> None:
    """해상도가 같아도 모니터 좌표가 다르면 전체화면 조건을 충족하지 않는다."""
    windowsApi.getMonitorInfo.return_value = do_not_disturb._MonitorInfo(
        do_not_disturb._Rect(1920, 0, 3840, 1080), do_not_disturb._Rect(1920, 0, 3840, 1040)
    )

    assert do_not_disturb.isForegroundFullscreen() is False


def test_borderless_window_can_be_maximized(windowsApi: Mock) -> None:
    """테두리 없는 앱은 최대화 플래그가 있어도 모니터를 덮으면 전체화면이다."""
    windowsApi.getWindowInfo.return_value = replace(
        windowsApi.getWindowInfo.return_value, style=WS_POPUP | WS_MAXIMIZE, isMaximized=True
    )

    assert do_not_disturb.isForegroundFullscreen() is True


@pytest.mark.parametrize(
    ("style", "clientBounds", "isMaximized", "expected"),
    (
        pytest.param(WS_CAPTION | WS_POPUP, PRIMARY_BOUNDS, True, False, id="maximized-caption"),
        pytest.param(
            WS_CAPTION | WS_POPUP,
            do_not_disturb._Rect(0, 30, 1920, 1080),
            False,
            False,
            id="caption-and-inset-client-area",
        ),
        pytest.param(WS_CAPTION | WS_POPUP, PRIMARY_BOUNDS, False, True, id="custom-caption-style"),
        pytest.param(
            WS_THICKFRAME | WS_POPUP, PRIMARY_BOUNDS, False, True, id="custom-resize-style"
        ),
        pytest.param(
            WS_THICKFRAME | WS_POPUP,
            do_not_disturb._Rect(0, 0, 0, 1080),
            False,
            False,
            id="invalid-client-area",
        ),
        pytest.param(
            WS_POPUP,
            do_not_disturb._Rect(8, 8, 1912, 1072),
            False,
            False,
            id="popup-with-custom-nonclient-border",
        ),
    ),
)
def test_fullscreen_uses_both_window_style_and_client_area(
    windowsApi: Mock,
    style: int,
    clientBounds: do_not_disturb._Rect,
    isMaximized: bool,
    expected: bool,
) -> None:
    """프레임 스타일과 실제 앱 콘텐츠 영역을 함께 확인한다."""
    windowsApi.getWindowInfo.return_value = replace(
        windowsApi.getWindowInfo.return_value,
        style=style | (WS_MAXIMIZE if isMaximized else 0),
        clientBounds=clientBounds,
        isMaximized=isMaximized,
    )

    assert do_not_disturb.isForegroundFullscreen() is expected


def test_borderless_window_allows_one_pixel_per_edge(windowsApi: Mock) -> None:
    """표시 영역과 모니터 경계의 1픽셀 오차를 허용한다."""
    bounds = do_not_disturb._Rect(-1, 1, 1919, 1081)
    windowsApi.getWindowInfo.return_value = replace(
        windowsApi.getWindowInfo.return_value, bounds=bounds, clientBounds=bounds
    )

    assert do_not_disturb.isForegroundFullscreen() is True


def test_exact_work_area_is_rejected_even_inside_edge_tolerance(windowsApi: Mock) -> None:
    """작업 영역이 1픽셀 차이인 경우에도 작업 영역만 채운 창은 제외한다."""
    workArea = do_not_disturb._Rect(0, 0, 1920, 1079)
    windowsApi.getWindowInfo.return_value = replace(
        windowsApi.getWindowInfo.return_value, bounds=workArea, clientBounds=workArea
    )
    windowsApi.getMonitorInfo.return_value = do_not_disturb._MonitorInfo(PRIMARY_BOUNDS, workArea)

    assert do_not_disturb.isForegroundFullscreen() is False


@pytest.mark.parametrize(
    "bounds",
    (
        pytest.param(PRIMARY_WORK_AREA, id="work-area"),
        pytest.param(do_not_disturb._Rect(0, 0, 1908, 1080), id="almost-fills-monitor"),
        pytest.param(do_not_disturb._Rect(-200, -100, 2100, 1200), id="oversized-window"),
        pytest.param(do_not_disturb._Rect(100, 0, 0, 1080), id="invalid-window-bounds"),
    ),
)
def test_borderless_window_must_match_monitor_edges(
    windowsApi: Mock, bounds: do_not_disturb._Rect
) -> None:
    """작업 영역, 부정확한 경계, 그리고 비정상 사각형을 제외한다."""
    windowsApi.getWindowInfo.return_value = replace(
        windowsApi.getWindowInfo.return_value, bounds=bounds
    )

    assert do_not_disturb.isForegroundFullscreen() is False


@pytest.mark.parametrize(
    "className",
    (
        pytest.param("Progman", id="desktop"),
        pytest.param("WorkerW", id="explorer-shell"),
        pytest.param("Shell_TrayWnd", id="primary-taskbar"),
        pytest.param("Shell_SecondaryTrayWnd", id="secondary-taskbar"),
    ),
)
def test_shell_windows_are_ignored(windowsApi: Mock, className: str) -> None:
    """전체 모니터를 덮더라도 바탕화면, 작업표시줄, Explorer 셸 창을 제외한다."""
    windowsApi.getWindowInfo.return_value = replace(
        windowsApi.getWindowInfo.return_value, className=className
    )

    assert do_not_disturb.isForegroundFullscreen() is False


@pytest.mark.parametrize("className", ("CabinetWClass", "ExploreWClass"))
@pytest.mark.parametrize(
    ("style", "bounds", "clientBounds", "expected"),
    (
        pytest.param(WS_POPUP, PRIMARY_BOUNDS, PRIMARY_BOUNDS, True, id="fullscreen"),
        pytest.param(
            WS_OVERLAPPEDWINDOW,
            do_not_disturb._Rect(100, 100, 1200, 800),
            do_not_disturb._Rect(108, 130, 1192, 792),
            False,
            id="windowed",
        ),
    ),
)
def test_file_explorer_windows_are_evaluated_for_fullscreen(
    windowsApi: Mock,
    className: str,
    style: int,
    bounds: do_not_disturb._Rect,
    clientBounds: do_not_disturb._Rect,
    expected: bool,
) -> None:
    """파일 탐색기 창도 창 스타일과 모니터를 채우는 영역을 보고 판단한다."""
    windowsApi.getWindowInfo.return_value = replace(
        windowsApi.getWindowInfo.return_value,
        className=className,
        style=style,
        bounds=bounds,
        clientBounds=clientBounds,
    )

    assert do_not_disturb.isForegroundFullscreen() is expected


@pytest.mark.parametrize("className", ("MainWindow", "OverlayWindow"))
def test_goodgood_windows_are_ignored_by_process_id(windowsApi: Mock, className: str) -> None:
    """클래스명과 무관하게 goodgood의 메인 창과 오버레이를 PID로 제외한다."""
    window = replace(windowsApi.getWindowInfo.return_value, className=className)
    windowsApi.getWindowInfo.return_value = window
    assert do_not_disturb.isForegroundFullscreen() is True

    windowsApi.getWindowInfo.return_value = replace(window, processId=os.getpid())
    assert do_not_disturb.isForegroundFullscreen() is False


@pytest.mark.parametrize("hwnd", (None, 0))
def test_no_foreground_window_is_safe(windowsApi: Mock, hwnd: int | None) -> None:
    """활성 HWND가 없으면 창 정보와 모니터 정보를 조회하지 않는다."""
    windowsApi.getForegroundWindow.return_value = hwnd

    assert do_not_disturb.isForegroundFullscreen() is False
    windowsApi.getWindowInfo.assert_not_called()
    windowsApi.getMonitorInfo.assert_not_called()


def test_unavailable_window_information_is_safe(windowsApi: Mock) -> None:
    """무효하거나 볼 수 없는 HWND의 정보를 얻지 못하면 판별을 중단한다."""
    windowsApi.getWindowInfo.return_value = None

    assert do_not_disturb.isForegroundFullscreen() is False
    windowsApi.getWindowInfo.assert_called_once_with(FOREGROUND_HWND)
    windowsApi.getMonitorInfo.assert_not_called()


@pytest.mark.parametrize(
    "monitor",
    (
        pytest.param(None, id="missing-monitor"),
        pytest.param(
            do_not_disturb._MonitorInfo(
                do_not_disturb._Rect(1920, 0, 1920, 1080), PRIMARY_WORK_AREA
            ),
            id="invalid-monitor-bounds",
        ),
        pytest.param(
            do_not_disturb._MonitorInfo(PRIMARY_BOUNDS, do_not_disturb._Rect(0, 0, 1930, 1080)),
            id="work-area-outside-monitor",
        ),
    ),
)
def test_unavailable_monitor_information_is_safe(
    windowsApi: Mock, monitor: do_not_disturb._MonitorInfo | None
) -> None:
    """비정상적인 모니터 정보는 안전하게 처리한다."""
    windowsApi.getMonitorInfo.return_value = monitor

    assert do_not_disturb.isForegroundFullscreen() is False


@pytest.mark.parametrize("method", ("getForegroundWindow", "getWindowInfo", "getMonitorInfo"))
def test_windows_api_failure_returns_false(windowsApi: Mock, method: str) -> None:
    """Windows API 예외를 감지 인터페이스 밖으로 보내지 않는다."""
    getattr(windowsApi, method).side_effect = OSError("Windows API failed")

    assert do_not_disturb.isForegroundFullscreen() is False


def test_foreground_window_changed_during_detection_is_ignored(windowsApi: Mock) -> None:
    """조회 도중 활성 HWND가 바뀌면 이전 창의 전체화면 상태를 반환하지 않는다."""
    windowsApi.getForegroundWindow.side_effect = (FOREGROUND_HWND, FOREGROUND_HWND + 1)

    assert do_not_disturb.isForegroundFullscreen() is False


def _setNativeRect(rect: RECT, bounds: do_not_disturb._Rect) -> None:
    """모킹된 Win32 호출의 출력 사각형을 채운다."""
    rect.left, rect.top, rect.right, rect.bottom = (
        bounds.left,
        bounds.top,
        bounds.right,
        bounds.bottom,
    )


@pytest.fixture
def mockedNativeDlls(monkeypatch: pytest.MonkeyPatch) -> tuple[Mock, Mock]:
    """실제 바인딩을 사용하되 서브 시스템의 DLL과 반환 값을 대체한다."""
    workArea = do_not_disturb._Rect(-2560, -200, 0, 1192)
    user32 = Mock()
    dwmapi = Mock()
    user32.GetForegroundWindow.return_value = FOREGROUND_HWND
    user32.IsWindow.return_value = True
    user32.IsWindowVisible.return_value = True
    user32.IsIconic.return_value = False
    user32.GetDesktopWindow.return_value = 0x1111
    user32.GetShellWindow.return_value = 0x2222
    user32.MonitorFromWindow.return_value = SECONDARY_MONITOR
    user32.SetThreadDpiAwarenessContext.return_value = PREVIOUS_DPI_CONTEXT

    def fillProcessId(_hwnd: int, processIdPointer: object) -> int:
        processIdPointer._obj.value = os.getpid() + 1
        return 9021

    def fillClassName(_hwnd: int, buffer: object, _capacity: int) -> int:
        buffer.value = "Chrome_WidgetWin_1"
        return len(buffer.value)

    def fillWindowInfo(_hwnd: int, infoPointer: object) -> bool:
        info = infoPointer._obj
        info.dwStyle = WS_POPUP
        _setNativeRect(info.rcWindow, do_not_disturb._Rect(-2568, -208, 8, 1248))
        _setNativeRect(info.rcClient, SECONDARY_BOUNDS)
        return True

    def fillMonitorInfo(_monitor: int, infoPointer: object) -> bool:
        info = infoPointer._obj
        _setNativeRect(info.rcMonitor, SECONDARY_BOUNDS)
        _setNativeRect(info.rcWork, workArea)
        return True

    def fillDwmAttribute(_hwnd: int, attribute: int, valuePointer: object, _size: int) -> int:
        if attribute == DWMWA_CLOAKED:
            valuePointer._obj.value = 0
        else:
            assert attribute == DWMWA_EXTENDED_FRAME_BOUNDS
            _setNativeRect(valuePointer._obj, SECONDARY_BOUNDS)
        return 0

    user32.GetWindowThreadProcessId.side_effect = fillProcessId
    user32.GetClassNameW.side_effect = fillClassName
    user32.GetWindowInfo.side_effect = fillWindowInfo
    user32.GetMonitorInfoW.side_effect = fillMonitorInfo
    dwmapi.DwmGetWindowAttribute.side_effect = fillDwmAttribute
    dlls = {"user32": user32, "dwmapi": dwmapi}
    monkeypatch.setattr(ctypes, "WinDLL", lambda name, **_kwargs: dlls[name], raising=False)
    monkeypatch.setattr(do_not_disturb, "_getWindowsApi", do_not_disturb._WindowsApi)
    return user32, dwmapi


def test_native_adapter_prefers_dwm_visible_bounds(mockedNativeDlls: tuple[Mock, Mock]) -> None:
    """원시 창 프레임이 모니터를 벗어나면 DWM 표시 영역을 사용한다."""
    user32, _ = mockedNativeDlls

    assert do_not_disturb.isForegroundFullscreen() is True
    assert user32.MonitorFromWindow.call_args.args[0] == FOREGROUND_HWND
    assert user32.GetMonitorInfoW.call_args.args[0] == SECONDARY_MONITOR
    assert user32.SetThreadDpiAwarenessContext.call_args_list == [
        call(-4),
        call(PREVIOUS_DPI_CONTEXT),
    ]


def test_native_adapter_reads_maximize_style(mockedNativeDlls: tuple[Mock, Mock]) -> None:
    """Win32의 WS_MAXIMIZE 플래그를 읽어 제목 표시줄이 있는 최대화 창을 제외한다."""
    user32, _ = mockedNativeDlls
    fillWindowInfo = user32.GetWindowInfo.side_effect

    def fillMaximizedWindow(hwnd: int, infoPointer: object) -> bool:
        result = fillWindowInfo(hwnd, infoPointer)
        infoPointer._obj.dwStyle = WS_OVERLAPPEDWINDOW | WS_MAXIMIZE
        return result

    user32.GetWindowInfo.side_effect = fillMaximizedWindow

    assert do_not_disturb.isForegroundFullscreen() is False


@pytest.mark.parametrize(
    ("rawBounds", "clientBounds", "expected"),
    (
        pytest.param(SECONDARY_BOUNDS, SECONDARY_BOUNDS, True, id="window-and-client-match"),
        pytest.param(
            do_not_disturb._Rect(-2568, -208, 8, 1248),
            SECONDARY_BOUNDS,
            False,
            id="oversized-window-with-matching-client",
        ),
        pytest.param(
            do_not_disturb._Rect(-2567, -207, 7, 1247),
            do_not_disturb._Rect(-2552, -192, -8, 1232),
            False,
            id="oversized-window-with-inset-client",
        ),
    ),
)
def test_native_adapter_uses_win32_bounds_when_dwm_is_unavailable(
    mockedNativeDlls: tuple[Mock, Mock],
    rawBounds: do_not_disturb._Rect,
    clientBounds: do_not_disturb._Rect,
    expected: bool,
) -> None:
    """DWM 표시 영역 조회가 실패하면 Win32 창 영역과 클라이언트 영역을 비교한다."""
    user32, dwmapi = mockedNativeDlls
    fillWindowInfo = user32.GetWindowInfo.side_effect
    fillDwmAttribute = dwmapi.DwmGetWindowAttribute.side_effect

    def fillWin32Bounds(hwnd: int, infoPointer: object) -> bool:
        result = fillWindowInfo(hwnd, infoPointer)
        info = infoPointer._obj
        _setNativeRect(info.rcWindow, rawBounds)
        _setNativeRect(info.rcClient, clientBounds)
        return result

    def failDwmBounds(hwnd: int, attribute: int, valuePointer: object, size: int) -> int:
        if attribute == DWMWA_EXTENDED_FRAME_BOUNDS:
            return -1
        return fillDwmAttribute(hwnd, attribute, valuePointer, size)

    user32.GetWindowInfo.side_effect = fillWin32Bounds
    dwmapi.DwmGetWindowAttribute.side_effect = failDwmBounds

    assert do_not_disturb.isForegroundFullscreen() is expected


@pytest.mark.parametrize(
    ("method", "result"),
    (
        pytest.param("IsWindow", False, id="invalid-hwnd"),
        pytest.param("IsWindowVisible", False, id="hidden-window"),
        pytest.param("IsIconic", True, id="minimized-window"),
        pytest.param("GetDesktopWindow", FOREGROUND_HWND, id="desktop-handle"),
        pytest.param("GetShellWindow", FOREGROUND_HWND, id="shell-handle"),
    ),
)
def test_native_adapter_filters_ineligible_windows(
    mockedNativeDlls: tuple[Mock, Mock], method: str, result: int
) -> None:
    """Win32에서 감지 대상이 아닌 HWND를 반환하면 모니터를 조회하지 않는다."""
    user32, _ = mockedNativeDlls
    getattr(user32, method).return_value = result

    assert do_not_disturb.isForegroundFullscreen() is False
    user32.MonitorFromWindow.assert_not_called()


@pytest.mark.parametrize(
    ("hresult", "cloakedFlag"),
    (pytest.param(0, 1, id="cloaked"), pytest.param(-1, 0, id="failed")),
)
def test_native_adapter_requires_an_uncloaked_window(
    mockedNativeDlls: tuple[Mock, Mock], hresult: int, cloakedFlag: int
) -> None:
    """DWM에서 가려져 있거나 숨김 상태를 조회할 수 없는 창은 제외한다."""
    user32, dwmapi = mockedNativeDlls

    def fillCloakedFlag(_hwnd: int, attribute: int, valuePointer: object, _size: int) -> int:
        assert attribute == DWMWA_CLOAKED
        valuePointer._obj.value = cloakedFlag
        return hresult

    dwmapi.DwmGetWindowAttribute.side_effect = fillCloakedFlag

    assert do_not_disturb.isForegroundFullscreen() is False
    user32.MonitorFromWindow.assert_not_called()


def test_native_dpi_context_is_restored_when_a_call_fails(
    mockedNativeDlls: tuple[Mock, Mock],
) -> None:
    """창 정보 조회에서 예외가 발생해도 호출 스레드의 DPI 설정을 복구한다."""
    user32, _ = mockedNativeDlls
    user32.GetWindowInfo.side_effect = OSError("GetWindowInfo failed")

    assert do_not_disturb.isForegroundFullscreen() is False
    assert user32.SetThreadDpiAwarenessContext.call_args_list == [
        call(-4),
        call(PREVIOUS_DPI_CONTEXT),
    ]


def test_native_adapter_skips_detection_if_dpi_context_is_unsupported(
    mockedNativeDlls: tuple[Mock, Mock],
) -> None:
    """DPI 컨텍스트를 설정할 수 없으면 서로 다른 좌표계를 비교하지 않는다."""
    user32, _ = mockedNativeDlls
    user32.SetThreadDpiAwarenessContext.return_value = None

    assert do_not_disturb.isForegroundFullscreen() is False
    user32.GetWindowInfo.assert_not_called()
    user32.MonitorFromWindow.assert_not_called()


def test_non_windows_import_and_fallback() -> None:
    """WinDLL이 없는 환경에서도 최초 import와 감지 실패를 안전하게 처리한다."""
    code = """
import ctypes
import ctypes.wintypes
import sys

sys.platform = "linux"
if hasattr(ctypes, "WinDLL"):
    del ctypes.WinDLL

from desktop.system.do_not_disturb import isForegroundFullscreen

assert isForegroundFullscreen() is False
"""
    process = subprocess.run(
        [sys.executable, "-c", code],
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )

    assert process.returncode == 0, process.stderr
