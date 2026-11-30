"""설정된 Windows 전역 단축키를 등록하고 처리한다."""

from __future__ import annotations

import ctypes
import logging
import sys
from collections.abc import Callable
from ctypes.wintypes import BOOL, HWND, MSG, UINT
from typing import SupportsInt

from PySide6.QtCore import QAbstractNativeEventFilter, QByteArray, Qt, QThread
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QApplication

_LOGGER = logging.getLogger(__name__)
_IS_WINDOWS = sys.platform == "win32"
_HOTKEY_ID = 1
_WM_HOTKEY = 0x0312
_MOD_NOREPEAT = 0x4000
_ERROR_HOTKEY_ALREADY_REGISTERED = 1409
_ERROR_HOTKEY_NOT_REGISTERED = 1419
_MODIFIERS = {
    Qt.KeyboardModifier.AltModifier: 0x0001,
    Qt.KeyboardModifier.ControlModifier: 0x0002,
    Qt.KeyboardModifier.ShiftModifier: 0x0004,
    Qt.KeyboardModifier.MetaModifier: 0x0008,
}
_VIRTUAL_KEYS = {
    Qt.Key.Key_Backspace: 0x08,
    Qt.Key.Key_Tab: 0x09,
    Qt.Key.Key_Return: 0x0D,
    Qt.Key.Key_Escape: 0x1B,
    Qt.Key.Key_Space: 0x20,
    Qt.Key.Key_PageUp: 0x21,
    Qt.Key.Key_PageDown: 0x22,
    Qt.Key.Key_End: 0x23,
    Qt.Key.Key_Home: 0x24,
    Qt.Key.Key_Left: 0x25,
    Qt.Key.Key_Up: 0x26,
    Qt.Key.Key_Right: 0x27,
    Qt.Key.Key_Down: 0x28,
    Qt.Key.Key_Insert: 0x2D,
    Qt.Key.Key_Delete: 0x2E,
}


def parseHotkey(shortcut: str) -> tuple[int, int]:
    """Qt 단일 조합을 Windows 보조 키 비트와 가상 키 코드로 변환한다."""
    sequence = QKeySequence.fromString(shortcut.strip(), QKeySequence.SequenceFormat.PortableText)
    if sequence.count() != 1 or "," in shortcut:
        raise ValueError("단축키는 하나의 키 조합이어야 합니다.")

    combination = sequence[0]
    qtModifiers = combination.keyboardModifiers()
    modifiers = sum(flag for modifier, flag in _MODIFIERS.items() if qtModifiers & modifier)
    if not modifiers or modifiers.bit_count() != shortcut.count("+"):
        raise ValueError("지원하는 보조 키와 일반 키를 조합해야 합니다.")

    key = combination.key()
    if Qt.Key.Key_0 <= key <= Qt.Key.Key_9 or Qt.Key.Key_A <= key <= Qt.Key.Key_Z:
        return modifiers, int(key)
    # F12는 Windows 디버거용으로 예약되어 있다.
    if Qt.Key.Key_F1 <= key <= Qt.Key.Key_F24 and key != Qt.Key.Key_F12:
        return modifiers, 0x70 + int(key) - int(Qt.Key.Key_F1)
    virtualKey = _VIRTUAL_KEYS.get(key)
    if virtualKey is None:
        raise ValueError("전역 단축키에서 지원하지 않는 키입니다.")
    return modifiers, virtualKey


def _loadUser32() -> ctypes.WinDLL:
    """GUI 스레드의 단축키 등록과 해제에 필요한 Win32 함수를 준비한다."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.RegisterHotKey.argtypes = (HWND, ctypes.c_int, UINT, UINT)
    user32.RegisterHotKey.restype = BOOL
    user32.UnregisterHotKey.argtypes = (HWND, ctypes.c_int)
    user32.UnregisterHotKey.restype = BOOL
    return user32


class HotkeyManager(QAbstractNativeEventFilter):
    """Qt GUI 스레드에서 전역 단축키 하나의 수명과 입력을 관리한다."""

    def __init__(self, app: QApplication, shortcut: str, callback: Callable[[], None]) -> None:
        """설정된 조합과 동작을 보관하고 앱 종료 시 해제를 연결한다."""
        super().__init__()
        self._app = app
        self._shortcut = shortcut
        self._callback = callback
        self._user32: ctypes.WinDLL | None = None
        app.aboutToQuit.connect(self.unregister)

    def isRegistered(self) -> bool:
        """전역 단축키가 등록되어 있는지 반환한다."""
        return self._user32 is not None

    def register(self) -> bool:
        """설정된 조합을 등록하고 성공 여부를 반환한다."""
        if self.isRegistered():
            return True
        if not _IS_WINDOWS:
            return False
        if QThread.currentThread() != self._app.thread():
            _LOGGER.warning("전역 단축키는 GUI 스레드에서 등록해야 합니다.")
            return False

        try:
            modifiers, virtualKey = parseHotkey(self._shortcut)
        except ValueError as error:
            _LOGGER.warning("전역 단축키 %r 형식 오류. %s", self._shortcut, error)
            return False

        try:
            user32 = _loadUser32()
            self._app.installNativeEventFilter(self)
        except (OSError, RuntimeError) as error:
            _LOGGER.warning("전역 단축키 초기화 실패. %s", error)
            return False

        try:
            if user32.RegisterHotKey(None, _HOTKEY_ID, modifiers | _MOD_NOREPEAT, virtualKey):
                self._user32 = user32
                return True
            errorCode = ctypes.get_last_error()
        except OSError as error:
            _LOGGER.warning("전역 단축키 %r 등록 호출 실패. %s", self._shortcut, error)
            return False
        finally:
            if self._user32 is None:
                self._app.removeNativeEventFilter(self)

        if errorCode == _ERROR_HOTKEY_ALREADY_REGISTERED:
            _LOGGER.warning("전역 단축키 %r 충돌 (Windows 오류 %d)", self._shortcut, errorCode)
        else:
            _LOGGER.warning("전역 단축키 %r 등록 실패 (Windows 오류 %d)", self._shortcut, errorCode)
        return False

    def unregister(self) -> None:
        """등록한 GUI 스레드에서 단축키를 해제하고 이벤트 필터를 제거한다."""
        if self._user32 is None:
            return
        if QThread.currentThread() != self._app.thread():
            _LOGGER.warning("전역 단축키는 GUI 스레드에서 해제해야 합니다.")
            return

        if not self._user32.UnregisterHotKey(None, _HOTKEY_ID):
            errorCode = ctypes.get_last_error()
            _LOGGER.warning("전역 단축키 %r 해제 실패 (Windows 오류 %d)", self._shortcut, errorCode)
            if errorCode != _ERROR_HOTKEY_NOT_REGISTERED:
                return

        self._app.removeNativeEventFilter(self)
        self._user32 = None

    def nativeEventFilter(
        self, eventType: QByteArray | bytes, message: SupportsInt
    ) -> tuple[bool, int]:
        """이 클래스가 등록한 스레드의 WM_HOTKEY를 처리한다."""
        # Qt 6.12의 Windows 디스패처는 창 없는 스레드 메시지도 generic으로 전달한다.
        if not self.isRegistered() or eventType not in (
            b"windows_generic_MSG",
            b"windows_dispatcher_MSG",
        ):
            return False, 0
        address = int(message)
        if not address:
            return False, 0

        event = MSG.from_address(address)
        if event.message != _WM_HOTKEY or event.hWnd or event.wParam != _HOTKEY_ID:
            return False, 0

        self._callback()
        return True, 0
