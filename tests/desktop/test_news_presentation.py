"""호버에 따른 이동과 표시 시간의 변화 및 기존 숨김 동작을 검증한다."""

import json
import logging
from collections.abc import Callable
from pathlib import Path
from shutil import copytree

import pytest
from PySide6.QtCore import QAbstractAnimation, QEvent, QVariantAnimation
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QTextBrowser

from desktop import main_window
from desktop.animations.flipbook import FlipbookPlayer
from desktop.animations.presentation import DISPLAY_DURATION_MS
from desktop.main_window import MainWindow
from desktop.overlay_window import OverlayWindow
from desktop.widgets.news_hover import NewsHover
from shared.schemas import NextItem

_MOCK_DIR = Path(__file__).resolve().parents[2] / "shared" / "mock"


@pytest.fixture
def animatedNews(mainWindow: MainWindow) -> MainWindow:
    """실제 목업 프레임과 기사가 연결된 오버레이를 표시한다."""
    mockItems = json.loads((_MOCK_DIR / "next_items.json").read_text(encoding="utf-8"))
    article = NextItem.model_validate(mockItems[0])
    assert mainWindow.updateNewsFrames(_MOCK_DIR / "frames" / article.id, article)
    mainWindow.showOverlay()
    return mainWindow


def test_hover_pauses_motion_and_resumes_remaining_display_time(
    animatedNews: MainWindow, hoverOverlay: Callable[[OverlayWindow], None]
) -> None:
    """카드 위에서도 이동 시간이 멈추고 벗어나면 같은 지점에서 이어진다."""
    overlay = animatedNews.overlayWindow
    card = animatedNews.newsCard
    timeline = animatedNews.findChild(QVariantAnimation)
    player = animatedNews.findChild(FlipbookPlayer)
    hover = animatedNews.findChild(NewsHover)
    assert timeline is not None and player is not None and hover is not None
    changes = QSignalSpy(hover.hoverChanged)
    timeline.setCurrentTime(DISPLAY_DURATION_MS - 60)
    hoverOverlay(overlay)
    pausedTime = timeline.currentTime()
    pausedPosition = overlay.pos()
    assert card.isVisible() and player.isPlaying()
    assert timeline.state() == QAbstractAnimation.State.Paused

    QApplication.sendEvent(overlay, QEvent(QEvent.Type.Leave))
    QApplication.sendEvent(card, QEvent(QEvent.Type.Enter))
    frames = QSignalSpy(player.frameChanged)
    assert frames.wait(1000)
    assert card.isVisible() and changes.count() == 1
    assert overlay.pos() == pausedPosition and timeline.currentTime() == pausedTime

    QApplication.sendEvent(card, QEvent(QEvent.Type.Leave))
    assert changes.wait(1000)
    assert not card.isVisible() and overlay.isVisible()
    assert timeline.state() == QAbstractAnimation.State.Running
    assert timeline.currentTime() == pausedTime
    timeline.setCurrentTime(timeline.duration())
    assert overlay.isHidden() and card.isHidden()


@pytest.mark.parametrize("reason", ("fullscreen", "manual", "close"))
def test_hiding_while_hovered_also_closes_card(
    animatedNews: MainWindow, reason: str, hoverOverlay: Callable[[OverlayWindow], None]
) -> None:
    """숨김과 종료에서 카드와 플립북이 남지 않는다."""
    overlay = animatedNews.overlayWindow
    card = animatedNews.newsCard
    timeline = animatedNews.findChild(QVariantAnimation)
    player = animatedNews.findChild(FlipbookPlayer)
    assert timeline is not None and player is not None
    hoverOverlay(overlay)
    assert card.isVisible()

    if reason == "fullscreen":
        animatedNews.setFullscreen(True)
        assert timeline.state() == QAbstractAnimation.State.Paused
    elif reason == "manual":
        animatedNews.hideOverlay()
        assert timeline.state() == QAbstractAnimation.State.Stopped
    else:
        assert animatedNews.close()
        assert timeline.state() == QAbstractAnimation.State.Stopped
    assert overlay.isHidden() and card.isHidden() and not player.isPlaying()

    if reason == "fullscreen":
        animatedNews.setFullscreen(False)
        assert overlay.isVisible() and card.isHidden() and player.isPlaying()


def test_open_button_uses_current_article_and_reports_failure(
    animatedNews: MainWindow,
    monkeypatch: pytest.MonkeyPatch,
    hoverOverlay: Callable[[OverlayWindow], None],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """원문 열기에 실패하면 카드에 안내하고 기사 ID를 기록한다."""
    openedUrls: list[str] = []

    def openArticle(url: str) -> bool:
        openedUrls.append(url)
        return len(openedUrls) > 1

    monkeypatch.setattr(main_window, "openArticle", openArticle)
    hoverOverlay(animatedNews.overlayWindow)
    card = animatedNews.newsCard
    button = card.findChild(QPushButton)
    errorLabel = card.findChild(QLabel)
    assert card.isVisible() and button is not None and errorLabel is not None
    assert errorLabel.isHidden() and not openedUrls
    with caplog.at_level(logging.WARNING, logger=main_window.__name__):
        button.click()
        assert errorLabel.isVisible()
        button.click()
        assert errorLabel.isHidden()
    assert openedUrls == ["https://example.com/news/1000"] * 2
    (warning,) = (record for record in caplog.records if record.name == main_window.__name__)
    article = animatedNews._article
    assert article is not None and article.id in warning.getMessage()
    assert article.url not in warning.getMessage()


def test_downloaded_frames_and_card_switch_as_one_article(
    animatedNews: MainWindow,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    hoverOverlay: Callable[[OverlayWindow], None],
) -> None:
    """실패한 응답은 기존 표시를 보존하고 같은 프레임도 새 기사 내용을 사용한다."""
    window = animatedNews
    items = json.loads((_MOCK_DIR / "next_items.json").read_text(encoding="utf-8"))
    first, second = (NextItem.model_validate(item) for item in items[:2])
    second = second.model_copy(update={"frames_url": first.frames_url})
    cacheDirectory = copytree(_MOCK_DIR / "frames" / first.id, tmp_path / "downloaded")
    openedUrls: list[str] = []

    def openArticle(url: str) -> bool:
        openedUrls.append(url)
        return True

    monkeypatch.setattr(main_window, "openArticle", openArticle)
    card = window.newsCard
    content = card.findChild(QTextBrowser)
    button = card.findChild(QPushButton)
    assert content is not None and button is not None
    hoverOverlay(window.overlayWindow)
    assert card.isVisible() and first.title in content.toPlainText()
    assert not window.showNewsArticle(tmp_path / "incomplete", second)
    assert card.isVisible() and first.title in content.toPlainText()
    button.click()

    assert window.showNewsArticle(cacheDirectory, second)
    assert window.overlayWindow.isVisible() and card.isHidden()
    hoverOverlay(window.overlayWindow)
    assert card.isVisible() and second.title in content.toPlainText()
    assert second.summary in content.toPlainText()
    button.click()
    assert openedUrls == [first.url, second.url]
