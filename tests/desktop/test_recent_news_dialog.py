"""최근 뉴스 창에서 원문을 열고 저장된 목록을 지우는 흐름을 검증한다."""

from collections.abc import Iterator
from datetime import UTC, datetime
from unittest.mock import Mock

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QListWidget, QMessageBox, QPushButton

from desktop.feed.recent_news import RecentNewsEntry, RecentNewsStore
from desktop.widgets import news_card
from desktop.widgets.recent_news_dialog import RecentNewsDialog

_SHOWN_AT = datetime(2026, 12, 7, 8, 30, tzinfo=UTC)
_FIRST = RecentNewsEntry(
    "1234567890123456",
    "<img src='https://example.com/preview.png'>",
    "테스트 <출처>",
    "https://example.com/first",
    _SHOWN_AT,
)
_SECOND = RecentNewsEntry(
    "abcdefabcdefabcd", "다음 기사", None, "https://example.com/second", _SHOWN_AT
)


@pytest.fixture
def historyStore() -> Mock:
    """사용자의 기록과 분리해 목록과 삭제 결과를 제어한다."""
    store = Mock(spec=RecentNewsStore)
    store.loadEntries.return_value = ()
    return store


@pytest.fixture
def recentDialog(qtApp: QApplication, historyStore: Mock) -> Iterator[RecentNewsDialog]:
    """Qt 창을 열고 검증한 뒤 닫는다."""
    dialog = RecentNewsDialog(historyStore)
    dialog.show()
    qtApp.processEvents()
    try:
        yield dialog
    finally:
        dialog.close()


def test_refresh_lists_plain_text_and_preserves_selection(
    recentDialog: RecentNewsDialog, historyStore: Mock
) -> None:
    """빈 목록을 알리고 갱신 때 제목·출처·로컬 시각과 선택을 유지한다."""
    articles = recentDialog.findChild(QListWidget, "recentNewsList")
    empty = recentDialog.findChild(QLabel, "recentNewsEmpty")
    openButton = recentDialog.findChild(QPushButton, "openRecentNews")
    clearButton = recentDialog.findChild(QPushButton, "clearRecentNews")
    assert not recentDialog.isModal()
    assert empty.isVisible() and not articles.isVisible()
    assert not openButton.isEnabled() and not clearButton.isEnabled()

    historyStore.loadEntries.return_value = (_FIRST, _SECOND)
    recentDialog.refreshEntries()
    assert not empty.isVisible() and articles.isVisible()
    assert openButton.isEnabled() and clearButton.isEnabled()
    shownAt = _SHOWN_AT.astimezone().strftime("%Y.%m.%d %H:%M")
    assert articles.item(0).text() == f"{_FIRST.title}\n{_FIRST.source} · 표시 {shownAt}"
    assert articles.item(1).text() == f"{_SECOND.title}\n표시 {shownAt}"
    tooltip = articles.item(0).toolTip()
    assert "&lt;img" in tooltip and "<img" not in tooltip

    articles.setCurrentRow(1)
    historyStore.loadEntries.return_value = (_SECOND, _FIRST)
    recentDialog.refreshEntries()
    assert articles.currentRow() == 0
    assert articles.currentItem().text().startswith(_SECOND.title)


def test_enter_opens_selected_article_and_reports_failure(
    recentDialog: RecentNewsDialog, historyStore: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """목록에서 선택한 원문을 Enter로 열고 실패를 같은 창에 표시한다."""
    historyStore.loadEntries.return_value = (_FIRST, _SECOND)
    recentDialog.refreshEntries()
    articles = recentDialog.findChild(QListWidget, "recentNewsList")
    error = recentDialog.findChild(QLabel, "recentNewsError")
    opener = Mock(side_effect=(False, True))
    monkeypatch.setattr(news_card, "openArticle", opener)
    QTest.keyClick(articles, Qt.Key.Key_Down)
    QTest.keyClick(articles, Qt.Key.Key_Return)
    opener.assert_called_once_with(_SECOND.url)
    assert error.isVisible() and "원문" in error.text()

    QTest.keyClick(articles, Qt.Key.Key_Return)
    assert opener.call_count == 2 and not error.isVisible()


@pytest.mark.parametrize("outcome", ("cancel", "cleared", "failed"))
def test_clear_requires_confirmation_and_reports_storage_failure(
    recentDialog: RecentNewsDialog,
    historyStore: Mock,
    monkeypatch: pytest.MonkeyPatch,
    outcome: str,
) -> None:
    """취소하면 기록을 유지하고 실패면 안내하며 성공하면 빈 목록을 보여 준다."""
    historyStore.loadEntries.return_value = (_FIRST,)
    recentDialog.refreshEntries()
    articles = recentDialog.findChild(QListWidget, "recentNewsList")
    empty = recentDialog.findChild(QLabel, "recentNewsEmpty")
    error = recentDialog.findChild(QLabel, "recentNewsError")
    clearButton = recentDialog.findChild(QPushButton, "clearRecentNews")

    def decide(dialog: QMessageBox) -> int:
        assert dialog.defaultButton().text() == "취소"
        buttons = QMessageBox.StandardButton
        return (buttons.Cancel if outcome == "cancel" else buttons.Yes).value

    def clearEntries() -> None:
        if outcome == "failed":
            raise OSError("테스트 저장 실패")
        historyStore.loadEntries.return_value = ()

    monkeypatch.setattr(QMessageBox, "exec", decide)
    historyStore.clearEntries.side_effect = clearEntries
    QTest.keyClick(clearButton, Qt.Key.Key_Space)

    if outcome == "cancel":
        historyStore.clearEntries.assert_not_called()
    else:
        historyStore.clearEntries.assert_called_once_with()
    assert articles.count() == (0 if outcome == "cleared" else 1)
    assert empty.isVisible() == (outcome == "cleared")
    assert error.isVisible() == (outcome == "failed")
