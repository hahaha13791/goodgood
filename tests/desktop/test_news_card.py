"""목업 기사 정보와 긴 텍스트가 카드에 표시되는지 확인한다."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from pydantic import TypeAdapter
from PySide6.QtCore import Qt
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication, QPushButton, QTextBrowser

from desktop.widgets.news_card import NewsCard
from shared.schemas import NextItem

MOCK_NEWS = Path(__file__).resolve().parents[2] / "shared" / "mock" / "next_items.json"


@pytest.fixture
def mockNews() -> list[NextItem]:
    """공통 목업에서 카드에 넣을 기사를 읽는다."""
    return TypeAdapter(list[NextItem]).validate_json(MOCK_NEWS.read_bytes())


@pytest.fixture
def newsCard(qtApp: QApplication) -> Iterator[NewsCard]:
    """독립 카드를 준비하고 테스트가 끝나면 닫는다."""
    card = NewsCard()
    card.resize(card.sizeHint())
    yield card
    card.close()


def test_news_card_displays_mock_article_without_activating(
    qtApp: QApplication, newsCard: NewsCard, mockNews: list[NextItem]
) -> None:
    """기사 내용이 표시되고 버튼을 눌렀을 때만 열기 신호가 발생한다."""
    article = mockNews[0]
    newsCard.setArticle(article)
    story = newsCard.findChild(QTextBrowser)
    button = newsCard.findChild(QPushButton)
    assert story is not None and button is not None
    assert story.toPlainText().splitlines() == [
        article.title,
        "예시일보 · 2026.11.24 08:00",
        article.summary,
    ]

    requested = QSignalSpy(newsCard.openRequested)
    newsCard.show()
    qtApp.processEvents()
    assert newsCard.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus
    assert newsCard.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    assert not newsCard.testAttribute(Qt.WidgetAttribute.WA_QuitOnClose)
    assert newsCard.grab().toImage().pixelColor(4, newsCard.height() // 2).alpha() == 255
    assert requested.count() == 0
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    assert requested.count() == 1


def test_news_card_omits_missing_or_invalid_metadata(
    newsCard: NewsCard, mockNews: list[NextItem]
) -> None:
    """다른 기사로 바꿀 때 없거나 잘못된 정보 자리에 이전 값이 남지 않는다."""
    article = next(item for item in mockNews if item.source is None and item.published_at is None)
    newsCard.setArticle(mockNews[0])
    newsCard.setArticle(article.model_copy(update={"published_at": "잘못된 시각", "summary": ""}))
    story = newsCard.findChild(QTextBrowser)
    assert story is not None
    assert story.toPlainText() == article.title


def test_long_plain_article_scrolls_with_action_in_card_bounds(
    qtApp: QApplication, newsCard: NewsCard, mockNews: list[NextItem]
) -> None:
    """긴 글은 스크롤할 수 있고 기사에 포함된 마크업은 일반 글자로 표시한다."""
    title = "<b>" + "a" * 240 + "</b>"
    summary = "긴 기사 요약입니다. " * 100
    newsCard.setArticle(mockNews[0].model_copy(update={"title": title, "summary": summary}))
    newsCard.resize(250, 170)
    newsCard.show()
    qtApp.processEvents()
    story = newsCard.findChild(QTextBrowser)
    button = newsCard.findChild(QPushButton)
    assert story is not None and button is not None
    assert story.toPlainText().splitlines()[0] == title
    assert story.toPlainText().splitlines()[-1] == summary.strip()
    assert story.verticalScrollBar().maximum() > 0
    assert story.horizontalScrollBar().maximum() == 0
    assert newsCard.rect().contains(button.geometry())
