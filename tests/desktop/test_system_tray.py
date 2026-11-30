"""오프스크린 Qt에서 시스템 트레이와 앱 생명주기를 검증한다."""

import logging
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Never

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt, QTimer
from PySide6.QtGui import QIcon, QImage, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon
from shiboken6 import isValid

from desktop.main_window import MainWindow
from desktop.overlay_window import OverlayWindow
from desktop.widgets import tray_menu
from desktop.widgets.tray_menu import SystemTray


class CloseEventCounter(QObject):
    """위젯에 전달된 Qt 닫기 이벤트를 센다."""

    def __init__(self, overlay: OverlayWindow) -> None:
        """대상 오버레이의 이벤트를 관찰한다."""
        super().__init__(overlay)
        self.count = 0
        overlay.installEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """오버레이의 닫기 이벤트만 기록하고 모든 이벤트를 전달한다."""
        if event.type() == QEvent.Type.Close:
            self.count += 1
        return super().eventFilter(watched, event)


@pytest.fixture
def trayIcons(monkeypatch: pytest.MonkeyPatch) -> list[QSystemTrayIcon]:
    """Qt 메뉴와 시그널을 유지하면서 네이티브 트레이 표시만 대체한다."""
    icons: list[QSystemTrayIcon] = []

    class OffscreenTrayIcon(QSystemTrayIcon):
        """운영체제 트레이 없이도 표시 상태를 관찰할 수 있는 아이콘."""

        def __init__(self, parent: QObject | None = None) -> None:
            """아이콘 생성을 기록한다."""
            super().__init__(parent)
            self._visible = False
            icons.append(self)

        @staticmethod
        def isSystemTrayAvailable() -> bool:
            """테스트에서 트레이를 사용할 수 있다고 보고한다."""
            return True

        def show(self) -> None:
            """아이콘의 표시 상태를 설정한다."""
            self._visible = True

        def hide(self) -> None:
            """아이콘의 표시 상태를 해제한다."""
            self._visible = False

        def isVisible(self) -> bool:
            """아이콘의 현재 표시 상태를 반환한다."""
            return self._visible

    monkeypatch.setattr(tray_menu, "QSystemTrayIcon", OffscreenTrayIcon)
    return icons


@pytest.fixture
def systemTray(
    qtApp: QApplication, mainWindow: MainWindow, trayIcons: list[QSystemTrayIcon]
) -> Iterator[SystemTray]:
    """테스트용 트레이를 제공하고 종료 뒤 Qt 리소스를 정리한다."""
    previousQuitMode = qtApp.quitOnLastWindowClosed()
    tray = SystemTray(qtApp, mainWindow)
    try:
        yield tray
    finally:
        tray.stop()
        qtApp.setQuitOnLastWindowClosed(previousQuitMode)
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _runUntilQuit(qtApp: QApplication, trigger: Callable[[], object]) -> int:
    """이벤트 루프에서 종료 동작을 실행하고 무한 대기를 방지한다."""
    watchdog = QTimer()
    watchdog.setSingleShot(True)
    watchdog.timeout.connect(lambda: qtApp.exit(91))
    watchdog.start(1000)
    QTimer.singleShot(0, trigger)
    try:
        return qtApp.exec()
    finally:
        watchdog.stop()


def test_start_creates_visible_tray_icon_with_context_menu(
    systemTray: SystemTray, trayIcons: list[QSystemTrayIcon], mainWindow: MainWindow
) -> None:
    """트레이에 표시된 앱 아이콘과 우클릭 메뉴 구성을 확인한다."""
    assert systemTray.start()

    (icon,) = trayIcons
    assert isinstance(icon, QSystemTrayIcon)
    assert icon.isVisible()
    assert not icon.icon().isNull()
    assert icon.toolTip() == mainWindow.windowTitle()
    menu = icon.contextMenu()
    assert isinstance(menu, QMenu)
    assert [action.text() for action in menu.actions()] == ["메인 창 열기", "앱 종료"]
    assert all(action.isEnabled() for action in menu.actions())


