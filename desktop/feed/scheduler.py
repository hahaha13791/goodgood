"""설정과 오버레이 상태에 맞춰 뉴스 조회와 표시를 이어 준다."""

import logging
from enum import Enum, auto
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Slot

from desktop.feed.api_client import NEWS_TIMEOUT_MS, ApiFailure, EventClient, NewsClient, NextResult
from desktop.feed.frame_cache import FRAME_TIMEOUT_MS, FrameCache, FrameFailure
from desktop.main_window import MainWindow
from desktop.settings.settings_store import CONFIG_PATH
from shared.config import SERVER_URL
from shared.schemas import EventIn, NextItem

_LOGGER = logging.getLogger(__name__)
_MINUTE_MS = 60_000
_FRAME_CACHE_DIR = CONFIG_PATH.parent / "frames"


class _Phase(Enum):
    WAITING = auto()
    FETCHING = auto()
    PREPARING = auto()
    PRESENTING = auto()


class NewsScheduler(QObject):
    """한 건씩 조회, 다운로드, 표시한 뒤 다음 조회를 예약한다."""

    def __init__(
        self,
        window: MainWindow,
        baseUrl: str = SERVER_URL,
        *,
        cacheDir: Path = _FRAME_CACHE_DIR,
        timeoutMs: int | None = None,
    ) -> None:
        """기사 조회와 프레임 준비 및 오버레이 제어를 연결한다."""
        super().__init__(window)
        self._window = window
        self._client = NewsClient(
            baseUrl, self, timeoutMs=NEWS_TIMEOUT_MS if timeoutMs is None else timeoutMs
        )
        self._cache = FrameCache(
            baseUrl, cacheDir, self, timeoutMs=FRAME_TIMEOUT_MS if timeoutMs is None else timeoutMs
        )
        self._events = EventClient(
            baseUrl, self, timeoutMs=NEWS_TIMEOUT_MS if timeoutMs is None else timeoutMs
        )
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._requestNext)
        self._client.completed.connect(self._nextCompleted)
        self._cache.completed.connect(self._framesCompleted)
        self._events.completed.connect(self._eventCompleted)
        window.overlayControlsChanged.connect(self._syncControls)
        window.newsDisplayEnded.connect(self._displayEnded)
        window.newsArticleOpened.connect(self._articleOpened)

        self._isRunning = False
        self._phase = _Phase.WAITING
        self._pendingArticle: NextItem | None = None
        self._hasOpenedArticle = False
        self._remainingMs = 0
        self._intervalMs = window.appSettings.display_interval_minutes * _MINUTE_MS

    def start(self) -> None:
        """표시할 수 있는 상태라면 첫 조회를 시작한다."""
        if not self._isRunning:
            self._isRunning = True
            self._syncControls()

    @Slot()
    def stop(self) -> None:
        """조회 예약과 진행 중인 작업을 중단한다."""
        if not self._isRunning:
            return
        self._isRunning = False
        self._timer.stop()
        self._remainingMs = 0
        if self._phase is _Phase.PRESENTING:
            self._window.hideOverlay()
        self._cancelRequests()
        self._events.cancel()

    @Slot()
    def _syncControls(self) -> None:
        if not self._isRunning:
            return
        intervalMs = self._window.appSettings.display_interval_minutes * _MINUTE_MS
        if intervalMs != self._intervalMs:
            self._intervalMs = intervalMs
            if self._timer.isActive() or self._remainingMs:
                self._timer.stop()
                self._remainingMs = intervalMs

        if not self._window.canRequestNews():
            if self._timer.isActive():
                self._remainingMs = max(0, self._timer.remainingTime())
                self._timer.stop()
            if self._phase in (_Phase.FETCHING, _Phase.PREPARING):
                self._cancelRequests()
            return

        if self._phase is _Phase.WAITING and not self._timer.isActive():
            if self._remainingMs:
                self._timer.start(self._remainingMs)
            else:
                self._requestNext()

    def _cancelRequests(self) -> None:
        self._phase = _Phase.WAITING
        self._pendingArticle = None
        self._client.cancel()
        self._cache.cancel()

    @Slot()
    def _requestNext(self) -> None:
        if (
            not self._isRunning
            or self._phase is not _Phase.WAITING
            or not self._window.canRequestNews()
        ):
            return
        self._timer.stop()
        self._remainingMs = 0
        self._phase = _Phase.FETCHING
        self._client.fetchNext()

    @Slot(object)
    def _nextCompleted(self, result: NextResult) -> None:
        if self._phase is not _Phase.FETCHING:
            return
        if isinstance(result, NextItem):
            self._pendingArticle = result
            self._phase = _Phase.PREPARING
            self._cache.prepareFrames(result.frames_url)
        else:
            if isinstance(result, ApiFailure):
                _LOGGER.warning("다음 기사 조회에 실패했습니다. %s", result)
            self._scheduleNext()

    @Slot(object)
    def _framesCompleted(self, result: Path | FrameFailure) -> None:
        if self._phase is not _Phase.PREPARING:
            return
        article, self._pendingArticle = self._pendingArticle, None
        assert article is not None
        if isinstance(result, Path):
            self._phase = _Phase.PRESENTING
            self._hasOpenedArticle = False
            if self._window.showNewsArticle(result, article):
                return
        else:
            _LOGGER.warning("뉴스 프레임을 준비하지 못했습니다. %s", result)
        self._scheduleNext()

    @Slot(object, bool)
    def _displayEnded(self, article: NextItem, isComplete: bool) -> None:
        if self._isRunning and self._phase is _Phase.PRESENTING:
            if isComplete and not self._hasOpenedArticle:
                self._events.sendEvent(EventIn(id=article.id, event="shown"))
            self._scheduleNext()

    @Slot(object)
    def _articleOpened(self, article: NextItem) -> None:
        if self._phase is _Phase.PRESENTING and not self._hasOpenedArticle:
            self._hasOpenedArticle = True
            self._events.sendEvent(EventIn(id=article.id, event="opened"))

    @Slot(object, object)
    def _eventCompleted(self, event: EventIn, failure: ApiFailure | None) -> None:
        if failure is not None:
            _LOGGER.warning("뉴스 %s 이벤트를 보내지 못했습니다. %s", event.event, failure)

    def _scheduleNext(self) -> None:
        self._phase = _Phase.WAITING
        self._remainingMs = self._intervalMs
        self._syncControls()
