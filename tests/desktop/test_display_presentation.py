"""선택 화면과 연결 변경 후에도 이미지·카드와 표시 상태를 유지하는지 확인한다."""

import json
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest
from PySide6.QtCore import (
    QAbstractAnimation,
    QCoreApplication,
    QEvent,
    QObject,
    QRect,
    QSize,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

from desktop.animations.presentation import OverlayPresentation
from desktop.main_window import MainWindow
from desktop.overlay_window import OverlayWindow
from desktop.settings.settings_dialog import SettingsDialog
from desktop.settings.settings_store import AppSettings, loadSettings
from desktop.system.displays import screenChoices
from desktop.system.do_not_disturb import ForegroundState
from shared.mock import MOCK_DIR
from shared.schemas import NextItem

_BLOCKED_APP = r"C:\Apps\Meeting.exe"


class _TestScreen(QObject):
    availableGeometryChanged = Signal(QRect)

    def __init__(self, name: str, area: QRect) -> None:
        super().__init__()
        self._name = name
        self._area = area

    def name(self) -> str:
        return self._name

    def manufacturer(self) -> str:
        return ""

    def model(self) -> str:
        return ""

    def serialNumber(self) -> str:
        return self._name

    def geometry(self) -> QRect:
        return self._area

    def availableGeometry(self) -> QRect:
        return self._area

    def setWorkArea(self, area: QRect) -> None:
        self._area = area
        self.availableGeometryChanged.emit(area)


@pytest.fixture
def displays(monkeypatch: pytest.MonkeyPatch) -> list[_TestScreen]:
    """화면 좌표의 원점과 작업 영역 크기가 다른 가상 모니터를 제공한다."""
    screens = [
        _TestScreen("primary", QRect(0, 0, 1536, 816)),
        _TestScreen("secondary", QRect(-1920, 1080, 1920, 550)),
    ]
    monkeypatch.setattr(QGuiApplication, "screens", lambda: list(screens))
    monkeypatch.setattr(QGuiApplication, "primaryScreen", lambda: screens[0])
    monkeypatch.setattr(QGuiApplication, "screenAt", lambda _position: screens[0])
    return screens


def _screenId(screen: _TestScreen, screens: list[_TestScreen]) -> str:
    return next(
        choice.screenId for choice in screenChoices(screens, screens[0]) if choice.screen is screen
    )


def _showMockArticle(window: MainWindow) -> None:
    mockItems = json.loads((MOCK_DIR / "next_items.json").read_text(encoding="utf-8"))
    article = NextItem.model_validate(mockItems[0])
    assert window.updateNewsFrames(MOCK_DIR / "frames" / article.id, article)
    window.showOverlay()
    assert window.overlayWindow.isVisible()


def test_automatic_chooses_current_pointer_screen_for_each_display(
    qtApp: QApplication, displays: list[_TestScreen], monkeypatch: pytest.MonkeyPatch
) -> None:
    primary, secondary = displays
    window = MainWindow()
    try:
        monkeypatch.setattr(QGuiApplication, "screenAt", lambda _position: secondary)
        _showMockArticle(window)
        assert secondary.availableGeometry().contains(window.overlayWindow.geometry())

        window.hideOverlay()
        monkeypatch.setattr(QGuiApplication, "screenAt", lambda _position: primary)
        window.showOverlay()
        assert primary.availableGeometry().contains(window.overlayWindow.geometry())
    finally:
        window.close()


def test_settings_switch_moves_overlay_and_hover_card_without_restarting(
    qtApp: QApplication,
    displays: list[_TestScreen],
    tmp_path: Path,
    hoverOverlay: Callable[[OverlayWindow], None],
) -> None:
    primary, secondary = displays
    configPath = tmp_path / "config.json"
    window = MainWindow(configPath=configPath)
    try:
        _showMockArticle(window)
        timeline = window.findChild(QVariantAnimation)
        assert timeline is not None
        timeline.setCurrentTime(7000)
        hoverOverlay(window.overlayWindow)
        assert timeline.state() == QAbstractAnimation.State.Paused
        assert window.newsCard.isVisible()
        assert primary.availableGeometry().contains(window.newsCard.geometry())

        settings = replace(window.appSettings, overlay_screen_id=_screenId(secondary, displays))
        window.showSettings()
        dialog = next(
            widget for widget in qtApp.topLevelWidgets() if isinstance(widget, SettingsDialog)
        )
        dialog.settingsRequested.emit(settings)

        assert loadSettings(configPath) == window.appSettings == settings
        assert timeline.currentTime() == 7000
        assert timeline.state() == QAbstractAnimation.State.Paused
        assert window.newsCard.isVisible()
        assert secondary.availableGeometry().contains(window.overlayWindow.geometry())
        assert secondary.availableGeometry().contains(window.newsCard.geometry())

        secondary.setWorkArea(QRect(-1800, 1210, 1650, 480))
        assert secondary.availableGeometry().contains(window.overlayWindow.geometry())
        assert secondary.availableGeometry().contains(window.newsCard.geometry())
        assert timeline.currentTime() == 7000
    finally:
        window.close()


def test_animation_fits_small_work_area_and_restores_original_size(
    mainWindow: MainWindow, displays: list[_TestScreen]
) -> None:
    """발견한 작업 영역에 맞게 정사각 프레임을 줄이고 원래 크기로 복구한다."""
    screen = displays[0]
    originalArea = screen.availableGeometry()
    _showMockArticle(mainWindow)
    overlay = mainWindow.overlayWindow
    timeline = mainWindow.findChild(QVariantAnimation)
    assert timeline is not None
    originalSize = overlay.size()

    smallArea = QRect(-400, 80, 480, 200)
    screen.setWorkArea(smallArea)
    assert overlay.size() == QSize(200, 200)
    for elapsed in (5000, 10000, 15000):
        timeline.setCurrentTime(elapsed)
        assert smallArea.contains(overlay.geometry())

    screen.setWorkArea(originalArea)
    assert timeline.currentTime() == 15000
    assert overlay.size() == originalSize
    assert originalArea.contains(overlay.geometry())


@pytest.mark.parametrize("restriction", ("hover", "fullscreen", "app_rule"))
def test_removal_falls_back_to_primary_without_interrupting_display_state(
    qtApp: QApplication,
    displays: list[_TestScreen],
    hoverOverlay: Callable[[OverlayWindow], None],
    restriction: str,
) -> None:
    primary, secondary = displays
    settings = AppSettings(
        overlay_screen_id=_screenId(secondary, displays),
        app_display_rules=((_BLOCKED_APP, "hide"),),
    )
    window = MainWindow(settings)
    try:
        _showMockArticle(window)
        presentation = window.findChild(OverlayPresentation)
        timeline = window.findChild(QVariantAnimation)
        assert presentation is not None and timeline is not None
        timeline.setCurrentTime(7000)
        hoverOverlay(window.overlayWindow)
        if restriction == "fullscreen":
            window.setFullscreen(True)
        elif restriction == "app_rule":
            window.setForegroundState(ForegroundState(executablePath=_BLOCKED_APP))

        displays.remove(secondary)
        presentation._screenRemoved(secondary)

        assert window.appSettings.overlay_screen_id == settings.overlay_screen_id
        assert timeline.currentTime() == 7000
        assert timeline.state() == QAbstractAnimation.State.Paused
        assert primary.availableGeometry().contains(window.overlayWindow.geometry())
        if restriction == "hover":
            assert window.newsCard.isVisible()
            assert primary.availableGeometry().contains(window.newsCard.geometry())
        else:
            assert window.overlayWindow.isHidden() and window.newsCard.isHidden()

        if restriction == "fullscreen":
            window.setFullscreen(False)
        elif restriction == "app_rule":
            window.setForegroundState(ForegroundState())
        assert window.overlayWindow.isVisible()
        assert timeline.currentTime() == 7000
        assert primary.availableGeometry().contains(window.overlayWindow.geometry())

        displays.append(secondary)
        presentation._refreshScreens()
        assert secondary.availableGeometry().contains(window.overlayWindow.geometry())
        assert timeline.currentTime() == 7000
    finally:
        window.close()


def test_static_image_uses_selected_screen_without_starting_a_timer(
    qtApp: QApplication, displays: list[_TestScreen], overlayImagePath: Path
) -> None:
    secondary = displays[1]
    window = MainWindow(AppSettings(overlay_screen_id=_screenId(secondary, displays)))
    try:
        assert window.updateNewsImage(overlayImagePath)
        window.showOverlay()
        timeline = window.findChild(QVariantAnimation)
        assert timeline is not None
        assert window.overlayWindow.isVisible()
        assert secondary.availableGeometry().contains(window.overlayWindow.geometry())
        assert timeline.state() == QAbstractAnimation.State.Stopped
    finally:
        window.close()


def test_static_auto_screen_removal_releases_screen_before_next_article(
    qtApp: QApplication,
    displays: list[_TestScreen],
    overlayImagePath: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    primary, secondary = displays
    monkeypatch.setattr(QGuiApplication, "screenAt", lambda _position: displays[-1])
    settings = AppSettings(overlay_screen_id=_screenId(secondary, displays))
    window = MainWindow(settings, configPath=tmp_path / "config.json")
    try:
        assert window.updateNewsImage(overlayImagePath)
        window.showOverlay()
        window.showSettings()
        dialog = next(
            widget for widget in qtApp.topLevelWidgets() if isinstance(widget, SettingsDialog)
        )
        dialog.settingsRequested.emit(replace(settings, overlay_screen_id=""))
        assert window.appSettings.overlay_screen_id == ""
        assert secondary.availableGeometry().contains(window.overlayWindow.geometry())

        presentation = window.findChild(OverlayPresentation)
        assert presentation is not None
        displays.remove(secondary)
        presentation._screenRemoved(secondary)
        staticGeometry = window.overlayWindow.geometry()
        # 분리 신호를 보낸 뒤 Qt가 화면 객체를 삭제하는 흐름을 재현한다.
        secondary.deleteLater()
        QCoreApplication.sendPostedEvents(secondary, QEvent.Type.DeferredDelete)

        _showMockArticle(window)
        assert primary.availableGeometry().contains(staticGeometry)
        assert primary.availableGeometry().contains(window.overlayWindow.geometry())
    finally:
        window.close()
