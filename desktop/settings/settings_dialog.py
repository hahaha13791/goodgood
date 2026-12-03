"""사용자의 뉴스 표시 설정을 확인하고 변경할 수 있는 팝업."""

from dataclasses import replace

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from desktop.settings.app_rules import AppRulesEditor
from desktop.settings.server_status import SettingsStatus
from desktop.settings.settings_store import ALLOWED_DISPLAY_INTERVALS, AppSettings
from shared.config import SERVER_URL

_DIALOG_MIN_WIDTH = 380
_DIALOG_MARGINS = (16, 16, 16, 16)
_DIALOG_SPACING = 12


class SettingsDialog(QDialog):
    """저장 요청과 취소를 구분하고 저장 실패가 나면 입력을 유지한다."""

    settingsRequested = Signal(object)

    def __init__(
        self,
        appSettings: AppSettings,
        parent: QWidget | None = None,
        *,
        serverUrl: str = SERVER_URL,
    ) -> None:
        """현재 설정의 입력 항목과 서버 상태 영역을 표시한다."""
        super().__init__(parent)
        self._appSettings = appSettings
        self.setWindowTitle("설정")
        self.setMinimumWidth(_DIALOG_MIN_WIDTH)
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)

        displayGroup = QGroupBox("표시 설정", self)
        self._displayEnabled = QCheckBox("뉴스 표시 켜기", displayGroup)
        self._displayEnabled.setObjectName("displayEnabled")
        self._displayEnabled.setChecked(appSettings.display_enabled)
        self._displayInterval = QComboBox(displayGroup)
        self._displayInterval.setObjectName("displayInterval")
        for minutes in ALLOWED_DISPLAY_INTERVALS:
            self._displayInterval.addItem(f"{minutes}분", minutes)
        self._displayInterval.setCurrentIndex(
            self._displayInterval.findData(appSettings.display_interval_minutes)
        )
        self._showOverOtherWindows = QCheckBox("다른 창 위에 표시", displayGroup)
        self._showOverOtherWindows.setObjectName("showOverOtherWindows")
        self._showOverOtherWindows.setChecked(appSettings.show_over_other_windows)

        displayLayout = QFormLayout(displayGroup)
        displayLayout.addRow(self._displayEnabled)
        displayLayout.addRow("표시 간격", self._displayInterval)
        displayLayout.addRow(self._showOverOtherWindows)

        self._appRules = AppRulesEditor(appSettings, self)
        self._saveError = QLabel("설정을 저장할 수 없습니다. 다시 시도해 주세요.", self)
        self._saveError.setObjectName("saveError")
        self._saveError.setWordWrap(True)
        self._saveError.hide()

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel, self
        )
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("저장")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("취소")
        buttons.accepted.connect(self._requestSave)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(*_DIALOG_MARGINS)
        layout.setSpacing(_DIALOG_SPACING)
        layout.addWidget(displayGroup)
        layout.addWidget(self._appRules)
        layout.addWidget(SettingsStatus(serverUrl, self))
        layout.addWidget(self._saveError)
        layout.addWidget(buttons)

    def showSaveError(self) -> None:
        """저장 오류를 팝업 안에 표시하고 다시 저장할 수 있도록 한다."""
        self._saveError.show()

    @Slot()
    def _requestSave(self) -> None:
        """화면에서 편집한 값만 기존 설정에 반영해 저장을 요청한다."""
        self._saveError.hide()
        self.settingsRequested.emit(
            replace(
                self._appSettings,
                display_enabled=self._displayEnabled.isChecked(),
                display_interval_minutes=self._displayInterval.currentData(),
                show_over_other_windows=self._showOverOtherWindows.isChecked(),
                unlisted_app_action=self._appRules.unlistedAppAction(),
                app_display_rules=self._appRules.appDisplayRules(),
            )
        )
