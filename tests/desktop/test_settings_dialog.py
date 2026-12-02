"""설정 팝업의 초기값, 저장 요청, 닫기 동작을 확인한다."""

from collections.abc import Iterator
from dataclasses import replace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QDialogButtonBox, QLabel

from desktop.settings.settings_dialog import SettingsDialog
from desktop.settings.settings_store import DEFAULT_SETTINGS, AppSettings


@pytest.fixture
def settingsDialog(qtApp: QApplication) -> Iterator[SettingsDialog]:
    """사용 중인 설정이 있는 팝업을 열고 테스트 후 닫는다."""
    dialog = SettingsDialog(replace(DEFAULT_SETTINGS, toggle_hotkey="Ctrl+Alt+M"))
    dialog.show()
    qtApp.processEvents()
    yield dialog
    dialog.close()


@pytest.mark.parametrize(
    "appSettings",
    [
        DEFAULT_SETTINGS,
        replace(
            DEFAULT_SETTINGS,
            display_enabled=False,
            display_interval_minutes=15,
            show_over_other_windows=False,
        ),
    ],
)
def test_dialog_displays_current_settings(qtApp: QApplication, appSettings: AppSettings) -> None:
    """MVP 기본값과 사용자가 저장한 값을 각각 입력에 표시한다."""
    dialog = SettingsDialog(appSettings)
    displayEnabled = dialog.findChild(QCheckBox, "displayEnabled")
    interval = dialog.findChild(QComboBox, "displayInterval")
    showOverOtherWindows = dialog.findChild(QCheckBox, "showOverOtherWindows")
    assert displayEnabled is not None and interval is not None and showOverOtherWindows is not None
    assert displayEnabled.isChecked() == appSettings.display_enabled
    assert [interval.itemData(index) for index in range(interval.count())] == [15, 30, 60]
    assert interval.currentData() == appSettings.display_interval_minutes
    assert showOverOtherWindows.isChecked() == appSettings.show_over_other_windows


def test_save_requests_changed_values_and_preserves_hotkey(settingsDialog: SettingsDialog) -> None:
    """저장 버튼은 변경된 값과 기존 단축키를 넘기고 저장 결과를 기다린다."""
    displayEnabled = settingsDialog.findChild(QCheckBox, "displayEnabled")
    interval = settingsDialog.findChild(QComboBox, "displayInterval")
    showOverOtherWindows = settingsDialog.findChild(QCheckBox, "showOverOtherWindows")
    buttons = settingsDialog.findChild(QDialogButtonBox)
    assert displayEnabled is not None and interval is not None
    assert showOverOtherWindows is not None and buttons is not None
    requested = QSignalSpy(settingsDialog.settingsRequested)
    displayEnabled.click()
    interval.setCurrentIndex(interval.findData(60))
    showOverOtherWindows.click()
    QTest.mouseClick(
        buttons.button(QDialogButtonBox.StandardButton.Save), Qt.MouseButton.LeftButton
    )
    assert requested.count() == 1
    assert requested.at(0)[0] == AppSettings(False, 60, False, "Ctrl+Alt+M")
    assert settingsDialog.isVisible()


@pytest.mark.parametrize("closeMethod", ["cancel", "escape", "window"])
def test_dismissing_dialog_does_not_request_save(
    settingsDialog: SettingsDialog, closeMethod: str
) -> None:
    """입력 도중 취소, Esc 또는 창 닫기를 실행하면 저장을 요청하지 않는다."""
    displayEnabled = settingsDialog.findChild(QCheckBox, "displayEnabled")
    buttons = settingsDialog.findChild(QDialogButtonBox)
    assert displayEnabled is not None and buttons is not None
    requested = QSignalSpy(settingsDialog.settingsRequested)
    displayEnabled.click()

    if closeMethod == "cancel":
        QTest.mouseClick(
            buttons.button(QDialogButtonBox.StandardButton.Cancel), Qt.MouseButton.LeftButton
        )
    elif closeMethod == "escape":
        QTest.keyClick(settingsDialog, Qt.Key.Key_Escape)
    else:
        settingsDialog.close()

    assert not settingsDialog.isVisible()
    assert requested.count() == 0


def test_save_error_is_visible_without_discarding_input(settingsDialog: SettingsDialog) -> None:
    """저장 오류가 표시되어도 입력한 설정은 그대로 남는다."""
    interval = settingsDialog.findChild(QComboBox, "displayInterval")
    saveError = settingsDialog.findChild(QLabel, "saveError")
    assert interval is not None and saveError is not None
    assert not saveError.isVisible()
    interval.setCurrentIndex(interval.findData(15))

    settingsDialog.showSaveError()

    assert settingsDialog.isVisible()
    assert saveError.isVisible()
    assert interval.currentData() == 15
