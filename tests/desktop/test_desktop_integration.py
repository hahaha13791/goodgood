"""실제 앱 진입점에서 전체화면 감지, 트레이, 오버레이와 단축키의 연동을 확인한다."""

import ctypes
import gc
import json
import os
from collections.abc import Callable, Iterator
from contextlib import nullcontext
from ctypes.wintypes import MSG
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import Mock
from weakref import ReferenceType, ref

import pytest
from PySide6.QtCore import (
    QByteArray,
    QCoreApplication,
    QEvent,
    QObject,
    QPoint,
    Qt,
    QTimer,
    QVariantAnimation,
)
from PySide6.QtGui import QAction, QImage
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon
from shiboken6 import isValid

from desktop import main as desktop_main
from desktop.main_window import MainWindow
from desktop.overlay_window import OverlayWindow
from desktop.settings.settings_dialog import SettingsDialog
from desktop.settings.settings_store import loadSettings
from desktop.system import do_not_disturb, hotkeys
from desktop.system.do_not_disturb import FullscreenMonitor
from desktop.system.hotkeys import HotkeyManager
from desktop.widgets import tray_menu
from desktop.widgets.tray_menu import SystemTray

WM_HOTKEY = 0x0312


class OverlayCloseCounter(QObject):
    """오버레이에 전달된 Qt 닫기 이벤트를 센다."""

    count = 0

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """창 동작에 개입하지 않고 닫기 이벤트를 기록한다."""
        if event.type() == QEvent.Type.Close:
            self.count += 1
        return super().eventFilter(watched, event)


@dataclass(frozen=True)
class RunningDesktop:
    """앱 실행 중의 실제 Qt 객체에 명령을 보낸다."""

    window: MainWindow
    icon: QSystemTrayIcon
    menu: QMenu
    hotkey: HotkeyManager
    hotkeyId: int
    fullscreenMonitor: FullscreenMonitor
    fullscreenActive: Mock

    def setFullscreen(self, active: bool) -> None:
        """다음 실제 Qt 타이머 주기에 전체화면 상태가 바뀌도록 한다."""
        assert self.fullscreenMonitor.isFullscreen() != active
        spy = QSignalSpy(self.fullscreenMonitor.fullscreenChanged)
        self.fullscreenActive.return_value = active
        assert spy.wait(1500)
        assert spy.count() == 1 and spy.at(0) == [active]

    def action(self, text: str) -> QAction:
        """메뉴에서 지정한 명령을 찾는다."""
        (action,) = (action for action in self.menu.actions() if action.text() == text)
        return action

    def pressHotkey(self) -> None:
        """실제 구조의 스레드 메시지를 설치된 필터에 전달한다."""
        message = MSG()
        message.message = WM_HOTKEY
        message.wParam = self.hotkeyId
        eventType = QByteArray(b"windows_generic_MSG")
        assert self.hotkey.nativeEventFilter(eventType, ctypes.addressof(message)) == (True, 0)


type DesktopFlow = Callable[[RunningDesktop], Iterator[None]]


