"""사용자의 뉴스 표시 설정을 확인하고 변경할 수 있는 팝업."""

from dataclasses import replace

from PySide6.QtCore import Qt, QTimer, Signal, Slot
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QGroupBox,
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from desktop.settings.app_rules import AppRulesEditor
from desktop.settings.server_status import SettingsStatus
from desktop.settings.settings_store import ALLOWED_DISPLAY_INTERVALS, AppSettings
from desktop.settings.settings_style import SETTINGS_STYLE
from desktop.system.displays import screenChoices
from shared.config import SERVER_URL

_DIALOG_WIDTH = 520
_DIALOG_MIN_WIDTH = 470
_DIALOG_MARGINS = (20, 16, 20, 16)
_DIALOG_SPACING = 12
_CONTENT_MARGINS = (0, 0, 0, 0)
_SECTION_MARGINS = (16, 24, 16, 14)
_SECTION_COLUMN_SPACING = 16
_SECTION_ROW_SPACING = 7
_FOOTER_MARGINS = (0, 10, 0, 0)
_FOOTER_SPACING = 8
_FOCUSED_INPUT_MARGINS = (0, 6)
# 첫 표시 때 본문 크기 힌트가 커질 수 있어 기본 창이 스크롤되지 않도록 여유를 둔다.
_INITIAL_HEIGHT_BUFFER = 12
_SCREEN_GAP = 48


