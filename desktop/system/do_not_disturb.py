"""Windows 전체화면 감지, 상태 모니터링 및 오버레이 방해 금지를 관리한다."""

from __future__ import annotations

import ctypes
import logging
import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from ctypes.wintypes import BOOL, DWORD, HMONITOR, HWND, LONG, LPWSTR, RECT, UINT, WORD
from dataclasses import dataclass
from functools import cache

from PySide6.QtCore import QCoreApplication, QObject, QTimer, Signal, Slot

_LOGGER = logging.getLogger(__name__)
_IS_WINDOWS = sys.platform == "win32"
_DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
_DWMWA_EXTENDED_FRAME_BOUNDS = 9
_DWMWA_CLOAKED = 14
_MONITOR_DEFAULTTONULL = 0
_WS_CAPTION = 0x00C00000
_WS_MAXIMIZE = 0x01000000
_CLASS_NAME_MAX_LEN = 256
_EDGE_TOLERANCE_PX = 1
_POLL_INTERVAL_MS = 500
_SHELL_WINDOW_CLASSES = frozenset({"progman", "workerw", "shell_traywnd", "shell_secondarytraywnd"})


@dataclass(frozen=True)
class _Rect:
    left: int
    top: int
    right: int
    bottom: int

    @classmethod
    def fromNative(cls, rect: RECT) -> _Rect:
        return cls(rect.left, rect.top, rect.right, rect.bottom)

    def isValid(self) -> bool:
        return self.left < self.right and self.top < self.bottom

    def isContaining(self, other: _Rect) -> bool:
        return (
            self.left <= other.left
            and self.top <= other.top
            and self.right >= other.right
            and self.bottom >= other.bottom
        )

    def isMatching(self, other: _Rect) -> bool:
        return (
            abs(self.left - other.left) <= _EDGE_TOLERANCE_PX
            and abs(self.top - other.top) <= _EDGE_TOLERANCE_PX
            and abs(self.right - other.right) <= _EDGE_TOLERANCE_PX
            and abs(self.bottom - other.bottom) <= _EDGE_TOLERANCE_PX
        )


@dataclass(frozen=True)
class _WindowInfo:
    processId: int
    className: str
    style: int
    isMaximized: bool
    bounds: _Rect
    clientBounds: _Rect


@dataclass(frozen=True)
class _MonitorInfo:
    bounds: _Rect
    workArea: _Rect


class _NativeWindowInfo(ctypes.Structure):
    _fields_ = (
        ("cbSize", DWORD),
        ("rcWindow", RECT),
        ("rcClient", RECT),
        ("dwStyle", DWORD),
        ("dwExStyle", DWORD),
        ("dwWindowStatus", DWORD),
        ("cxWindowBorders", UINT),
        ("cyWindowBorders", UINT),
        ("atomWindowType", WORD),
        ("wCreatorVersion", WORD),
    )


class _NativeMonitorInfo(ctypes.Structure):
    _fields_ = (("cbSize", DWORD), ("rcMonitor", RECT), ("rcWork", RECT), ("dwFlags", DWORD))