@pytest.mark.parametrize("useWindowIcon", (True, False), ids=("window", "application"))
def test_start_reuses_existing_app_icon(
    qtApp: QApplication,
    systemTray: SystemTray,
    trayIcons: list[QSystemTrayIcon],
    mainWindow: MainWindow,
    useWindowIcon: bool,
) -> None:
    """메인 창이나 애플리케이션에 설정된 아이콘을 트레이에서도 사용한다."""
    pixmap = QPixmap(16, 16)
    pixmap.fill(Qt.GlobalColor.red)
    appIcon = QIcon(pixmap)
    iconOwner = mainWindow if useWindowIcon else qtApp
    previousIcon = iconOwner.windowIcon()
    iconOwner.setWindowIcon(appIcon)
    try:
        assert systemTray.start()
        assert trayIcons[0].icon().cacheKey() == appIcon.cacheKey()
    finally:
        iconOwner.setWindowIcon(previousIcon)


def test_open_action_restores_the_existing_main_window(
    systemTray: SystemTray, trayIcons: list[QSystemTrayIcon], mainWindow: MainWindow
) -> None:
    """열기 메뉴가 기존 메인 창과 오버레이 인스턴스를 재사용하는지 확인한다."""
    assert systemTray.start()
    mainWindow.show()
    overlay = mainWindow.overlayWindow
    mainWindow.close()
    assert mainWindow.isHidden()

    menu = trayIcons[0].contextMenu()
    assert menu is not None
    menu.actions()[0].trigger()

    assert mainWindow.isVisible()
    assert mainWindow.overlayWindow is overlay


def test_double_click_opens_hidden_or_minimized_main_window(
    systemTray: SystemTray, trayIcons: list[QSystemTrayIcon], mainWindow: MainWindow
) -> None:
    """한 번 클릭한 경우는 유지하고 더블클릭 시 숨김과 최소화를 복원한다."""
    assert systemTray.start()
    icon = trayIcons[0]
    icon.activated.emit(QSystemTrayIcon.ActivationReason.Trigger)
    assert mainWindow.isHidden()

    icon.activated.emit(QSystemTrayIcon.ActivationReason.DoubleClick)
    assert mainWindow.isVisible()

    mainWindow.showMinimized()
    assert mainWindow.isMinimized()
    icon.activated.emit(QSystemTrayIcon.ActivationReason.DoubleClick)
    assert mainWindow.isVisible()
    assert not mainWindow.isMinimized()


