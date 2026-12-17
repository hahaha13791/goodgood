"""저장한 데스크톱 설정이 앱의 표시와 다음 실행에 반영되는지 검증한다."""

from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QDialogButtonBox, QLabel

from desktop import main_window
from desktop.main import _loadMockArticle
from desktop.main_window import MainWindow
from desktop.overlay_window import OverlayWindow
from desktop.settings.settings_dialog import SettingsDialog
from desktop.settings.settings_store import DEFAULT_SETTINGS, loadSettings, saveSettings
from desktop.system import do_not_disturb
from desktop.system.do_not_disturb import ForegroundState, FullscreenMonitor
from shared.mock import MOCK_DIR


@pytest.fixture
def settingsWindow(qtApp: QApplication, tmp_path: Path) -> Iterator[MainWindow]:
    """실제 사용자 설정 파일과 격리한 메인 창을 사용한다."""
    window = MainWindow(configPath=tmp_path / "config.json")
    window.show()
    yield window
    window.close()


def _openSettings(window: MainWindow) -> SettingsDialog:
    """현재 실행 중인 설정 팝업을 연다."""
    window.showSettings()
    (dialog,) = (
        widget
        for widget in QApplication.topLevelWidgets()
        if isinstance(widget, SettingsDialog) and widget.isVisible()
    )
    return dialog


def _saveDialog(dialog: SettingsDialog) -> None:
    """설정 팝업의 실제 저장 버튼을 누른다."""
    actions = dialog.findChild(QDialogButtonBox)
    assert actions is not None
    QTest.mouseClick(
        actions.button(QDialogButtonBox.StandardButton.Save), Qt.MouseButton.LeftButton
    )


@pytest.mark.parametrize("isFullscreen", (False, True), ids=("idle", "idle-and-fullscreen"))
def test_idle_switch_updates_detection_and_restores_when_allowed(
    qtApp: QApplication,
    settingsWindow: MainWindow,
    overlayImagePath: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    isFullscreen: bool,
) -> None:
    """실제 저장 버튼으로 입력 감지를 끄고 켜되 다른 표시 제한은 유지한다."""
    window = settingsWindow
    assert window.updateNewsImage(overlayImagePath)
    window.showOverlay()
    foreground = Mock(return_value=ForegroundState(isFullscreen=isFullscreen))
    idle = Mock(return_value=True)
    monkeypatch.setattr(do_not_disturb, "_readForegroundState", foreground)
    monkeypatch.setattr(do_not_disturb, "isInputIdle", idle)
    monitor = FullscreenMonitor(qtApp)
    monitor.foregroundChanged.connect(window.setForegroundState)
    window.idleDetectionEnabledChanged.connect(monitor.setIdleDetectionEnabled)

    try:
        monitor.start()
        assert window.overlayWindow.isHidden() and not window.canRequestNews()
        dialog = _openSettings(window)
        dialog.findChild(QCheckBox, "idleDetectionEnabled").setChecked(False)
        _saveDialog(dialog)

        idle.assert_called_once_with()
        assert not loadSettings(tmp_path / "config.json").idle_detection_enabled
        assert window.overlayWindow.isVisible() is not isFullscreen
        assert window.canRequestNews() is not isFullscreen

        reopened = _openSettings(window)
        reopened.findChild(QCheckBox, "idleDetectionEnabled").setChecked(True)
        _saveDialog(reopened)

        assert idle.call_count == 2
        assert window.overlayWindow.isHidden() and not window.canRequestNews()
    finally:
        monitor.stop()


