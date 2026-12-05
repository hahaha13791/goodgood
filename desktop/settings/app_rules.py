"""실행 중인 앱과 저장된 앱별 표시 규칙을 설정 팝업에서 편집한다."""

from pathlib import PureWindowsPath

from PySide6.QtCore import QSignalBlocker, Slot
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QWidget,
)

from desktop.settings.settings_store import AppSettings, normalizeExecutablePath
from desktop.system.do_not_disturb import runningApps

_ACTIONS = (("표시", "show"), ("숨김", "hide"))
_APPS_ROW_SPACING = 8


class AppRulesEditor(QGroupBox):
    """저장하기 전까지 원본 설정과 분리해 앱별 동작을 편집한다."""

    def __init__(self, appSettings: AppSettings, parent: QWidget) -> None:
        """실행 목록과 저장된 규칙을 같은 선택 항목에 표시한다."""
        super().__init__("앱별 표시 규칙", parent)
        self._rules = dict(appSettings.app_display_rules)
        self._runningNames: dict[str, str] = {}
        self._defaultAction = QComboBox(self)
        self._defaultAction.setObjectName("unlistedAppAction")
        for label, action in _ACTIONS:
            self._defaultAction.addItem(label, action)
        self._defaultAction.setCurrentIndex(
            self._defaultAction.findData(appSettings.unlisted_app_action)
        )

        self._apps = QComboBox(self)
        self._apps.setObjectName("ruleApps")
        self._apps.setAccessibleDescription("실행 중인 앱과 규칙을 저장한 앱을 고를 수 있습니다.")
        self._apps.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self._apps.setMinimumContentsLength(15)
        refreshButton = QPushButton("새로고침", self)
        refreshButton.setObjectName("refreshRuleApps")
        refreshButton.setAutoDefault(False)
        refreshButton.clicked.connect(self._refreshApps)
        appsRow = QHBoxLayout()
        appsRow.setSpacing(_APPS_ROW_SPACING)
        appsRow.addWidget(self._apps, 1)
        appsRow.addWidget(refreshButton)
        appsLabel = QLabel("앱 선택", self)
        appsLabel.setBuddy(self._apps)

        self._path = QLineEdit(self)
        self._path.setObjectName("ruleAppPath")
        self._path.setReadOnly(True)
        self._action = QComboBox(self)
        self._action.setObjectName("selectedAppAction")
        self._action.addItem("기본 동작 따르기 (규칙 없음)")
        for label, action in _ACTIONS:
            self._action.addItem(label, action)
        self._status = QLabel("실행 중인 앱을 찾지 못했습니다.", self)
        self._status.setObjectName("ruleAppsStatus")
        self._status.setWordWrap(True)

        layout = QFormLayout(self)
        layout.addRow("미등록 앱", self._defaultAction)
        layout.addRow(appsLabel, appsRow)
        layout.addRow("실행 경로", self._path)
        layout.addRow("선택한 앱 규칙", self._action)
        layout.addRow(self._status)
        self._apps.currentIndexChanged.connect(self._showSelectedRule)
        self._action.currentIndexChanged.connect(self._editSelectedRule)
        self._refreshApps()

    def unlistedAppAction(self) -> str:
        """저장 요청에 사용할 미등록 앱의 동작을 반환한다."""
        return self._defaultAction.currentData()

    def appDisplayRules(self) -> tuple[tuple[str, str], ...]:
        """명시적으로 선택한 규칙만 실행 파일 경로와 함께 반환한다."""
        return tuple(self._rules.items())

    @Slot()
    def _refreshApps(self) -> None:
        self._runningNames = {}
        for app in runningApps():
            try:
                path = normalizeExecutablePath(app.executablePath)
            except ValueError:
                # OS에서 받은 경로 중 저장할 수 없는 값은 선택지에 넣지 않는다.
                continue
            self._runningNames[path] = app.name
        self._status.setVisible(not self._runningNames)
        self._populateApps()

    def _populateApps(self) -> None:
        selectedPath = self._apps.currentData()
        offlinePaths = self._rules.keys() - self._runningNames.keys()
        with QSignalBlocker(self._apps):
            self._apps.clear()
            for path, name in self._runningNames.items():
                self._apps.addItem(name, path)
            for path in sorted(offlinePaths):
                self._apps.addItem(f"{PureWindowsPath(path).name} (실행 안 함)", path)
            if selectedPath is not None and (index := self._apps.findData(selectedPath)) >= 0:
                self._apps.setCurrentIndex(index)
            self._apps.setEnabled(self._apps.count() > 0)
        self._showSelectedRule()

    @Slot()
    def _showSelectedRule(self) -> None:
        path = self._apps.currentData()
        self._path.setText(path or "")
        self._path.setToolTip(path or "")
        self._path.setCursorPosition(0)
        self._action.setEnabled(path is not None)
        action = self._rules.get(path)
        with QSignalBlocker(self._action):
            self._action.setCurrentIndex(self._action.findData(action) if action is not None else 0)

    @Slot()
    def _editSelectedRule(self) -> None:
        path = self._apps.currentData()
        if path is None:
            return
        action = self._action.currentData()
        if action is not None:
            self._rules[path] = action
        else:
            self._rules.pop(path, None)
            if path not in self._runningNames:
                self._populateApps()