@pytest.fixture
def runDesktop(
    qtApp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Callable[[DesktopFlow, int], None]:
    """운영체제 호출을 모킹하고 실제 main()과 Qt 루프에서 시나리오를 실행한다."""
    configPath = tmp_path / "config.json"
    configPath.write_text(json.dumps({"toggle_hotkey": "Ctrl+Shift+F8"}), encoding="utf-8")
    appFactory = Mock(return_value=qtApp)
    monkeypatch.setattr(desktop_main, "QApplication", appFactory)
    monkeypatch.setattr(desktop_main, "loadSettings", lambda: loadSettings(configPath))
    recentNews = desktop_main.RecentNewsStore(tmp_path / "recent_news.json")
    monkeypatch.setattr(desktop_main, "RecentNewsStore", lambda: recentNews)
    monkeypatch.setattr(desktop_main.NewsScheduler, "start", lambda _scheduler: None)

    def run(flow: DesktopFlow, errorCode: int) -> None:
        """앱 시작, 시나리오와 종료를 실행하고 남은 Qt 리소스를 확인한다."""
        user32 = Mock(spec=["RegisterHotKey", "UnregisterHotKey"])
        user32.RegisterHotKey.return_value = errorCode == 0
        user32.UnregisterHotKey.return_value = True
        monkeypatch.setattr(hotkeys, "_IS_WINDOWS", True)
        monkeypatch.setattr(hotkeys, "_loadUser32", lambda: user32)
        monkeypatch.setattr(ctypes, "get_last_error", lambda: errorCode, raising=False)

        icons: list[QSystemTrayIcon] = []
        menus: list[QMenu] = []
        managerRefs: list[ReferenceType[HotkeyManager]] = []
        removedFilterIds: list[int] = []
        objectRefs: list[ReferenceType[object]] = []
        closeCounter = OverlayCloseCounter()
        monitorClass = desktop_main.FullscreenMonitor
        monitorRefs: list[ReferenceType[FullscreenMonitor]] = []
        stopChecks: list[Callable[[], None]] = []
        timerStopped: list[bool] = []
        fullscreenActive = Mock(return_value=False)
        windowsApi = Mock()
        windowsApi.getForegroundWindow.return_value = 43
        windowsApi.getExecutablePath.return_value = None
        windowsApi.getVisibleAppProcessIds.return_value = set()
        windowsApi.physicalCoordinates.side_effect = nullcontext
        bounds = do_not_disturb._Rect(-1920, 0, 0, 1080)
        workArea = do_not_disturb._Rect(-1920, 0, 0, 1040)
        windowsApi.getMonitorInfo.return_value = do_not_disturb._MonitorInfo(bounds, workArea)
        externalPid = os.getpid() + 1
        maximizedWindow = do_not_disturb._WindowInfo(
            externalPid, "Chrome_WidgetWin_1", do_not_disturb._WS_CAPTION, True, workArea, workArea
        )
        fullscreenWindow = do_not_disturb._WindowInfo(
            externalPid, "Chrome_WidgetWin_1", 0, False, bounds, bounds
        )
        windowsApi.getWindowInfo.side_effect = lambda _hwnd: (
            fullscreenWindow if fullscreenActive() else maximizedWindow
        )
        monkeypatch.setattr(do_not_disturb, "_getWindowsApi", lambda: windowsApi)

        def createMonitor(app: QApplication) -> FullscreenMonitor:
            monitor = monitorClass(app)
            monitorReference = ref(monitor)
            monitorRefs.append(monitorReference)

            def checkStopped() -> None:
                instance = monitorReference()
                timer = instance.findChild(QTimer) if instance is not None else None
                timerStopped.append(timer is not None and not timer.isActive())

            stopChecks.append(checkStopped)
            app.aboutToQuit.connect(checkStopped)
            return monitor

        monkeypatch.setattr(desktop_main, "FullscreenMonitor", createMonitor)

        class OffscreenTrayIcon(QSystemTrayIcon):
            """운영체제 트레이의 표시만 대체하고 Qt 메뉴를 유지한다."""

            visible = False

            @staticmethod
            def isSystemTrayAvailable() -> bool:
                """오프스크린에서 트레이를 사용할 수 있다고 보고한다."""
                return True

            def show(self) -> None:
                """트레이의 표시 요청을 기록한다."""
                icons.append(self)
                self.visible = True

            def hide(self) -> None:
                """트레이의 숨김 요청을 기록한다."""
                self.visible = False

            def isVisible(self) -> bool:
                """운영체제의 트레이 표시 상태를 대신 제공한다."""
                return self.visible

        monkeypatch.setattr(tray_menu, "QSystemTrayIcon", OffscreenTrayIcon)
        install = qtApp.installNativeEventFilter
        remove = qtApp.removeNativeEventFilter

        def installFilter(manager: HotkeyManager) -> None:
            """이벤트 필터를 보관하지 않고 실제 Qt에 설치한다."""
            managerRefs.append(ref(manager))
            install(manager)

        def removeFilter(manager: HotkeyManager) -> None:
            """설치한 필터가 Qt에서 제거되는지 기록한다."""
            removedFilterIds.append(id(manager))
            remove(manager)

        monkeypatch.setattr(qtApp, "installNativeEventFilter", installFilter)
        monkeypatch.setattr(qtApp, "removeNativeEventFilter", removeFilter)
        previousQuitMode = qtApp.quitOnLastWindowClosed()
        existingWindows = set(qtApp.topLevelWidgets())
        completed = False
        failure: BaseException | None = None
        managerId = 0

        def newWindows() -> set[MainWindow | OverlayWindow]:
            """이번 실행에서 생성한 메인 창과 오버레이만 찾는다."""
            return {
                widget
                for widget in qtApp.topLevelWidgets()
                if isinstance(widget, (MainWindow, OverlayWindow)) and widget not in existingWindows
            }

        def exercise() -> Iterator[None]:
            """부팅 시 연결을 확인하고 메뉴의 정상 종료 경로를 실행한다."""
            nonlocal completed, managerId
            assert QApplication.instance() is qtApp
            (window,) = (widget for widget in newWindows() if isinstance(widget, MainWindow))
            overlay = window.overlayWindow
            assert newWindows() == {window, overlay}
            assert window.isVisible() and overlay.isHidden()
            assert not window.isNewsDisplayPaused()
            assert not qtApp.quitOnLastWindowClosed()

            (icon,) = icons
            tray = icon.parent()
            assert isinstance(tray, SystemTray)
            assert icon.isVisible()
            menu = icon.contextMenu()
            assert isinstance(menu, QMenu)
            menus.append(menu)
            (managerRef,) = managerRefs
            manager = managerRef()
            assert isinstance(manager, HotkeyManager)
            managerId = id(manager)
            assert manager.isRegistered() == (errorCode == 0)
            hotkeyId = user32.RegisterHotKey.call_args.args[1]
            user32.RegisterHotKey.assert_called_once_with(None, hotkeyId, 0x4006, 0x77)
            objectRefs.extend(ref(obj) for obj in (window, overlay, tray, manager, icon, menu))
            overlay.installEventFilter(closeCounter)

            (monitorReference,) = monitorRefs
            monitor = monitorReference()
            assert monitor is not None
            timer = monitor.findChild(QTimer)
            assert timer is not None and timer.isActive()
            objectRefs.extend((ref(monitor), ref(timer)))

            desktop = RunningDesktop(
                window, icon, menu, manager, hotkeyId, monitor, fullscreenActive
            )
            yield from flow(desktop)
            assert newWindows() == {window, overlay}
            assert window.overlayWindow is overlay
            desktop.action("앱 종료").trigger()
            completed = True

        steps = exercise()
        stepTimer = QTimer()
        stepTimer.setSingleShot(True)
        watchdog = QTimer()
        watchdog.setSingleShot(True)

        def advance() -> None:
            """각 단계 사이에 이벤트 루프가 계속 실행되는지 확인한다."""
            nonlocal failure
            try:
                next(steps)
            except StopIteration:
                return
            except BaseException as error:
                failure = error
                qtApp.exit(1)
            else:
                stepTimer.start(0)

        stepTimer.timeout.connect(advance)
        watchdog.timeout.connect(lambda: qtApp.exit(91))
        stepTimer.start(0)
        watchdog.start(5000)
        try:
            exitCode = desktop_main.main()
            if failure is not None:
                raise failure
            assert exitCode == 0
            assert completed
            appFactory.assert_called_once()
            assert qtApp.quitOnLastWindowClosed() == previousQuitMode
            assert closeCounter.count == 1
            assert removedFilterIds == [managerId]
            assert timerStopped == [True]
            if errorCode:
                user32.UnregisterHotKey.assert_not_called()
            else:
                hotkeyId = user32.RegisterHotKey.call_args.args[1]
                user32.UnregisterHotKey.assert_called_once_with(None, hotkeyId)

            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            assert not icons[0].isVisible()
            assert not isValid(icons[0])
            assert not isValid(menus[0])
            icons.clear()
            menus.clear()
            gc.collect()
            assert not newWindows()
            assert all(reference() is None for reference in objectRefs)
        finally:
            stepTimer.stop()
            watchdog.stop()
            steps.close()
            for check in stopChecks:
                qtApp.aboutToQuit.disconnect(check)
            for window in newWindows():
                if isinstance(window, MainWindow):
                    window.setCloseToTray(False)
                    window.close()
                else:
                    window.closeIfNeeded()
            qtApp.setQuitOnLastWindowClosed(previousQuitMode)
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    return run


def _writeFrame(path: Path, color: Qt.GlobalColor) -> QImage:
    """비교에 사용할 투명 PNG를 임시 경로에 저장한다."""
    image = QImage(9, 7, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    image.setPixelColor(2, 3, color)
    assert image.save(str(path), "PNG")
    return image


def _assertFrame(overlay: OverlayWindow, image: QImage) -> None:
    """현재 표시 중인 오버레이의 픽셀을 원본과 비교한다."""
    assert overlay.isVisible()
    rendered = QImage(overlay.size(), QImage.Format.Format_ARGB32)
    rendered.fill(Qt.GlobalColor.transparent)
    overlay.render(rendered)
    assert rendered == image


def test_desktop_reopens_and_shares_overlay_between_tray_and_hotkey(
    runDesktop: Callable[[DesktopFlow, int], None], tmp_path: Path
) -> None:
    """실행 중인 앱에서 두 제어 경로와 열린 메뉴를 함께 검증한다."""
    path = tmp_path / "image.png"
    image = _writeFrame(path, Qt.GlobalColor.red)

    def flow(desktop: RunningDesktop) -> Iterator[None]:
        """메인 창을 숨겨도 다음 Qt 이벤트에서 같은 창을 열 수 있다."""
        window = desktop.window
        overlay = window.overlayWindow
        for _ in range(2):
            assert window.close()
            yield
            assert window.isHidden() and desktop.icon.isVisible()
            desktop.action("메인 창 열기").trigger()
            assert window.isVisible() and window.overlayWindow is overlay
        assert window.close()
        assert window.updateNewsImage(path)

        show = desktop.action("오버레이 표시")
        hide = desktop.action("오버레이 숨기기")
        show.trigger()
        _assertFrame(overlay, image)
        desktop.menu.popup(QPoint(10, 10))
        assert desktop.menu.isVisible() and hide.isEnabled() and not show.isEnabled()
        desktop.pressHotkey()
        assert overlay.isHidden() and desktop.menu.isVisible()
        assert show.isEnabled() and not hide.isEnabled()
        desktop.menu.hide()

        desktop.pressHotkey()
        _assertFrame(overlay, image)
        desktop.menu.popup(QPoint(10, 10))
        assert hide.isEnabled() and not show.isEnabled()
        desktop.menu.hide()
        hide.trigger()
        assert overlay.isHidden() and window.isHidden()
        desktop.action("메인 창 열기").trigger()
        show.trigger()
        _assertFrame(overlay, image)

    runDesktop(flow, 0)


def test_desktop_pauses_updates_and_keeps_overlay_controls_available(
    runDesktop: Callable[[DesktopFlow, int], None], tmp_path: Path
) -> None:
    """일시정지와 두 오버레이 제어 경로, 이미지 갱신 및 종료를 연결한다."""
    firstPath = tmp_path / "first.png"
    blockedPath = tmp_path / "blocked.png"
    nextPath = tmp_path / "next.png"
    firstImage = _writeFrame(firstPath, Qt.GlobalColor.red)
    _writeFrame(blockedPath, Qt.GlobalColor.green)
    nextImage = _writeFrame(nextPath, Qt.GlobalColor.blue)

    def flow(desktop: RunningDesktop) -> Iterator[None]:
        """뉴스 갱신을 막는 동안에도 같은 오버레이를 전환한다."""
        window = desktop.window
        overlay = window.overlayWindow
        assert window.updateNewsImage(firstPath)
        assert window.close()
        yield
        desktop.action("오버레이 표시").trigger()
        desktop.action("뉴스 표시 일시정지").trigger()
        assert window.isNewsDisplayPaused()
        assert not window.updateNewsImage(blockedPath)
        _assertFrame(overlay, firstImage)

        desktop.pressHotkey()
        assert overlay.isHidden() and window.isNewsDisplayPaused()
        desktop.action("오버레이 표시").trigger()
        _assertFrame(overlay, firstImage)
        desktop.action("뉴스 표시 재개").trigger()
        assert not window.isNewsDisplayPaused()
        _assertFrame(overlay, firstImage)
        assert window.updateNewsImage(nextPath)
        _assertFrame(overlay, nextImage)

        desktop.action("뉴스 표시 일시정지").trigger()
        desktop.action("오버레이 숨기기").trigger()
        assert window.isNewsDisplayPaused() and window.isHidden() and overlay.isHidden()

    runDesktop(flow, 0)


def test_empty_overlay_stays_hidden_on_startup_and_after_news_expires(
    runDesktop: Callable[[DesktopFlow, int], None], overlayImagePath: Path
) -> None:
    """기사 전후의 빈 오버레이는 단축키와 열린 트레이 메뉴에서도 표시되지 않는다."""
    article = desktop_main._loadMockArticle(overlayImagePath.parent.name)

    def flow(desktop: RunningDesktop) -> Iterator[None]:
        window = desktop.window
        overlay = window.overlayWindow
        show = desktop.action("오버레이 표시")
        hide = desktop.action("오버레이 숨기기")
        assert overlay.isHidden() and not show.isEnabled() and not hide.isEnabled()
        assert window.canRequestNews()
        desktop.pressHotkey()
        assert overlay.isHidden()
        window.setFullscreen(True)
        window.showInitialOverlay()
        assert not window.canHideOverlay()
        window.setFullscreen(False)
        yield

        ended = QSignalSpy(window.newsDisplayEnded)
        visibility = QSignalSpy(overlay.visibilityChanged)
        assert window.showNewsArticle(overlayImagePath.parent, article)
        assert overlay.isVisible() and hide.isEnabled()
        desktop.menu.popup(QPoint(10, 10))
        assert desktop.menu.isVisible()
        timeline = window.findChild(QVariantAnimation)
        assert timeline is not None
        timeline.setCurrentTime(timeline.duration())

        assert ended.count() == 1 and ended.at(0) == [article, True]
        assert overlay.isHidden() and not window.canShowOverlay()
        assert desktop.menu.isVisible() and not show.isEnabled() and not hide.isEnabled()
        show.trigger()
        desktop.pressHotkey()
        assert visibility.count() == 2
        assert overlay.isHidden()

        assert window.updateNewsImage(overlayImagePath) and show.isEnabled()
        desktop.menu.hide()
        show.trigger()
        assert overlay.isVisible()

    runDesktop(flow, 0)


@pytest.mark.parametrize(
    "errorCode", (pytest.param(1409, id="collision"), pytest.param(5, id="registration-failure"))
)
def test_desktop_keeps_tray_controls_and_cleans_up_after_hotkey_registration_failure(
    runDesktop: Callable[[DesktopFlow, int], None],
    errorCode: int,
    caplog: pytest.LogCaptureFixture,
    overlayImagePath: Path,
) -> None:
    """시작 중 단축키 등록이 실패해도 트레이로 제어하고 종료할 수 있다."""

    def flow(desktop: RunningDesktop) -> Iterator[None]:
        """등록 실패 후에도 백그라운드 복원과 오버레이 제어를 확인한다."""
        window = desktop.window
        assert window.close()
        yield
        assert window.isHidden() and desktop.icon.isVisible()
        desktop.action("메인 창 열기").trigger()
        assert window.isVisible()
        assert window.updateNewsImage(overlayImagePath)
        desktop.action("오버레이 표시").trigger()
        assert window.overlayWindow.isVisible()
        desktop.action("뉴스 표시 일시정지").trigger()
        desktop.action("뉴스 표시 재개").trigger()
        assert not window.isNewsDisplayPaused()
        desktop.action("오버레이 숨기기").trigger()
        assert window.overlayWindow.isHidden()

    runDesktop(flow, errorCode)
    assert f"Windows 오류 {errorCode}" in caplog.text


def test_fullscreen_hides_and_restores_existing_overlay(
    runDesktop: Callable[[DesktopFlow, int], None], tmp_path: Path
) -> None:
    """전체화면 중 표시 요청을 막고 동일한 이미지가 있는 창을 한 번만 복구한다."""
    imagePath = tmp_path / "fullscreen-frame.png"
    frame = _writeFrame(imagePath, Qt.GlobalColor.red)

    def flow(desktop: RunningDesktop) -> Iterator[None]:
        window = desktop.window
        overlay = window.overlayWindow
        assert window.updateNewsImage(imagePath)
        assert not desktop.fullscreenMonitor.isFullscreen()
        desktop.action("오버레이 표시").trigger()
        _assertFrame(overlay, frame)
        assert overlay.isVisible()
        changes = QSignalSpy(overlay.visibilityChanged)
        yield

        desktop.setFullscreen(True)
        assert not overlay.isVisible() and changes.count() == 1
        assert not desktop.action("오버레이 표시").isEnabled()
        desktop.action("오버레이 표시").trigger()
        window.showOverlay()
        assert not overlay.isVisible()
        assert desktop.action("오버레이 숨기기").isEnabled()

        timer = desktop.fullscreenMonitor.findChild(QTimer)
        assert timer is not None
        checksBefore = desktop.fullscreenActive.call_count
        QTest.qWait(timer.interval() * 2)
        assert desktop.fullscreenActive.call_count > checksBefore
        assert changes.count() == 1
        yield

        desktop.setFullscreen(False)
        assert overlay.isVisible() and changes.count() == 2
        assert window.overlayWindow is overlay
        _assertFrame(overlay, frame)
        assert overlay.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)

        desktop.setFullscreen(True)
        desktop.setFullscreen(False)
        assert overlay.isVisible() and changes.count() == 4
        assert window.overlayWindow is overlay
        _assertFrame(overlay, frame)

    runDesktop(flow, 0)


@pytest.mark.parametrize(
    "hideReason", ("before-entry", "tray-during-fullscreen", "hotkey-during-fullscreen")
)
def test_fullscreen_exit_respects_overlay_intent(
    runDesktop: Callable[[DesktopFlow, int], None], hideReason: str, overlayImagePath: Path
) -> None:
    """직접 숨긴 오버레이는 전체화면이 끝나도 숨겨 둔다."""

    def flow(desktop: RunningDesktop) -> Iterator[None]:
        window = desktop.window
        overlay = window.overlayWindow
        assert window.updateNewsImage(overlayImagePath)
        desktop.action("오버레이 표시").trigger()
        assert overlay.isVisible()
        if hideReason == "before-entry":
            desktop.action("오버레이 숨기기").trigger()
            assert not overlay.isVisible()

        desktop.setFullscreen(True)
        assert not overlay.isVisible()
        assert not desktop.action("오버레이 표시").isEnabled()
        hideAction = desktop.action("오버레이 숨기기")
        if hideReason == "tray-during-fullscreen":
            assert hideAction.isEnabled()
            hideAction.trigger()
            assert not hideAction.isEnabled()
        elif hideReason == "hotkey-during-fullscreen":
            assert hideAction.isEnabled()
            desktop.pressHotkey()
            assert not hideAction.isEnabled()
            desktop.pressHotkey()
            assert not overlay.isVisible()
        else:
            desktop.pressHotkey()
            assert not overlay.isVisible()
        yield

        desktop.setFullscreen(False)
        assert not overlay.isVisible()
        assert desktop.action("오버레이 표시").isEnabled()
        desktop.pressHotkey()
        assert overlay.isVisible()

    runDesktop(flow, 0)


def test_fullscreen_exit_restores_the_existing_image_while_news_is_paused(
    runDesktop: Callable[[DesktopFlow, int], None], tmp_path: Path
) -> None:
    """뉴스 갱신만 멈춘 상태로 같은 오버레이와 이미지를 자동 복구한다."""
    imagePath = tmp_path / "paused-frame.png"
    nextPath = tmp_path / "next-frame.png"
    frame = _writeFrame(imagePath, Qt.GlobalColor.red)
    _writeFrame(nextPath, Qt.GlobalColor.blue)

    def flow(desktop: RunningDesktop) -> Iterator[None]:
        window = desktop.window
        overlay = window.overlayWindow
        assert window.updateNewsImage(imagePath)
        desktop.action("오버레이 표시").trigger()
        desktop.action("뉴스 표시 일시정지").trigger()
        assert overlay.isVisible() and window.isNewsDisplayPaused()
        _assertFrame(overlay, frame)

        desktop.setFullscreen(True)
        assert not overlay.isVisible()
        assert not window.updateNewsImage(nextPath)
        yield

        desktop.setFullscreen(False)
        assert overlay.isVisible() and window.overlayWindow is overlay
        assert window.isNewsDisplayPaused()
        assert not window.updateNewsImage(nextPath)
        _assertFrame(overlay, frame)

    runDesktop(flow, 0)


def test_quit_while_fullscreen_cleans_up_the_hidden_overlay(
    runDesktop: Callable[[DesktopFlow, int], None], overlayImagePath: Path
) -> None:
    """자동으로 숨긴 상태에서도 앱을 종료할 수 있고 타이머와 창이 정리된다."""

    def flow(desktop: RunningDesktop) -> Iterator[None]:
        assert desktop.window.updateNewsImage(overlayImagePath)
        desktop.action("오버레이 표시").trigger()
        assert desktop.window.overlayWindow.isVisible()
        desktop.setFullscreen(True)
        assert not desktop.window.overlayWindow.isVisible()
        assert desktop.fullscreenMonitor.isFullscreen()
        yield

    runDesktop(flow, 0)


def test_tray_reopens_settings_and_closes_it_on_exit(
    runDesktop: Callable[[DesktopFlow, int], None],
) -> None:
    """실제 진입점에서 최소화·숨김 상태의 팝업 열기, 재사용과 종료를 검증한다."""
    dialogRefs: list[ReferenceType[SettingsDialog]] = []

    def activeSettings() -> SettingsDialog:
        (dialog,) = (
            widget
            for widget in QApplication.topLevelWidgets()
            if isinstance(widget, SettingsDialog) and widget.isVisible()
        )
        return dialog

    def flow(desktop: RunningDesktop) -> Iterator[None]:
        window = desktop.window
        window.showMinimized()
        yield
        action = desktop.action("설정")
        action.trigger()
        firstDialog = activeSettings()
        assert window.isMinimized()
        action.trigger()
        assert activeSettings() is firstDialog
        firstDialog.reject()
        window.close()
        yield

        action.trigger()
        nextDialog = activeSettings()
        assert nextDialog is not firstDialog and window.isHidden()
        dialogRefs.append(ref(nextDialog))
        yield

    runDesktop(flow, 0)
    assert len(dialogRefs) == 1 and dialogRefs[0]() is None
