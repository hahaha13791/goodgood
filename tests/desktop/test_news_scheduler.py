"""뉴스 조회 간격과 창 상태에 따른 스케줄러 동작을 검증한다."""

import json
from collections.abc import Iterator
from dataclasses import dataclass, replace
from pathlib import Path

import pytest
from PySide6.QtCore import QAbstractAnimation, QObject, Signal
from PySide6.QtWidgets import QApplication

from desktop.animations.presentation import PRESENTATION_DURATION_MS
from desktop.feed import scheduler
from desktop.feed.api_client import ApiError, ApiFailure, HealthClient
from desktop.feed.scheduler import NewsScheduler
from desktop.main_window import MainWindow
from desktop.settings.settings_store import DEFAULT_SETTINGS
from shared.mock import MOCK_DIR, MOCK_SERVER_URL
from shared.schemas import NextItem

_MINUTE_MS = 60_000


class PendingNews(QObject):
    """테스트가 응답 시점을 제어할 수 있게 기사 조회를 보류한다."""

    completed = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.requests = 0
        self.cancellations = 0
        self.isPending = False

    def fetchNext(self) -> bool:
        self.requests += 1
        self.isPending = True
        return True

    def finish(self, result: NextItem | ApiFailure | None) -> None:
        assert self.isPending
        self.isPending = False
        self.completed.emit(result)

    def cancel(self) -> None:
        if self.isPending:
            self.cancellations += 1
            self.isPending = False


class PendingFrames(QObject):
    """프레임 준비가 끝나는 시점을 테스트가 제어한다."""

    completed = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.requests: list[str] = []
        self.cancellations = 0
        self.isPending = False

    def prepareFrames(self, framesUrl: str) -> bool:
        self.requests.append(framesUrl)
        self.isPending = True
        return True

    def finish(self, directory: Path) -> None:
        assert self.isPending
        self.isPending = False
        self.completed.emit(directory)

    def cancel(self) -> None:
        if self.isPending:
            self.cancellations += 1
            self.isPending = False


@dataclass
class RunningSchedule:
    """실제 창과 스케줄러, 제어할 수 있는 네트워크 경계를 묶는다."""

    window: MainWindow
    schedule: NewsScheduler
    news: PendingNews
    frames: PendingFrames
    article: NextItem
    directory: Path

    def showArticle(self) -> None:
        self.news.finish(self.article)
        assert self.frames.requests[-1] == self.article.frames_url
        self.frames.finish(self.directory)
        assert self.window.overlayWindow.isVisible()

    def saveOptions(self, *, intervalMin: int = 30, isEnabled: bool = True) -> None:
        self.window.showSettings()
        dialog = self.window._settingsDialog
        assert dialog is not None
        dialog.settingsRequested.emit(
            replace(
                self.window.appSettings,
                display_interval_minutes=intervalMin,
                display_enabled=isEnabled,
            )
        )

    def elapseInterval(self) -> None:
        timer = self.schedule._timer
        assert timer.isActive()
        # 단발 타이머는 timeout을 보내기 전에 비활성화된다.
        timer.stop()
        timer.timeout.emit()


