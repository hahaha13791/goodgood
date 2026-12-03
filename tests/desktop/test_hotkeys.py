"""오프스크린 Qt에서 Windows 전역 단축키의 설정과 생명주기를 검증한다."""

import ctypes
import json
import logging
from collections.abc import Iterator
from ctypes.wintypes import MSG
from pathlib import Path
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QByteArray, QCoreApplication, QEvent, Qt, QThread, QTimer
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

from desktop import main as desktop_main
from desktop.main_window import MainWindow
from desktop.settings.settings_store import DEFAULT_SETTINGS, loadSettings
from desktop.system import hotkeys
from desktop.system.hotkeys import HotkeyManager, parseHotkey
from desktop.widgets.tray_menu import SystemTray

WM_HOTKEY = 0x0312
MOD_NOREPEAT = 0x4000


@pytest.fixture
def user32Mock(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """운영체제의 전역 단축키를 건드리지 않도록 Windows API를 대체한다."""
    user32 = Mock(spec=["RegisterHotKey", "UnregisterHotKey"])
    user32.RegisterHotKey.return_value = True
    user32.UnregisterHotKey.return_value = True
    monkeypatch.setattr(hotkeys, "_IS_WINDOWS", True)
    monkeypatch.setattr(hotkeys, "_loadUser32", lambda: user32)
    return user32


@pytest.fixture
def nativeFilterSpies(qtApp: QApplication, monkeypatch: pytest.MonkeyPatch) -> tuple[Mock, Mock]:
    """Qt 필터를 실제로 설치하고 제거하면서 호출을 기록한다."""
    install = Mock(wraps=qtApp.installNativeEventFilter)
    remove = Mock(wraps=qtApp.removeNativeEventFilter)
    monkeypatch.setattr(qtApp, "installNativeEventFilter", install)
    monkeypatch.setattr(qtApp, "removeNativeEventFilter", remove)
    return install, remove


@pytest.fixture
def hotkeyManager(
    qtApp: QApplication, mainWindow: MainWindow, user32Mock: Mock
) -> Iterator[HotkeyManager]:
    """기본 단축키 관리자를 제공하고 테스트 종료 시 등록 상태를 정리한다."""
    manager = HotkeyManager(qtApp, DEFAULT_SETTINGS.toggle_hotkey, mainWindow.toggleOverlay)
    try:
        yield manager
    finally:
        manager.unregister()


def _dispatchNativeMessage(
    manager: HotkeyManager,
    eventType: bytes,
    hotkeyId: int,
    messageCode: int = WM_HOTKEY,
    hwnd: int | None = None,
) -> tuple[bool, int]:
    """실제 Win32 MSG 구조로 네이티브 이벤트 필터를 호출한다."""
    message = MSG()
    message.hWnd = hwnd
    message.message = messageCode
    message.wParam = hotkeyId
    return manager.nativeEventFilter(QByteArray(eventType), ctypes.addressof(message))


@pytest.mark.parametrize(
    ("shortcut", "modifiers", "virtualKey"),
    (
        pytest.param(DEFAULT_SETTINGS.toggle_hotkey, 0x0003, 0x4E, id="default"),
        pytest.param("Alt+Shift+F6", 0x0005, 0x75, id="function"),
        pytest.param("Ctrl+Meta+4", 0x000A, 0x34, id="digit"),
        pytest.param("Shift+Delete", 0x0004, 0x2E, id="navigation"),
    ),
)
def test_parse_hotkey_converts_modifiers_and_virtual_key(
    shortcut: str, modifiers: int, virtualKey: int
) -> None:
    """기본 단축키와 지원하는 일반 조합을 Win32 값으로 변환한다."""
    assert parseHotkey(shortcut) == (modifiers, virtualKey)


@pytest.mark.parametrize(
    "shortcut",
    (
        pytest.param("", id="empty"),
        pytest.param("N", id="no-modifier"),
        pytest.param("Ctrl+Alt", id="modifier-only"),
        pytest.param("Ctrl++N", id="malformed"),
        pytest.param("Ctrl+Ctrl+N", id="duplicate-modifier"),
        pytest.param("Ctrl+Alt+N,", id="trailing-chord"),
        pytest.param("Ctrl+Alt+N, Alt+M", id="multiple-chords"),
        pytest.param("Ctrl+Num+1", id="keypad"),
        pytest.param("Ctrl+뉴스", id="unsupported-key"),
        pytest.param("Ctrl+F12", id="reserved"),
    ),
)
def test_parse_hotkey_rejects_unsupported_sequences(shortcut: str) -> None:
    """잘못되었거나 Windows에서 지원하지 않는 조합을 거부한다."""
    with pytest.raises(ValueError):
        parseHotkey(shortcut)


def test_register_and_unregister_are_idempotent(
    hotkeyManager: HotkeyManager, user32Mock: Mock, nativeFilterSpies: tuple[Mock, Mock]
) -> None:
    """미등록 해제와 중복 호출을 허용하고 해제 후 다시 등록할 수 있다."""
    install, remove = nativeFilterSpies
    assert not hotkeyManager.isRegistered()
    hotkeyManager.unregister()
    user32Mock.UnregisterHotKey.assert_not_called()
    remove.assert_not_called()

    for count in (1, 2):
        assert hotkeyManager.register()
        assert hotkeyManager.register()
        assert hotkeyManager.isRegistered()
        assert user32Mock.RegisterHotKey.call_count == count
        assert install.call_count == count
        hwnd, hotkeyId, modifiers, virtualKey = user32Mock.RegisterHotKey.call_args.args
        assert hwnd is None
        assert modifiers == MOD_NOREPEAT | 0x0003
        assert virtualKey == 0x4E

        hotkeyManager.unregister()
        hotkeyManager.unregister()
        assert not hotkeyManager.isRegistered()
        assert user32Mock.UnregisterHotKey.call_count == count
        assert user32Mock.UnregisterHotKey.call_args.args == (None, hotkeyId)
        assert remove.call_count == count
        assert remove.call_args == install.call_args


def test_native_filter_install_failure_does_not_claim_a_shortcut(
    hotkeyManager: HotkeyManager,
    user32Mock: Mock,
    nativeFilterSpies: tuple[Mock, Mock],
) -> None:
    """Qt가 필터를 설치할 수 없으면 운영체제 단축키를 점유하지 않는다."""
    install, _ = nativeFilterSpies
    install.side_effect = RuntimeError("테스트 필터 설치 실패")

    assert not hotkeyManager.register()
    assert not hotkeyManager.isRegistered()
    install.assert_called_once_with(hotkeyManager)
    user32Mock.RegisterHotKey.assert_not_called()
    hotkeyManager.unregister()
    user32Mock.UnregisterHotKey.assert_not_called()


def test_native_registration_exception_removes_the_installed_filter(
    hotkeyManager: HotkeyManager,
    user32Mock: Mock,
    nativeFilterSpies: tuple[Mock, Mock],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Windows 호출 예외에도 앱을 계속 실행하고 등록 상태와 필터를 정리한다."""
    install, remove = nativeFilterSpies
    user32Mock.RegisterHotKey.side_effect = OSError("테스트 Windows 호출 실패")

    assert not hotkeyManager.register()
    assert not hotkeyManager.isRegistered()
    assert "테스트 Windows 호출 실패" in caplog.text
    install.assert_called_once_with(hotkeyManager)
    remove.assert_called_once_with(hotkeyManager)
    user32Mock.UnregisterHotKey.assert_not_called()


@pytest.mark.parametrize("eventType", (b"windows_dispatcher_MSG", b"windows_generic_MSG"))
def test_native_hotkey_toggles_existing_overlay_without_activating_windows(
    qtApp: QApplication,
    mainWindow: MainWindow,
    user32Mock: Mock,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    eventType: bytes,
) -> None:
    """메인 창 숨김과 뉴스 정지 중에도 이미지와 포커스 속성을 유지하며 전환한다."""
    mainWindow.setCloseToTray(True)
    mainWindow.show()
    mainWindow.close()
    overlay = mainWindow.overlayWindow
    image = QImage(9, 6, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    image.setPixelColor(2, 2, Qt.GlobalColor.red)
    imagePath = tmp_path / "overlay.png"
    assert image.save(str(imagePath), "PNG")
    assert mainWindow.updateNewsImage(imagePath)
    mainWindow.pauseNewsDisplay()
    activationSpies = [Mock() for _ in range(4)]
    monkeypatch.setattr(mainWindow, "activateWindow", activationSpies[0])
    monkeypatch.setattr(mainWindow, "raise_", activationSpies[1])
    monkeypatch.setattr(overlay, "activateWindow", activationSpies[2])
    monkeypatch.setattr(overlay, "raise_", activationSpies[3])
    callbacks: list[QThread] = []

    def toggle() -> None:
        """실행 스레드를 기록하고 기존 오버레이를 전환한다."""
        callbacks.append(QThread.currentThread())
        mainWindow.toggleOverlay()

    manager = HotkeyManager(qtApp, DEFAULT_SETTINGS.toggle_hotkey, toggle)
    try:
        assert manager.register()
        hotkeyId = user32Mock.RegisterHotKey.call_args.args[1]
        assert overlay.isHidden()
        for visible in (True, False, True, False):
            assert _dispatchNativeMessage(manager, eventType, hotkeyId) == (True, 0)
            assert overlay.isVisible() == visible
            assert mainWindow.isHidden()
            assert mainWindow.overlayWindow is overlay
            assert mainWindow.isNewsDisplayPaused()
            if visible:
                rendered = QImage(overlay.size(), QImage.Format.Format_ARGB32)
                rendered.fill(Qt.GlobalColor.transparent)
                overlay.render(rendered)
                assert rendered == image
        assert callbacks == [qtApp.thread()] * 4
        assert overlay.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
        assert overlay.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus
        assert overlay.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        assert overlay.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        assert overlay.focusPolicy() == Qt.FocusPolicy.NoFocus
        for spy in activationSpies:
            spy.assert_not_called()
    finally:
        manager.unregister()
        mainWindow.setCloseToTray(False)


def test_native_filter_ignores_unrelated_and_unregistered_messages(
    hotkeyManager: HotkeyManager, user32Mock: Mock, mainWindow: MainWindow
) -> None:
    """다른 플랫폼 태그, 메시지, ID, 대상 창 또는 해제 후 이벤트를 무시한다."""
    assert hotkeyManager.register()
    registeredId = user32Mock.RegisterHotKey.call_args.args[1]
    dispatcher = b"windows_dispatcher_MSG"
    assert _dispatchNativeMessage(hotkeyManager, b"xcb_generic_event_t", registeredId) == (False, 0)
    assert _dispatchNativeMessage(hotkeyManager, dispatcher, registeredId, 0) == (False, 0)
    assert _dispatchNativeMessage(hotkeyManager, dispatcher, registeredId + 1) == (False, 0)
    assert _dispatchNativeMessage(hotkeyManager, dispatcher, registeredId, hwnd=1) == (False, 0)
    assert mainWindow.overlayWindow.isHidden()

    hotkeyManager.unregister()
    assert _dispatchNativeMessage(hotkeyManager, dispatcher, registeredId) == (False, 0)
    assert mainWindow.overlayWindow.isHidden()


def test_hotkey_collision_warns_and_keeps_the_existing_tray_actions_available(
    qtApp: QApplication,
    mainWindow: MainWindow,
    overlayImagePath: Path,
    hotkeyManager: HotkeyManager,
    user32Mock: Mock,
    nativeFilterSpies: tuple[Mock, Mock],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """충돌을 알리고 다른 키를 등록하지 않으며 기존 트레이 기능을 사용할 수 있다."""
    assert mainWindow.updateNewsImage(overlayImagePath)
    user32Mock.RegisterHotKey.return_value = False
    getLastError = Mock(return_value=1409)
    monkeypatch.setattr(ctypes, "get_last_error", getLastError, raising=False)
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", lambda: True)
    monkeypatch.setattr(QSystemTrayIcon, "show", lambda _icon: None)
    install, remove = nativeFilterSpies
    tray = SystemTray(qtApp, mainWindow)
    assert tray.start()
    try:
        with caplog.at_level(logging.WARNING, logger=hotkeys.__name__):
            assert not hotkeyManager.register()
        assert not hotkeyManager.isRegistered()
        user32Mock.RegisterHotKey.assert_called_once()
        getLastError.assert_called_once()
        assert any(
            record.name == hotkeys.__name__
            and record.levelno == logging.WARNING
            and "충돌" in record.getMessage()
            and "1409" in record.getMessage()
            for record in caplog.records
        )
        hotkeyManager.unregister()
        user32Mock.UnregisterHotKey.assert_not_called()
        install.assert_called_once_with(hotkeyManager)
        remove.assert_called_once_with(hotkeyManager)

        icon = tray.findChild(QSystemTrayIcon)
        assert icon is not None
        menu = icon.contextMenu()
        assert menu is not None
        actions = {action.text(): action for action in menu.actions()}
        assert actions["오버레이 표시"].isEnabled()
        actions["오버레이 표시"].trigger()
        assert mainWindow.overlayWindow.isVisible()
        actions["뉴스 표시 일시정지"].trigger()
        assert mainWindow.isNewsDisplayPaused()
        actions["오버레이 숨기기"].trigger()
        assert mainWindow.overlayWindow.isHidden()
        actions["뉴스 표시 재개"].trigger()
        assert not mainWindow.isNewsDisplayPaused()
    finally:
        tray.stop()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.mark.parametrize(
    ("shortcut", "expected"),
    (
        pytest.param("Alt+Shift+F6", (0x4005, 0x75), id="saved-shortcut"),
        pytest.param("Ctrl+Alt", None, id="invalid-shortcut"),
    ),
)
def test_main_reads_saved_shortcut_and_releases_registration_on_the_gui_thread(
    qtApp: QApplication,
    tmp_path: Path,
    overlayImagePath: Path,
    monkeypatch: pytest.MonkeyPatch,
    user32Mock: Mock,
    nativeFilterSpies: tuple[Mock, Mock],
    shortcut: str,
    expected: tuple[int, int] | None,
) -> None:
    """P1 설정을 읽고 앱 종료까지 GUI 스레드에서 단축키 생명주기를 관리한다."""
    configPath = tmp_path / "config.json"
    configPath.write_text(json.dumps({"toggle_hotkey": shortcut}), encoding="utf-8")
    loader = Mock(side_effect=lambda: loadSettings(configPath))
    monkeypatch.setattr(desktop_main, "loadSettings", loader)
    monkeypatch.setattr(desktop_main, "QApplication", lambda _argv: qtApp)
    monkeypatch.setattr(desktop_main.NewsScheduler, "start", lambda _scheduler: None)
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", lambda: False)
    install, remove = nativeFilterSpies
    callThreads: list[QThread] = []
    overlayStates: list[tuple[bool, bool]] = []

    def recordThread(*_args: object) -> bool:
        """Win32 호출을 대신 처리하고 현재 스레드를 기록한다."""
        callThreads.append(QThread.currentThread())
        return True

    def useShortcutAndQuit() -> None:
        """실행 진입점에서 연결한 단축키를 확인하고 Qt 종료를 요청한다."""
        try:
            if expected is None or install.call_args is None:
                return
            (window,) = (
                widget
                for widget in qtApp.topLevelWidgets()
                if isinstance(widget, MainWindow) and widget.isVisible()
            )
            overlay = window.overlayWindow
            assert window.updateNewsImage(overlayImagePath)
            wasHidden = overlay.isHidden()
            manager = install.call_args.args[0]
            hotkeyId = user32Mock.RegisterHotKey.call_args.args[1]
            _dispatchNativeMessage(manager, b"windows_generic_MSG", hotkeyId)
            overlayStates.append((wasHidden, overlay.isVisible()))
        finally:
            qtApp.quit()

    user32Mock.RegisterHotKey.side_effect = recordThread
    user32Mock.UnregisterHotKey.side_effect = recordThread
    watchdog = QTimer()
    watchdog.setSingleShot(True)
    watchdog.timeout.connect(lambda: qtApp.exit(91))
    watchdog.start(1000)
    QTimer.singleShot(0, useShortcutAndQuit)
    try:
        assert desktop_main.main() == 0
    finally:
        watchdog.stop()

    loader.assert_called_once()
    if expected is None:
        user32Mock.RegisterHotKey.assert_not_called()
        user32Mock.UnregisterHotKey.assert_not_called()
        install.assert_not_called()
        remove.assert_not_called()
        return

    user32Mock.RegisterHotKey.assert_called_once()
    hwnd, hotkeyId, modifiers, virtualKey = user32Mock.RegisterHotKey.call_args.args
    assert hwnd is None
    assert (modifiers, virtualKey) == expected
    user32Mock.UnregisterHotKey.assert_called_once_with(None, hotkeyId)
    assert callThreads == [qtApp.thread(), qtApp.thread()]
    assert overlayStates == [(True, True)]
    install.assert_called_once()
    remove.assert_called_once()
    assert install.call_args == remove.call_args