def test_closing_main_window_preserves_background_loop_and_overlay_image(
    qtApp: QApplication,
    systemTray: SystemTray,
    trayIcons: list[QSystemTrayIcon],
    mainWindow: MainWindow,
    tmp_path: Path,
) -> None:
    """메인 창 닫기 후에도 이벤트 루프, 트레이와 오버레이 이미지가 유지된다."""
    imagePath = tmp_path / "overlay.png"
    image = QImage(11, 7, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    image.setPixelColor(2, 3, Qt.GlobalColor.red)
    assert image.save(str(imagePath), "PNG")

    assert systemTray.start()
    assert not qtApp.quitOnLastWindowClosed()
    mainWindow.show()
    overlay = mainWindow.overlayWindow
    overlay.setImage(imagePath)
    mainWindow.showOverlay()
    states: list[tuple[bool, bool, bool, QImage]] = []

    def captureState() -> None:
        """메인 창을 닫은 다음 이벤트 처리 시점에 화면 상태를 기록한다."""
        rendered = QImage(overlay.size(), QImage.Format.Format_ARGB32)
        rendered.fill(Qt.GlobalColor.transparent)
        overlay.render(rendered)
        states.append(
            (mainWindow.isHidden(), trayIcons[0].isVisible(), overlay.isVisible(), rendered)
        )
        qtApp.exit(0)

    def closeMainWindow() -> None:
        """메인 창을 닫고 다음 이벤트 처리 시점까지 대기한다."""
        mainWindow.close()
        QTimer.singleShot(0, captureState)

    assert _runUntilQuit(qtApp, closeMainWindow) == 0
    assert states == [(True, True, True, image)]
    assert overlay.isHidden()
    assert not trayIcons[0].isVisible()


@pytest.mark.parametrize(
    ("mainWindowVisible", "overlayVisible"),
    (
        pytest.param(True, True, id="main-open-overlay-shown"),
        pytest.param(False, True, id="main-hidden-overlay-shown"),
        pytest.param(False, False, id="main-hidden-overlay-hidden"),
    ),
)
def test_quit_action_exits_and_cleans_up_tray_and_overlay(
    qtApp: QApplication,
    systemTray: SystemTray,
    trayIcons: list[QSystemTrayIcon],
    mainWindow: MainWindow,
    mainWindowVisible: bool,
    overlayVisible: bool,
) -> None:
    """종료 메뉴가 앱을 종료하고 오버레이와 트레이 리소스를 한 번 정리한다."""
    assert systemTray.start()
    if mainWindowVisible:
        mainWindow.show()
    mainWindow.showOverlay()
    overlay = mainWindow.overlayWindow
    if not overlayVisible:
        mainWindow.hideOverlay()
    assert overlay.isVisible() == overlayVisible
    closeEvents = CloseEventCounter(overlay)
    icon = trayIcons[0]
    menu = icon.contextMenu()
    assert menu is not None

    assert _runUntilQuit(qtApp, menu.actions()[1].trigger) == 0

    assert overlay.isHidden()
    assert closeEvents.count == 1
    assert not icon.isVisible()
    assert qtApp.quitOnLastWindowClosed()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not isValid(icon)
    assert not isValid(menu)


def test_unsupported_system_tray_keeps_normal_close_and_overlay_cleanup(
    qtApp: QApplication,
    systemTray: SystemTray,
    trayIcons: list[QSystemTrayIcon],
    mainWindow: MainWindow,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """트레이가 없으면 경고를 남기고 메인 창을 닫을 때 앱을 종료한다."""
    monkeypatch.setattr(tray_menu.QSystemTrayIcon, "isSystemTrayAvailable", lambda: False)
    with caplog.at_level(logging.WARNING, logger=tray_menu.__name__):
        assert not systemTray.start()

    assert (tray_menu.__name__, logging.WARNING) in {
        (record.name, record.levelno) for record in caplog.records
    }
    assert not trayIcons
    assert qtApp.quitOnLastWindowClosed()
    mainWindow.show()
    mainWindow.showOverlay()
    closeEvents = CloseEventCounter(mainWindow.overlayWindow)

    assert _runUntilQuit(qtApp, mainWindow.close) == 0
    assert mainWindow.isHidden()
    assert mainWindow.overlayWindow.isHidden()
    assert closeEvents.count == 1


def test_failed_tray_start_cleans_up_partial_resources_and_keeps_normal_close(
    qtApp: QApplication,
    systemTray: SystemTray,
    trayIcons: list[QSystemTrayIcon],
    mainWindow: MainWindow,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """표시 도중 실패하면 생성된 아이콘과 메뉴를 정리하고 일반 종료를 유지한다."""
    showIcon = tray_menu.QSystemTrayIcon.show
    createdMenus: list[QMenu] = []

    def failShow(icon: QSystemTrayIcon) -> Never:
        """아이콘을 표시한 직후 초기화 오류를 재현한다."""
        showIcon(icon)
        menu = icon.contextMenu()
        assert menu is not None
        createdMenus.append(menu)
        raise RuntimeError("트레이 표시 오류")

    monkeypatch.setattr(tray_menu.QSystemTrayIcon, "show", failShow)
    with caplog.at_level(logging.WARNING, logger=tray_menu.__name__):
        assert not systemTray.start()

    (icon,) = trayIcons
    (menu,) = createdMenus
    assert (tray_menu.__name__, logging.WARNING) in {
        (record.name, record.levelno) for record in caplog.records
    }
    assert not icon.isVisible()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not isValid(icon)
    assert not isValid(menu)
    assert qtApp.quitOnLastWindowClosed()
    mainWindow.show()
    mainWindow.showOverlay()

    assert _runUntilQuit(qtApp, mainWindow.close) == 0
    assert mainWindow.overlayWindow.isHidden()


def test_repeated_start_and_stop_do_not_duplicate_tray_resources(
    qtApp: QApplication, systemTray: SystemTray, trayIcons: list[QSystemTrayIcon]
) -> None:
    """시작과 정리를 반복해도 한 번에 아이콘과 메뉴를 하나씩 유지한다."""
    for instanceCount in (1, 2):
        assert systemTray.start()
        assert systemTray.start()
        assert len(trayIcons) == instanceCount
        icon = trayIcons[-1]
        menu = icon.contextMenu()
        assert menu is not None

        systemTray.stop()
        systemTray.stop()

        assert not icon.isVisible()
        assert qtApp.quitOnLastWindowClosed()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        assert not isValid(icon)
        assert not isValid(menu)