class _SettingsToggle(QCheckBox):
    """체크박스 동작과 접근성 이름을 유지하면서 현재 상태를 글자로 표시한다."""

    def __init__(self, name: str, isChecked: bool, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAccessibleName(name)
        self.setChecked(isChecked)
        self._showState(isChecked)
        self.toggled.connect(self._showState)

    @Slot(bool)
    def _showState(self, isChecked: bool) -> None:
        self.setText("켜짐" if isChecked else "꺼짐")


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
        app = QApplication.instance()
        if not isinstance(app, QApplication):
            raise RuntimeError("설정 창을 열려면 QApplication이 필요합니다.")
        super().__init__(parent)
        self._appSettings = appSettings
        self.setWindowTitle("설정")
        self.setObjectName("settingsDialog")
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)

        title = QLabel("설정", self)
        title.setObjectName("settingsTitle")

        content = QWidget(self)
        content.setObjectName("settingsContent")
        displayGroup = QGroupBox("표시 설정", content)
        self._displayEnabled = _SettingsToggle(
            "뉴스 표시", appSettings.display_enabled, displayGroup
        )
        self._displayEnabled.setObjectName("displayEnabled")
        self._displayInterval = QComboBox(displayGroup)
        self._displayInterval.setObjectName("displayInterval")
        for minutes in ALLOWED_DISPLAY_INTERVALS:
            self._displayInterval.addItem(f"{minutes}분", minutes)
        self._displayInterval.setCurrentIndex(
            self._displayInterval.findData(appSettings.display_interval_minutes)
        )
        self._showOverOtherWindows = _SettingsToggle(
            "다른 창 위에 표시", appSettings.show_over_other_windows, displayGroup
        )
        self._showOverOtherWindows.setObjectName("showOverOtherWindows")
        self._overlayScreen = QComboBox(displayGroup)
        self._overlayScreen.setObjectName("overlayScreen")
        self._overlayScreen.setAccessibleName("표시 화면")
        self._idleDetectionEnabled = _SettingsToggle(
            "자리 비움 감지", appSettings.idle_detection_enabled, displayGroup
        )
        self._idleDetectionEnabled.setObjectName("idleDetectionEnabled")
        self._refreshScreenChoices()
        app.screenAdded.connect(self._scheduleScreenRefresh)
        app.screenRemoved.connect(self._scheduleScreenRefresh)
        app.primaryScreenChanged.connect(self._scheduleScreenRefresh)

        displayLayout = QFormLayout(displayGroup)
        displayLayout.addRow(self._displayEnabled.accessibleName(), self._displayEnabled)
        displayLayout.setAlignment(self._displayEnabled, Qt.AlignmentFlag.AlignLeft)
        displayLayout.addRow("표시 간격", self._displayInterval)
        displayLayout.addRow(
            self._showOverOtherWindows.accessibleName(), self._showOverOtherWindows
        )
        displayLayout.setAlignment(self._showOverOtherWindows, Qt.AlignmentFlag.AlignLeft)
        displayLayout.addRow(self._overlayScreen.accessibleName(), self._overlayScreen)
        displayLayout.addRow(
            self._idleDetectionEnabled.accessibleName(), self._idleDetectionEnabled
        )
        displayLayout.setAlignment(self._idleDetectionEnabled, Qt.AlignmentFlag.AlignLeft)

        self._appRules = AppRulesEditor(appSettings, content)
        serverStatus = SettingsStatus(serverUrl, content)
        contentLayout = QVBoxLayout(content)
        contentLayout.setContentsMargins(*_CONTENT_MARGINS)
        contentLayout.setSpacing(_DIALOG_SPACING)
        for section in (displayGroup, self._appRules, serverStatus):
            section.setObjectName("settingsSection")
            sectionForm = section.layout()
            sectionForm.setContentsMargins(*_SECTION_MARGINS)
            sectionForm.setHorizontalSpacing(_SECTION_COLUMN_SPACING)
            sectionForm.setVerticalSpacing(_SECTION_ROW_SPACING)
            sectionForm.setLabelAlignment(
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
            )
            sectionForm.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
            sectionForm.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
            contentLayout.addWidget(section)
        contentLayout.addStretch(1)

        self._scroll = QScrollArea(self)
        self._scroll.setObjectName("settingsScroll")
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setWidgetResizable(True)
        self._scroll.setAccessibleName("설정 항목")
        self._scroll.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._scroll.setWidget(content)

        footer = QFrame(self)
        footer.setObjectName("settingsFooter")
        self._saveError = QLabel(
            "저장 실패 · 설정을 저장할 수 없습니다. 다시 시도해 주세요.", footer
        )
        self._saveError.setObjectName("saveError")
        self._saveError.setWordWrap(True)
        self._saveError.hide()

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel, footer
        )
        saveButton = buttons.button(QDialogButtonBox.StandardButton.Save)
        saveButton.setText("저장")
        saveButton.setObjectName("saveSettingsButton")
        cancelButton = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        cancelButton.setText("취소")
        footerLayout = QVBoxLayout(footer)
        footerLayout.setContentsMargins(*_FOOTER_MARGINS)
        footerLayout.setSpacing(_FOOTER_SPACING)
        footerLayout.addWidget(self._saveError)
        footerLayout.addWidget(buttons)
        buttons.accepted.connect(self._requestSave)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(*_DIALOG_MARGINS)
        layout.setSpacing(_DIALOG_SPACING)
        layout.addWidget(title)
        layout.addWidget(self._scroll, 1)
        layout.addWidget(footer)
        self.setStyleSheet(SETTINGS_STYLE)
        self.ensurePolished()

        available = self.screen().availableGeometry()
        availableWidth = available.width() - _SCREEN_GAP
        self.setMinimumWidth(min(_DIALOG_MIN_WIDTH, availableWidth))
        contentHeight = content.sizeHint().height()
        outerHeight = title.sizeHint().height() + footer.sizeHint().height()
        margins = layout.contentsMargins()
        preferredHeight = contentHeight + outerHeight + margins.top() + margins.bottom()
        preferredHeight += (layout.count() - 1) * layout.spacing() + _INITIAL_HEIGHT_BUFFER
        self.resize(
            min(_DIALOG_WIDTH, availableWidth),
            min(preferredHeight, available.height() - _SCREEN_GAP),
        )
        self._displayEnabled.setFocus(Qt.FocusReason.OtherFocusReason)

    def focusNextPrevChild(self, isNext: bool) -> bool:
        """작은 창에서 탭으로 이동한 입력을 스크롤 영역 안에 표시한다."""
        hasMoved = super().focusNextPrevChild(isNext)
        if hasMoved:
            QTimer.singleShot(0, self, self._revealFocusedInput)
        return hasMoved

    def _revealFocusedInput(self) -> None:
        focused = self.focusWidget()
        if focused is not None and self._scroll.widget().isAncestorOf(focused):
            self._scroll.ensureWidgetVisible(focused, *_FOCUSED_INPUT_MARGINS)

    def showSaveError(self) -> None:
        """저장 오류를 팝업 안에 표시하고 다시 저장할 수 있도록 한다."""
        self._saveError.show()

    @Slot()
    def _scheduleScreenRefresh(self) -> None:
        """화면 연결 상태가 반영된 뒤 표시 화면 목록을 갱신한다."""
        QTimer.singleShot(0, self, self._refreshScreenChoices)

    @Slot()
    def _refreshScreenChoices(self) -> None:
        """연결 상태가 바뀌어도 저장 전 선택한 값은 유지한다."""
        screenId = self._overlayScreen.currentData()
        if screenId is None:
            screenId = self._appSettings.overlay_screen_id

        self._overlayScreen.clear()
        self._overlayScreen.addItem("자동 (포인터가 있는 화면)", "")
        for choice in screenChoices(QGuiApplication.screens(), QGuiApplication.primaryScreen()):
            self._overlayScreen.addItem(choice.label, choice.screenId)
        index = self._overlayScreen.findData(screenId)
        if index < 0:
            index = self._overlayScreen.count()
            self._overlayScreen.addItem("연결 안 됨 (기본 모니터에 표시)", screenId)
        self._overlayScreen.setCurrentIndex(index)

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
                overlay_screen_id=self._overlayScreen.currentData(),
                idle_detection_enabled=self._idleDetectionEnabled.isChecked(),
            )
        )
