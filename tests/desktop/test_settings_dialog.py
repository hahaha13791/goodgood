"""설정 팝업의 초기값, 저장 요청, 닫기 동작을 확인한다."""

from collections.abc import Iterator
from dataclasses import replace

import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialogButtonBox,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
)

from desktop.settings import app_rules
from desktop.settings.settings_dialog import SettingsDialog
from desktop.settings.settings_store import DEFAULT_SETTINGS, AppSettings, normalizeExecutablePath
from desktop.system.displays import ScreenChoice
from desktop.system.do_not_disturb import RunningApp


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
            idle_detection_enabled=False,
        ),
    ],
)
def test_dialog_displays_current_settings(qtApp: QApplication, appSettings: AppSettings) -> None:
    """MVP 기본값과 사용자가 저장한 값을 각각 입력에 표시한다."""
    dialog = SettingsDialog(appSettings)
    displayEnabled = dialog.findChild(QCheckBox, "displayEnabled")
    interval = dialog.findChild(QComboBox, "displayInterval")
    showOverOtherWindows = dialog.findChild(QCheckBox, "showOverOtherWindows")
    screenChoice = dialog.findChild(QComboBox, "overlayScreen")
    idleDetection = dialog.findChild(QCheckBox, "idleDetectionEnabled")
    assert displayEnabled is not None and interval is not None and showOverOtherWindows is not None
    assert displayEnabled.isChecked() == appSettings.display_enabled
    assert [interval.itemData(index) for index in range(interval.count())] == [15, 30, 60]
    assert interval.currentData() == appSettings.display_interval_minutes
    assert showOverOtherWindows.isChecked() == appSettings.show_over_other_windows
    assert screenChoice.currentData() == appSettings.overlay_screen_id
    assert (
        idleDetection is not None
        and idleDetection.isChecked() == appSettings.idle_detection_enabled
    )


