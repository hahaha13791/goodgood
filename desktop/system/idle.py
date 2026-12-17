"""Windows 현재 세션의 마지막 입력 시각으로 유휴 상태를 확인한다."""

from __future__ import annotations

import ctypes
import sys
from ctypes.wintypes import BOOL, UINT
from functools import cache

_IS_WINDOWS = sys.platform == "win32"
_IDLE_THRESHOLD_MS = 5 * 60 * 1000
_TICK_RANGE = 1 << 32


class _LastInputInfo(ctypes.Structure):
    _fields_ = (("cbSize", UINT), ("dwTime", ctypes.c_uint32))


@cache
def _loadWindowsApi() -> tuple[ctypes.WinDLL, ctypes.WinDLL] | None:
    if not _IS_WINDOWS:
        return None
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.GetLastInputInfo.argtypes = (ctypes.POINTER(_LastInputInfo),)
    user32.GetLastInputInfo.restype = BOOL
    kernel32.GetTickCount64.argtypes = ()
    kernel32.GetTickCount64.restype = ctypes.c_uint64
    return user32, kernel32


def isInputIdle() -> bool | None:
    """마지막 입력 후 5분이 지났는지 확인하고, 알 수 없으면 None을 반환한다."""
    try:
        api = _loadWindowsApi()
        if api is None:
            return None
        user32, kernel32 = api
        info = _LastInputInfo(cbSize=ctypes.sizeof(_LastInputInfo))
        if not user32.GetLastInputInfo(ctypes.byref(info)):
            return None
        currentTick = kernel32.GetTickCount64()
    except (AttributeError, OSError, ctypes.ArgumentError):
        return None

    # 마지막 입력 시각은 32비트이므로 가동 시간과 빼기한 뒤 같은 범위로 맞춘다.
    elapsed = (currentTick - info.dwTime) % _TICK_RANGE
    # 부팅 이전의 입력이나, 미래 시각과 구분할 수 없는 값은 사용하지 않는다.
    if elapsed > currentTick or elapsed >= _TICK_RANGE // 2:
        return None
    return elapsed >= _IDLE_THRESHOLD_MS
