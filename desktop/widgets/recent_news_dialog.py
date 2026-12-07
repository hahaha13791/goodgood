"""트레이의 최근 뉴스 목록에서 원문을 다시 열고 기록을 지운다."""

from html import escape

from PySide6.QtCore import QSignalBlocker, Qt, Slot
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from desktop.feed.recent_news import RecentNewsEntry, RecentNewsStore
from desktop.settings.settings_style import SETTINGS_STYLE
from desktop.widgets import news_card

_DIALOG_SIZE = (520, 360)
_DIALOG_MARGINS = (20, 16, 20, 16)
_DIALOG_SPACING = 12
_FOOTER_MARGINS = (0, 10, 0, 0)
_FOOTER_SPACING = 8
_ENTRY_ROLE = Qt.ItemDataRole.UserRole
_DIALOG_STYLE = """
QDialog#recentNewsDialog { background: #f1f3f7; }
QListWidget#recentNewsList, QLabel#recentNewsEmpty {
    background: #ffffff;
    border: 1px solid #dce1e9;
    border-radius: 8px;
    color: #222c3b;
    font-size: 10pt;
}
QListWidget#recentNewsList:focus { border: 2px solid #205bcc; }
QListWidget#recentNewsList::item { padding: 6px 8px; }
QListWidget#recentNewsList::item:selected {
    background: #e0edff;
    color: #173962;
}
QPushButton:disabled { color: #667384; background: #eef1f5; }
QLabel#recentNewsError { color: #8b2827; }
QFrame#recentNewsFooter { border-top: 1px solid #d5dce7; }
"""


class RecentNewsDialog(QDialog):
    """저장된 최근 뉴스와 기록 삭제 결과를 모달 없이 표시한다."""

    def __init__(self, store: RecentNewsStore, parent: QWidget | None = None) -> None:
        """뉴스 목록과 키보드로 조작할 수 있는 버튼을 만든다."""
        super().__init__(parent)
        self._store = store
        self.setWindowTitle("최근 본 뉴스")
        self.setObjectName("recentNewsDialog")
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self.resize(*_DIALOG_SIZE)

        self._list = QListWidget(self)
        self._list.setObjectName("recentNewsList")
        self._list.setAccessibleName("최근 본 뉴스 목록")
        self._list.setWordWrap(True)
        self._list.currentRowChanged.connect(self._syncSelection)
        self._list.itemActivated.connect(self._openSelection)
        self._empty = QLabel("아직 표시한 뉴스가 없습니다.", self)
        self._empty.setObjectName("recentNewsEmpty")
        self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._error = QLabel(self)
        self._error.setObjectName("recentNewsError")
        self._error.setWordWrap(True)
        self._error.hide()

        footer = QFrame(self)
        footer.setObjectName("recentNewsFooter")
        self._clearButton = QPushButton("기록 지우기", footer)
        self._clearButton.setObjectName("clearRecentNews")
        self._clearButton.clicked.connect(self._clearHistory)
        self._openButton = QPushButton("원문 열기", footer)
        self._openButton.setObjectName("openRecentNews")
        self._openButton.clicked.connect(self._openSelection)
        closeButton = QPushButton("닫기", footer)
        closeButton.clicked.connect(self.reject)
        for button in (self._clearButton, self._openButton, closeButton):
            button.setAutoDefault(False)

        actions = QHBoxLayout(footer)
        actions.setContentsMargins(*_FOOTER_MARGINS)
        actions.setSpacing(_FOOTER_SPACING)
        actions.addWidget(self._clearButton)
        actions.addStretch(1)
        actions.addWidget(self._openButton)
        actions.addWidget(closeButton)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(*_DIALOG_MARGINS)
        layout.setSpacing(_DIALOG_SPACING)
        layout.addWidget(self._list, 1)
        layout.addWidget(self._empty, 1)
        layout.addWidget(self._error)
        layout.addWidget(footer)
        self.setStyleSheet(SETTINGS_STYLE + _DIALOG_STYLE)
        self.refreshEntries()
        self._list.setFocus(Qt.FocusReason.OtherFocusReason)

    def refreshEntries(self) -> None:
        """최근 기록을 읽고 남아 있는 기사라면 기존 선택을 유지한다."""
        selected = self._selectedEntry()
        entries = self._store.loadEntries()
        selectedRow = 0
        with QSignalBlocker(self._list):
            self._list.clear()
            for row, entry in enumerate(entries):
                title = " ".join(entry.title.split()) or "제목 없음"
                shownAt = entry.shown_at.astimezone().strftime("%Y.%m.%d %H:%M")
                source = " ".join((entry.source or "").split())
                metadata = " · ".join(text for text in (source, f"표시 {shownAt}") if text)
                item = QListWidgetItem(f"{title}\n{metadata}")
                # 도움말은 HTML을 해석하므로 기사 문자열을 이스케이프한다.
                item.setToolTip(f"<p>{escape(title)}<br>{escape(metadata)}</p>")
                item.setData(_ENTRY_ROLE, entry)
                self._list.addItem(item)
                if selected is not None and entry.id == selected.id:
                    selectedRow = row
            self._list.setCurrentRow(selectedRow if entries else -1)
        self._list.setVisible(bool(entries))
        self._empty.setVisible(not entries)
        self._clearButton.setEnabled(bool(entries))
        self._syncSelection()

    def _selectedEntry(self) -> RecentNewsEntry | None:
        item = self._list.currentItem()
        return None if item is None else item.data(_ENTRY_ROLE)

    @Slot()
    def _syncSelection(self) -> None:
        self._openButton.setEnabled(self._selectedEntry() is not None)
        self._error.hide()

    @Slot()
    def _openSelection(self) -> None:
        entry = self._selectedEntry()
        if entry is not None:
            self._error.setText("원문을 열 수 없습니다.")
            self._error.setVisible(not news_card.openArticle(entry.url))

    @Slot()
    def _clearHistory(self) -> None:
        buttons = QMessageBox.StandardButton
        confirmation = QMessageBox(
            QMessageBox.Icon.Warning,
            "최근 뉴스 기록 지우기",
            "최근 본 뉴스 기록을 모두 지울까요?",
            buttons.Yes | buttons.Cancel,
            self,
        )
        confirmation.button(buttons.Yes).setText("지우기")
        confirmation.button(buttons.Cancel).setText("취소")
        confirmation.setDefaultButton(buttons.Cancel)
        confirmation.setEscapeButton(buttons.Cancel)
        isConfirmed = confirmation.exec() == buttons.Yes.value
        confirmation.deleteLater()
        if not isConfirmed:
            return
        try:
            self._store.clearEntries()
        except OSError:
            self._error.setText("최근 뉴스 기록을 지우지 못했습니다. 다시 시도해 주세요.")
            self._error.show()
        else:
            self.refreshEntries()