@pytest.fixture
def runningSchedule(
    qtApp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[RunningSchedule]:
    """실제 목업 프레임과 임시 설정 경로로 독립된 스케줄러를 시작한다."""
    news = PendingNews()
    frames = PendingFrames()
    monkeypatch.setattr(scheduler, "NewsClient", lambda *args, **kwargs: news)
    monkeypatch.setattr(scheduler, "FrameCache", lambda *args, **kwargs: frames)
    monkeypatch.setattr(HealthClient, "checkHealth", lambda _client: None)
    window = MainWindow(configPath=tmp_path / "config.json")
    schedule = NewsScheduler(window, MOCK_SERVER_URL, cacheDir=tmp_path / "frames")
    items = json.loads((MOCK_DIR / "next_items.json").read_text(encoding="utf-8"))
    article = NextItem.model_validate(items[0])
    directory = MOCK_DIR / "frames" / Path(article.frames_url).name
    try:
        schedule.start()
        yield RunningSchedule(window, schedule, news, frames, article, directory)
    finally:
        schedule.stop()
        window.close()


def test_initial_request_and_default_interval_after_empty_result(
    runningSchedule: RunningSchedule,
) -> None:
    """첫 기사는 즉시 요청하고 204 뒤에는 기본 30분을 기다린다."""
    run = runningSchedule
    timer = run.schedule._timer
    assert run.news.requests == 1
    assert run.news.isPending and not timer.isActive()
    run.news.finish(None)
    assert not run.frames.requests and run.window.overlayWindow.isHidden()
    assert timer.isSingleShot() and timer.isActive()
    assert timer.interval() == DEFAULT_SETTINGS.display_interval_minutes * _MINUTE_MS


@pytest.mark.parametrize("intervalMin", (15, 60))
def test_saving_interval_updates_pending_wait(
    runningSchedule: RunningSchedule, intervalMin: int
) -> None:
    """설정 팝업에서 저장한 간격이 다음 요청부터 즉시 적용된다."""
    run = runningSchedule
    run.news.finish(None)
    run.saveOptions(intervalMin=intervalMin)
    assert run.window.appSettings.display_interval_minutes == intervalMin
    assert run.news.requests == 1
    assert run.schedule._timer.isActive()
    assert run.schedule._timer.interval() == intervalMin * _MINUTE_MS


def test_timer_does_not_duplicate_an_inflight_request_and_failure_is_retried(
    runningSchedule: RunningSchedule,
) -> None:
    """진행 중 타이머 신호를 무시하고 연결 실패 후 다음 조회가 가능하다."""
    run = runningSchedule
    run.schedule._timer.timeout.emit()
    assert run.news.requests == 1
    run.news.finish(ApiFailure(ApiError.CONNECTION))
    assert run.window.overlayWindow.isHidden() and not run.frames.requests
    run.elapseInterval()
    assert run.news.requests == 2 and run.news.isPending


def test_pause_invalidates_inflight_article_and_resume_fetches_again(
    runningSchedule: RunningSchedule,
) -> None:
    """일시정지에 걸친 기사 응답을 무시하고 재개하면 새로 요청한다."""
    run = runningSchedule
    run.window.pauseNewsDisplay()
    assert run.news.cancellations == 1
    run.news.completed.emit(run.article)
    run.schedule._timer.timeout.emit()
    assert run.news.requests == 1 and not run.frames.requests
    assert run.window.overlayWindow.isHidden()

    run.window.resumeNewsDisplay()
    assert run.news.requests == 2
    run.showArticle()


def test_disabling_display_invalidates_inflight_frames(
    runningSchedule: RunningSchedule,
) -> None:
    """표시를 끈 후 도착한 프레임은 설정을 다시 켜기 전에 적용되지 않는다."""
    run = runningSchedule
    run.news.finish(run.article)
    assert run.frames.isPending
    run.saveOptions(isEnabled=False)
    assert run.frames.cancellations == 1
    run.frames.completed.emit(run.directory)
    run.schedule._timer.timeout.emit()
    assert run.window.overlayWindow.isHidden() and run.news.requests == 1

    run.saveOptions()
    assert run.news.requests == 2
    run.showArticle()


def test_fullscreen_restores_current_article_without_starting_another_request(
    runningSchedule: RunningSchedule,
) -> None:
    """전체화면에서는 남은 노출을 보존하고 같은 표시가 끝난 뒤에만 다음을 예약한다."""
    run = runningSchedule
    run.showArticle()
    timeline = run.window._presentation._timeline
    timeline.setCurrentTime(PRESENTATION_DURATION_MS // 2)
    run.window.setFullscreen(True)
    assert run.window.overlayWindow.isHidden()
    assert timeline.state() == QAbstractAnimation.State.Paused
    assert not run.schedule._timer.isActive()

    run.window.setFullscreen(False)
    assert run.window.overlayWindow.isVisible() and run.news.requests == 1
    assert timeline.currentTime() == PRESENTATION_DURATION_MS // 2
    assert not run.schedule._timer.isActive()

    timeline.setCurrentTime(PRESENTATION_DURATION_MS)
    assert run.window.overlayWindow.isHidden()
    run.elapseInterval()
    assert run.news.requests == 2


def test_manual_hiding_during_fullscreen_cancels_restore_and_restarts_wait(
    runningSchedule: RunningSchedule,
) -> None:
    """사용자가 전체화면 중 숨긴 기사는 다시 표시되지 않는다."""
    run = runningSchedule
    run.showArticle()
    run.window.setFullscreen(True)
    run.window.hideOverlay()
    run.window.setFullscreen(False)
    assert run.window.overlayWindow.isHidden() and run.news.requests == 1
    assert run.window._presentation._timeline.state() == QAbstractAnimation.State.Stopped
    run.elapseInterval()
    assert run.news.requests == 2