def test_screen_choices_keep_unsaved_selection_when_disconnected(
    qtApp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    """목록을 갱신해도 편집 중인 화면과 재연결하면 돌아갈 화면을 보존한다."""
    availableScreen = qtApp.primaryScreen()
    primary = ScreenChoice("primary-id", availableScreen, "기본 모니터")
    secondary = ScreenChoice("other-id", availableScreen, "보조 모니터")
    choices = [primary, secondary]
    monkeypatch.setattr(
        "desktop.settings.settings_dialog.screenChoices", lambda *_args: tuple(choices)
    )
    dialog = SettingsDialog(DEFAULT_SETTINGS)
    try:
        screenChoice = dialog.findChild(QComboBox, "overlayScreen")
        assert [screenChoice.itemData(i) for i in range(screenChoice.count())] == [
            "",
            "primary-id",
            "other-id",
        ]
        screenChoice.setCurrentIndex(screenChoice.findData("other-id"))
        choices.remove(secondary)
        dialog._scheduleScreenRefresh()
        qtApp.processEvents()
        assert screenChoice.currentData() == "other-id"
        assert "기본 모니터에 표시" in screenChoice.currentText()

        choices.append(secondary)
        dialog._scheduleScreenRefresh()
        qtApp.processEvents()
        assert screenChoice.currentData() == "other-id"
        assert screenChoice.currentText() == "보조 모니터"

        requested = QSignalSpy(dialog.settingsRequested)
        buttons = dialog.findChild(QDialogButtonBox)
        buttons.button(QDialogButtonBox.StandardButton.Save).click()
        assert requested.at(0)[0] == replace(DEFAULT_SETTINGS, overlay_screen_id="other-id")
    finally:
        dialog.close()


def test_disconnected_saved_screen_and_automatic_option_are_selectable(qtApp: QApplication) -> None:
    """연결이 끊긴 저장 대상이 보이고 자동으로 바꿔 저장할 수 있다."""
    dialog = SettingsDialog(replace(DEFAULT_SETTINGS, overlay_screen_id="missing-screen"))
    try:
        screenChoice = dialog.findChild(QComboBox, "overlayScreen")
        assert screenChoice.currentData() == "missing-screen"
        assert "연결 안 됨" in screenChoice.currentText()

        requested = QSignalSpy(dialog.settingsRequested)
        screenChoice.setCurrentIndex(0)
        buttons = dialog.findChild(QDialogButtonBox)
        buttons.button(QDialogButtonBox.StandardButton.Save).click()
        assert requested.at(0)[0] == DEFAULT_SETTINGS
    finally:
        dialog.close()


def test_save_requests_changed_values_and_preserves_hotkey(settingsDialog: SettingsDialog) -> None:
    """저장 버튼은 변경된 값과 기존 단축키를 넘기고 저장 결과를 기다린다."""
    displayEnabled = settingsDialog.findChild(QCheckBox, "displayEnabled")
    interval = settingsDialog.findChild(QComboBox, "displayInterval")
    showOverOtherWindows = settingsDialog.findChild(QCheckBox, "showOverOtherWindows")
    idleDetection = settingsDialog.findChild(QCheckBox, "idleDetectionEnabled")
    buttons = settingsDialog.findChild(QDialogButtonBox)
    assert displayEnabled is not None and interval is not None
    assert showOverOtherWindows is not None and buttons is not None
    assert idleDetection is not None
    requested = QSignalSpy(settingsDialog.settingsRequested)
    displayEnabled.click()
    interval.setCurrentIndex(interval.findData(60))
    showOverOtherWindows.click()
    idleDetection.click()
    QTest.mouseClick(
        buttons.button(QDialogButtonBox.StandardButton.Save), Qt.MouseButton.LeftButton
    )
    assert requested.count() == 1
    assert requested.at(0)[0] == AppSettings(
        False, 60, False, "Ctrl+Alt+M", idle_detection_enabled=False
    )
    assert settingsDialog.isVisible()


@pytest.mark.parametrize("closeMethod", ["cancel", "escape", "window"])
def test_dismissing_dialog_does_not_request_save(
    settingsDialog: SettingsDialog, closeMethod: str
) -> None:
    """입력 도중 취소, Esc 또는 창 닫기를 실행하면 저장을 요청하지 않는다."""
    displayEnabled = settingsDialog.findChild(QCheckBox, "displayEnabled")
    idleDetection = settingsDialog.findChild(QCheckBox, "idleDetectionEnabled")
    buttons = settingsDialog.findChild(QDialogButtonBox)
    assert displayEnabled is not None and buttons is not None
    assert idleDetection is not None
    requested = QSignalSpy(settingsDialog.settingsRequested)
    displayEnabled.click()
    idleDetection.click()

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
    assert "저장 실패" in saveError.text()
    assert interval.currentData() == 15


@pytest.mark.parametrize(
    ("objectName", "label"),
    (("displayEnabled", "뉴스 표시"), ("idleDetectionEnabled", "자리 비움 감지")),
)
def test_keyboard_toggle_displays_state_with_stable_accessible_name(
    settingsDialog: SettingsDialog,
    objectName: str,
    label: str,
) -> None:
    """스페이스로 상태를 바꾸면 글자도 바뀌고 입력 이름은 유지된다."""
    toggle = settingsDialog.findChild(QCheckBox, objectName)
    assert toggle.text() == "켜짐"

    QTest.keyClick(toggle, Qt.Key.Key_Space)

    assert not toggle.isChecked()
    assert toggle.text() == "꺼짐"
    assert toggle.accessibleName() == label


def test_short_dialog_scrolls_to_keyboard_focus_and_keeps_footer_visible(
    qtApp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    """작은 창에서도 탭으로 앱 규칙을 찾고 저장·취소 버튼을 계속 볼 수 있다."""
    runningApp = RunningApp(executablePath=r"C:\Apps\Notes.exe", name="메모 앱")
    monkeypatch.setattr(app_rules, "runningApps", lambda: (runningApp,))
    dialog = SettingsDialog(DEFAULT_SETTINGS)
    dialog.resize(dialog.minimumWidth(), 310)
    try:
        dialog.show()
        scroll = dialog.findChild(QScrollArea, "settingsScroll")
        toggle = dialog.findChild(QCheckBox, "displayEnabled")
        buttons = dialog.findChild(QDialogButtonBox)
        toggle.setFocus()
        qtApp.processEvents()

        for fieldName in (
            "displayInterval",
            "showOverOtherWindows",
            "overlayScreen",
            "idleDetectionEnabled",
            "unlistedAppAction",
            "ruleApps",
            "refreshRuleApps",
            "ruleAppPath",
            "selectedAppAction",
        ):
            QTest.keyClick(dialog.focusWidget(), Qt.Key.Key_Tab)
            qtApp.processEvents()
            focused = dialog.focusWidget()
            assert focused.objectName() == fieldName
            focusedRect = QRect(focused.mapTo(scroll.viewport(), QPoint()), focused.size())
            assert scroll.viewport().rect().contains(focusedRect)

        assert scroll.verticalScrollBar().value() > 0
        assert scroll.horizontalScrollBar().maximum() == 0

        scroll.setFocus()
        QTest.keyClick(scroll, Qt.Key.Key_PageDown)
        qtApp.processEvents()

        collectedAt = dialog.findChild(QLabel, "lastCollectedAt")
        collectedRect = QRect(collectedAt.mapTo(scroll.viewport(), QPoint()), collectedAt.size())
        assert scroll.viewport().rect().contains(collectedRect)
        for standardButton in (buttons.StandardButton.Save, buttons.StandardButton.Cancel):
            button = buttons.button(standardButton)
            assert dialog.rect().contains(QRect(button.mapTo(dialog, QPoint()), button.size()))
    finally:
        dialog.close()


def test_refresh_and_edit_running_app_with_keyboard(
    qtApp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    """실행 목록을 새로고침해 앱을 키보드로 선택하고 미등록 동작과 규칙을 저장한다."""
    runningApps: list[RunningApp] = []
    monkeypatch.setattr(app_rules, "runningApps", lambda: runningApps)
    dialog = SettingsDialog(DEFAULT_SETTINGS)
    try:
        dialog.show()
        apps = dialog.findChild(QComboBox, "ruleApps")
        refresh = dialog.findChild(QPushButton, "refreshRuleApps")
        status = dialog.findChild(QLabel, "ruleAppsStatus")
        path = dialog.findChild(QLineEdit, "ruleAppPath")
        action = dialog.findChild(QComboBox, "selectedAppAction")
        defaultAction = dialog.findChild(QComboBox, "unlistedAppAction")
        buttons = dialog.findChild(QDialogButtonBox)
        assert not apps.isEnabled() and not action.isEnabled()
        assert status.isVisible() and dialog.findChild(QLabel, "serverStatus").isVisible()

        otherApp = RunningApp(executablePath=r"C:\Apps\Study.exe", name="과제 앱")
        runningApps.extend(
            [RunningApp(executablePath=r"C:\Apps\Notes.exe", name="메모 앱"), otherApp]
        )
        QTest.keyClick(refresh, Qt.Key.Key_Space)
        assert not status.isVisible()
        assert [apps.itemText(index) for index in range(apps.count())] == ["메모 앱", "과제 앱"]

        QTest.keyClick(apps, Qt.Key.Key_Down)
        selectedPath = normalizeExecutablePath(otherApp.executablePath)
        assert path.text() == selectedPath
        QTest.keyClick(action, Qt.Key.Key_End)
        QTest.keyClick(defaultAction, Qt.Key.Key_Down)
        requested = QSignalSpy(dialog.settingsRequested)
        QTest.keyClick(buttons.button(QDialogButtonBox.StandardButton.Save), Qt.Key.Key_Space)
        assert requested.count() == 1
        assert requested.at(0)[0] == replace(
            DEFAULT_SETTINGS,
            unlisted_app_action="hide",
            app_display_rules=((selectedPath, "hide"),),
        )
    finally:
        dialog.close()


def test_saved_offline_rule_can_be_changed_or_removed(
    qtApp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    """꺼진 앱의 저장 규칙을 편집할 수 있고 기본 동작을 선택하면 해당 규칙을 삭제한다."""
    monkeypatch.setattr(app_rules, "runningApps", lambda: ())
    removedPath = normalizeExecutablePath(r"C:\Apps\Archive.exe")
    updatedPath = normalizeExecutablePath(r"C:\Apps\Editor.exe")
    appSettings = replace(
        DEFAULT_SETTINGS,
        app_display_rules=((removedPath, "hide"), (updatedPath, "hide")),
    )
    dialog = SettingsDialog(appSettings)
    try:
        dialog.show()
        apps = dialog.findChild(QComboBox, "ruleApps")
        action = dialog.findChild(QComboBox, "selectedAppAction")
        assert apps.count() == 2
        assert all("실행 안 함" in apps.itemText(index) for index in range(apps.count()))

        apps.setCurrentIndex(apps.findData(updatedPath))
        assert action.currentData() == "hide"
        action.setCurrentIndex(action.findData("show"))
        apps.setCurrentIndex(apps.findData(removedPath))
        action.setCurrentIndex(0)
        assert apps.findData(removedPath) == -1

        requested = QSignalSpy(dialog.settingsRequested)
        buttons = dialog.findChild(QDialogButtonBox)
        buttons.button(QDialogButtonBox.StandardButton.Save).click()
        assert requested.at(0)[0] == replace(
            appSettings, app_display_rules=((updatedPath, "show"),)
        )
        assert appSettings.app_display_rules == ((removedPath, "hide"), (updatedPath, "hide"))
    finally:
        dialog.close()


def test_rule_edits_survive_refresh_and_save_error_but_cancel_discards_them(
    qtApp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    """편집한 앱이 꺼지거나 저장에 실패해도 입력은 남고 취소 시 저장 요청은 없다."""
    executablePath = r"C:\Apps\Meet.exe"
    runningApps = [RunningApp(executablePath=executablePath, name="회의 앱")]
    monkeypatch.setattr(app_rules, "runningApps", lambda: runningApps)
    dialog = SettingsDialog(DEFAULT_SETTINGS)
    try:
        dialog.show()
        apps = dialog.findChild(QComboBox, "ruleApps")
        action = dialog.findChild(QComboBox, "selectedAppAction")
        refresh = dialog.findChild(QPushButton, "refreshRuleApps")
        action.setCurrentIndex(action.findData("hide"))
        runningApps.clear()
        refresh.click()
        assert apps.currentData() == normalizeExecutablePath(executablePath)
        assert "실행 안 함" in apps.currentText()
        dialog.showSaveError()
        assert dialog.findChild(QLabel, "saveError").isVisible()
        assert action.currentData() == "hide"

        requested = QSignalSpy(dialog.settingsRequested)
        buttons = dialog.findChild(QDialogButtonBox)
        QTest.keyClick(buttons.button(QDialogButtonBox.StandardButton.Cancel), Qt.Key.Key_Space)
        assert not dialog.isVisible() and requested.count() == 0
        assert DEFAULT_SETTINGS.app_display_rules == ()
    finally:
        dialog.close()