def test_settings_save_updates_running_window_and_survives_restart(
    settingsWindow: MainWindow, tmp_path: Path, overlayImagePath: Path
) -> None:
    """뉴스 표시를 끄고 저장한 값이 열린 앱과 다음 시작 시의 기본 상태에 적용된다."""
    window = settingsWindow
    assert window.updateNewsImage(overlayImagePath)
    window.showOverlay()
    assert window.overlayWindow.isVisible()
    dialog = _openSettings(window)
    dialog.findChild(QCheckBox, "displayEnabled").setChecked(False)
    interval = dialog.findChild(QComboBox, "displayInterval")
    interval.setCurrentIndex(interval.findData(60))
    dialog.findChild(QCheckBox, "showOverOtherWindows").setChecked(False)
    _saveDialog(dialog)

    expected = replace(
        DEFAULT_SETTINGS,
        display_enabled=False,
        display_interval_minutes=60,
        show_over_other_windows=False,
    )
    configPath = tmp_path / "config.json"
    assert window.appSettings == loadSettings(configPath) == expected
    assert window.overlayWindow.isHidden() and not window.canShowOverlay()
    assert not window.updateNewsImage(tmp_path / "unused.png")
    assert not window.updateNewsFrames(tmp_path / "unused-frames")
    window.toggleOverlay()
    assert window.overlayWindow.isHidden()

    reopened = _openSettings(window)
    assert not reopened.findChild(QCheckBox, "displayEnabled").isChecked()
    assert reopened.findChild(QComboBox, "displayInterval").currentData() == 60
    assert not reopened.findChild(QCheckBox, "showOverOtherWindows").isChecked()
    reopened.reject()

    restarted = MainWindow(loadSettings(configPath), configPath=configPath)
    try:
        restarted.showInitialOverlay()
        assert restarted.overlayWindow.isHidden()
        assert not restarted.overlayWindow.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
        dialog = _openSettings(restarted)
        dialog.findChild(QCheckBox, "displayEnabled").setChecked(True)
        _saveDialog(dialog)
        restarted.showOverlay()
        assert restarted.overlayWindow.isHidden()
        assert not restarted.canShowOverlay()
        assert restarted.updateNewsImage(overlayImagePath)
        assert restarted.canShowOverlay()
        restarted.showOverlay()
        assert restarted.overlayWindow.isVisible()
    finally:
        restarted.close()


def test_settings_close_and_save_failure_leave_previous_settings(
    settingsWindow: MainWindow, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """편집 중 닫거나 파일 쓰기에 실패하면 실행 중 상태와 저장 값이 그대로다."""
    configPath = tmp_path / "config.json"
    saveSettings(DEFAULT_SETTINGS, configPath)
    dialog = _openSettings(settingsWindow)
    dialog.findChild(QCheckBox, "displayEnabled").setChecked(False)
    dialog.close()
    assert settingsWindow.appSettings == loadSettings(configPath) == DEFAULT_SETTINGS

    def failSave(_settings: object, _path: Path) -> None:
        raise PermissionError("test")

    monkeypatch.setattr(main_window, "saveSettings", failSave)
    dialog = _openSettings(settingsWindow)
    enabledField = dialog.findChild(QCheckBox, "displayEnabled")
    enabledField.setChecked(False)
    _saveDialog(dialog)
    assert dialog.findChild(QLabel, "saveError").isVisible()
    assert dialog.isVisible() and not enabledField.isChecked()
    assert settingsWindow.appSettings == loadSettings(configPath) == DEFAULT_SETTINGS


def test_settings_change_layer_preserves_visible_overlay_and_focus_flags(
    settingsWindow: MainWindow,
    hoverOverlay: Callable[[OverlayWindow], None],
) -> None:
    """다른 창 위 표시를 바꿔도 이미지와 카드, 위치, 포커스 방지 속성을 유지한다."""
    window = settingsWindow
    overlay = window.overlayWindow
    article = _loadMockArticle("06a87cd6e52b2d42")
    assert window.updateNewsFrames(MOCK_DIR / "frames" / Path(article.frames_url).name, article)
    window.showOverlay()
    position = QPoint(42, 76)
    overlay.move(position)
    dialog = _openSettings(window)
    hoverOverlay(overlay)
    assert window.newsCard.isVisible()
    dialog.findChild(QCheckBox, "showOverOtherWindows").setChecked(False)
    _saveDialog(dialog)

    assert overlay.isVisible() and overlay.pos() == position
    assert window.newsCard.isVisible()
    for surface in (overlay, window.newsCard):
        assert not surface.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
        assert surface.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus
        assert surface.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)


def test_settings_disable_discards_fullscreen_restore(
    settingsWindow: MainWindow, overlayImagePath: Path
) -> None:
    """전체화면 중 뉴스 표시를 끄면 앞서 숨겨진 오버레이의 복구 예약도 지운다."""
    window = settingsWindow
    assert window.updateNewsImage(overlayImagePath)
    window.showOverlay()
    window.setFullscreen(True)
    assert window.canHideOverlay()

    dialog = _openSettings(window)
    dialog.findChild(QCheckBox, "displayEnabled").setChecked(False)
    _saveDialog(dialog)
    window.showInitialOverlay()
    assert not window.canHideOverlay()
    window.setFullscreen(False)
    assert window.overlayWindow.isHidden()
