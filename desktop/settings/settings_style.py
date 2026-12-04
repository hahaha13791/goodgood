"""설정 창의 구역과 입력 요소에 적용하는 Qt 스타일."""

from pathlib import Path

_ASSET_DIR = Path(__file__).resolve().parent.as_posix()

SETTINGS_STYLE = """
QDialog#settingsDialog, QWidget#settingsContent {
    background: #f1f3f7;
}
QLabel, QCheckBox, QComboBox, QLineEdit, QPushButton {
    color: #222c3b;
    font-size: 10pt;
}
QLabel#settingsTitle {
    font-size: 20pt;
    font-weight: bold;
}
QCheckBox {
    border: 2px solid transparent;
    border-radius: 6px;
    padding: 2px 6px;
    spacing: 7px;
}
QCheckBox::indicator {
    width: 32px;
    height: 18px;
}
QCheckBox::indicator:checked {
    image: url("__ASSET_DIR__/toggle_on.svg");
}
QCheckBox::indicator:unchecked {
    image: url("__ASSET_DIR__/toggle_off.svg");
}
QScrollArea#settingsScroll {
    background: transparent;
}
QScrollArea#settingsScroll:focus {
    border: 2px solid #205bcc;
    border-radius: 8px;
}
QGroupBox#settingsSection {
    background: #ffffff;
    border: 1px solid #dce1e9;
    border-radius: 12px;
    padding-top: 12px;
    color: #222c3b;
    font-size: 11pt;
    font-weight: bold;
}
QGroupBox#settingsSection::title {
    subcontrol-origin: border;
    subcontrol-position: top left;
    left: 16px;
    top: 8px;
}
QComboBox, QLineEdit, QPushButton {
    background: #f7f8fa;
    border: 1px solid #cbd3df;
    border-radius: 6px;
    min-height: 18px;
    padding: 4px 8px;
}
QComboBox {
    padding-right: 27px;
}
QComboBox::drop-down {
    width: 25px;
    border: none;
}
QComboBox::down-arrow {
    image: url("__ASSET_DIR__/chevron_down.svg");
    width: 11px;
    height: 7px;
}
QComboBox QAbstractItemView {
    background: #ffffff;
    border: 1px solid #cbd3df;
    color: #222c3b;
    selection-background-color: #e0edff;
    selection-color: #173962;
}
QComboBox:disabled, QLineEdit[readOnly="true"] {
    background: #eef1f5;
    color: #48556a;
}
QPushButton {
    background: #ffffff;
    padding: 4px 12px;
}
QPushButton:hover {
    background: #edf2f9;
}
QFrame#settingsFooter {
    border-top: 1px solid #d5dce7;
}
QDialogButtonBox QPushButton {
    min-width: 65px;
    padding: 5px 12px;
}
QPushButton#saveSettingsButton {
    background: #205bcc;
    border-color: #205bcc;
    color: #ffffff;
    font-weight: bold;
}
QPushButton#saveSettingsButton:hover {
    background: #184aaf;
    border-color: #184aaf;
}
QCheckBox:focus, QComboBox:focus, QLineEdit:focus, QPushButton:focus {
    border: 2px solid #205bcc;
}
QPushButton#saveSettingsButton:focus {
    border: 2px dashed #102957;
}
QLabel#serverStatus {
    border-radius: 8px;
    font-weight: bold;
    padding: 2px 8px;
}
QLabel#serverStatus[statusTone="pending"] {
    background: #edf0f4;
    color: #364359;
}
QLabel#serverStatus[statusTone="healthy"] {
    background: #e4f3e9;
    color: #195737;
}
QLabel#serverStatus[statusTone="unhealthy"], QLabel#saveError {
    background: #fff0ef;
    color: #8b2827;
}
QLabel#saveError {
    border: 1px solid #e8b7b5;
    border-radius: 7px;
    font-weight: bold;
    padding: 6px 9px;
}
""".replace("__ASSET_DIR__", _ASSET_DIR)