class _WindowsApi:
    """Win32 호출과 네이티브 구조체 변환을 담당한다."""

    def __init__(self) -> None:
        user32 = self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        dwmapi = self._dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)

        user32.GetForegroundWindow.argtypes = ()
        user32.GetForegroundWindow.restype = HWND
        user32.GetDesktopWindow.argtypes = ()
        user32.GetDesktopWindow.restype = HWND
        user32.GetShellWindow.argtypes = ()
        user32.GetShellWindow.restype = HWND
        user32.IsWindow.argtypes = (HWND,)
        user32.IsWindow.restype = BOOL
        user32.IsWindowVisible.argtypes = (HWND,)
        user32.IsWindowVisible.restype = BOOL
        user32.IsIconic.argtypes = (HWND,)
        user32.IsIconic.restype = BOOL
        user32.GetWindowThreadProcessId.argtypes = (HWND, ctypes.POINTER(DWORD))
        user32.GetWindowThreadProcessId.restype = DWORD
        user32.GetClassNameW.argtypes = (HWND, LPWSTR, ctypes.c_int)
        user32.GetClassNameW.restype = ctypes.c_int
        user32.GetWindowInfo.argtypes = (HWND, ctypes.POINTER(_NativeWindowInfo))
        user32.GetWindowInfo.restype = BOOL
        user32.MonitorFromWindow.argtypes = (HWND, DWORD)
        user32.MonitorFromWindow.restype = HMONITOR
        user32.GetMonitorInfoW.argtypes = (HMONITOR, ctypes.POINTER(_NativeMonitorInfo))
        user32.GetMonitorInfoW.restype = BOOL
        user32.SetThreadDpiAwarenessContext.argtypes = (ctypes.c_void_p,)
        user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
        dwmapi.DwmGetWindowAttribute.argtypes = (HWND, DWORD, ctypes.c_void_p, DWORD)
        dwmapi.DwmGetWindowAttribute.restype = LONG

    @contextmanager
    def physicalCoordinates(self) -> Iterator[None]:
        """창과 모니터 좌표를 물리 픽셀로 조회하고 호출 스레드의 DPI 설정을 복원한다."""
        # DWM 프레임 좌표에는 DPI 가상화가 적용되지 않으므로 Win32 조회의 좌표계를 맞춘다.
        # https://learn.microsoft.com/windows/win32/api/winuser/nf-winuser-getwindowrect
        setContext = self._user32.SetThreadDpiAwarenessContext
        previousContext = setContext(_DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)
        if not previousContext:
            raise OSError("호출 스레드의 DPI 설정을 전환하지 못했습니다.")
        try:
            yield
        finally:
            if not setContext(previousContext):
                raise OSError("호출 스레드의 DPI 설정을 복원하지 못했습니다.")

    def getForegroundWindow(self) -> int | None:
        return self._user32.GetForegroundWindow()

    def getWindowInfo(self, hwnd: int) -> _WindowInfo | None:
        user32 = self._user32
        if not user32.IsWindow(hwnd) or not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return None
        if hwnd in (user32.GetDesktopWindow(), user32.GetShellWindow()):
            return None

        getAttribute = self._dwmapi.DwmGetWindowAttribute
        cloaked = DWORD()
        result = getAttribute(hwnd, _DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
        if result < 0 or cloaked.value:
            return None

        processId = DWORD()
        className = ctypes.create_unicode_buffer(_CLASS_NAME_MAX_LEN)
        nativeInfo = _NativeWindowInfo(cbSize=ctypes.sizeof(_NativeWindowInfo))
        if (
            not user32.GetWindowThreadProcessId(hwnd, ctypes.byref(processId))
            or not user32.GetClassNameW(hwnd, className, len(className))
            or not user32.GetWindowInfo(hwnd, ctypes.byref(nativeInfo))
        ):
            return None

        visibleBounds = RECT()
        # DWM 조회에 실패하면 rcWindow를 그대로 사용한다. rcClient만으로는
        # rcWindow에 포함된 크기 조절 테두리가 실제로 보이는지 결정할 수 없다.
        if (
            getAttribute(
                hwnd, _DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(visibleBounds), ctypes.sizeof(RECT)
            )
            < 0
        ):
            visibleBounds = nativeInfo.rcWindow
        return _WindowInfo(
            processId.value,
            className.value,
            nativeInfo.dwStyle,
            bool(nativeInfo.dwStyle & _WS_MAXIMIZE),
            _Rect.fromNative(visibleBounds),
            _Rect.fromNative(nativeInfo.rcClient),
        )

    def getMonitorInfo(self, hwnd: int) -> _MonitorInfo | None:
        monitor = self._user32.MonitorFromWindow(hwnd, _MONITOR_DEFAULTTONULL)
        if not monitor:
            return None
        nativeInfo = _NativeMonitorInfo(cbSize=ctypes.sizeof(_NativeMonitorInfo))
        if not self._user32.GetMonitorInfoW(monitor, ctypes.byref(nativeInfo)):
            return None
        return _MonitorInfo(
            _Rect.fromNative(nativeInfo.rcMonitor), _Rect.fromNative(nativeInfo.rcWork)
        )


@cache
def _getWindowsApi() -> _WindowsApi | None:
    return _WindowsApi() if _IS_WINDOWS else None


def _isFullscreen(window: _WindowInfo, monitor: _MonitorInfo) -> bool:
    bounds = monitor.bounds
    workArea = monitor.workArea
    if not bounds.isValid() or not workArea.isValid() or not bounds.isContaining(workArea):
        return False
    if not window.bounds.isValid() or not window.bounds.isMatching(bounds):
        return False
    # 작업표시줄 예약 영역이 허용 오차 이내여도 작업 영역만 채운 창은 제외한다.
    if window.bounds == workArea and workArea != bounds:
        return False
    # 전체화면 전환 뒤에도 최대화 상태를 유지하는 앱이 있으므로 프레임 정보와 함께 본다.
    # https://chromium.googlesource.com/chromium/src/+/lkgr/ui/views/win/fullscreen_handler.cc
    if window.isMaximized and (window.style & _WS_CAPTION) == _WS_CAPTION:
        return False
    # 커스텀 프레임과 확장 테두리는 스타일 비트 외에도 실제 콘텐츠 영역을 확인해야 한다.
    return window.clientBounds.isValid() and window.clientBounds.isMatching(bounds)


def isForegroundFullscreen() -> bool:
    """현재 활성 창이 전체화면이면 True, 조회할 수 없거나 대상에서 제외되면 False를 반환한다."""
    try:
        api = _getWindowsApi()
        if api is None:
            return False
        hwnd = api.getForegroundWindow()
        if not hwnd:
            return False

        with api.physicalCoordinates():
            window = api.getWindowInfo(hwnd)
            if (
                window is None
                or window.processId <= 0
                or window.processId == os.getpid()
                or window.className.casefold() in _SHELL_WINDOW_CLASSES
            ):
                return False
            monitor = api.getMonitorInfo(hwnd)
            if monitor is None or not _isFullscreen(window, monitor):
                return False

        # 다른 프로세스의 창은 조회 중에도 포커스를 잃거나 사라질 수 있다.
        return api.getForegroundWindow() == hwnd
    except (AttributeError, OSError, ctypes.ArgumentError) as error:
        _LOGGER.debug("Windows 전체화면 정보 조회 실패. %s", error)
        return False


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


class DoNotDisturbState:
    """오버레이 제어에 필요한 방해 금지 상태를 보관한다."""

    def __init__(self) -> None:
        """전체화면, 뉴스 갱신 일시정지, 자동 복구 대기 상태를 초기화한다."""
        self._isFullscreen = False
        self._isNewsDisplayPaused = False
        self._hasPendingRestore = False

    def isFullscreen(self) -> bool:
        """현재 전체화면에 따른 자동 숨김이 적용 중인지 반환한다."""
        return self._isFullscreen

    def canShowOverlay(self) -> bool:
        """사용자가 명시적으로 오버레이를 표시할 수 있는지 반환한다."""
        return not self._isFullscreen

    def isNewsDisplayPaused(self) -> bool:
        """사용자가 새 뉴스 이미지 갱신을 일시정지했는지 반환한다."""
        return self._isNewsDisplayPaused

    def setNewsDisplayPaused(self, isPaused: bool) -> None:
        """사용자의 일시정지 상태만 변경한다."""
        self._isNewsDisplayPaused = isPaused

    def hasPendingRestore(self) -> bool:
        """이번 전체화면 진입으로 숨긴 오버레이가 복구 후보인지 반환한다."""
        return self._hasPendingRestore

    def cancelOverlayRestoration(self) -> None:
        """사용자가 직접 숨긴 오버레이를 나중에 자동으로 표시하지 않는다."""
        self._hasPendingRestore = False

    def setFullscreen(self, isFullscreen: bool, isOverlayVisible: bool) -> bool | None:
        """실제 오버레이에 필요한 표시 여부를 반환한다. 변경할 필요가 없으면 None."""
        if self._isFullscreen == isFullscreen:
            return None

        self._isFullscreen = isFullscreen
        if isFullscreen:
            self._hasPendingRestore = isOverlayVisible
            return False if isOverlayVisible else None

        # 일시정지는 뉴스 갱신에만 적용하고 기존 오버레이는 복구한다.
        canRestoreOverlay = self._hasPendingRestore
        self._hasPendingRestore = False
        return True if canRestoreOverlay and not isOverlayVisible else None
