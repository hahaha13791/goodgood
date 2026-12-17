"""뉴스 조회 간격과 창 상태에 따른 스케줄러 동작을 검증한다."""

import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path

import pytest
from PySide6.QtCore import QAbstractAnimation, QObject, Signal
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QApplication, QPushButton

from desktop import main_window
from desktop.animations.presentation import PRESENTATION_DURATION_MS
from desktop.feed import scheduler
from desktop.feed.api_client import ApiError, ApiFailure, HealthClient
from desktop.feed.frame_cache import FrameError, FrameFailure
from desktop.feed.recent_news import RecentNewsStore
from desktop.feed.scheduler import ManualRequestOutcome, NewsScheduler
from desktop.main_window import MainWindow
from desktop.overlay_window import OverlayWindow
from desktop.settings.settings_store import DEFAULT_SETTINGS, AppSettings
from desktop.system.do_not_disturb import ForegroundState
from shared.mock import MOCK_DIR, MOCK_SERVER_URL
from shared.schemas import EventIn, NextItem

_MINUTE_MS = 60_000
_BLOCKED_APP_PATH = r"c:\apps\editor.exe"
_ALLOWED_APP_PATH = r"c:\apps\viewer.exe"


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

    def finish(self, result: Path | FrameFailure) -> None:
        assert self.isPending
        self.isPending = False
        self.completed.emit(result)

    def cancel(self) -> None:
        if self.isPending:
            self.cancellations += 1
            self.isPending = False


class RecordedEvents(QObject):
    """스케줄러가 보낼 이벤트를 기록하고 응답을 제어한다."""

    completed = Signal(object, object)

    def __init__(self) -> None:
        super().__init__()
        self.events: list[EventIn] = []

    def sendEvent(self, event: EventIn) -> None:
        self.events.append(event)

    def cancel(self) -> None:
        pass


@dataclass
class RunningSchedule:
    """실제 창과 스케줄러, 제어할 수 있는 네트워크 경계를 묶는다."""

    window: MainWindow
    schedule: NewsScheduler
    news: PendingNews
    frames: PendingFrames
    events: RecordedEvents
    article: NextItem
    directory: Path
    recentNews: RecentNewsStore

    def showArticle(self) -> None:
        self.news.finish(self.article)
        assert self.frames.requests[-1] == self.article.frames_url
        self.frames.finish(self.directory)
        assert self.window.overlayWindow.isVisible()

    def saveOptions(self, *, intervalMin: int = 30, isEnabled: bool = True) -> None:
        self.saveSettings(
            replace(
                self.window.appSettings,
                display_interval_minutes=intervalMin,
                display_enabled=isEnabled,
            )
        )

    def saveSettings(self, settings: AppSettings) -> None:
        self.window.showSettings()
        dialog = self.window._settingsDialog
        assert dialog is not None
        dialog.settingsRequested.emit(settings)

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
    events = RecordedEvents()
    monkeypatch.setattr(scheduler, "NewsClient", lambda *args, **kwargs: news)
    monkeypatch.setattr(scheduler, "FrameCache", lambda *args, **kwargs: frames)
    monkeypatch.setattr(scheduler, "EventClient", lambda *args, **kwargs: events)
    monkeypatch.setattr(HealthClient, "checkHealth", lambda _client: None)
    recentNews = RecentNewsStore(tmp_path / "recent_news.json")
    window = MainWindow(configPath=tmp_path / "config.json", recentNews=recentNews)
    schedule = NewsScheduler(window, MOCK_SERVER_URL, cacheDir=tmp_path / "frames")
    items = json.loads((MOCK_DIR / "next_items.json").read_text(encoding="utf-8"))
    article = NextItem.model_validate(items[0])
    directory = MOCK_DIR / "frames" / Path(article.frames_url).name
    try:
        schedule.start()
        yield RunningSchedule(
            window, schedule, news, frames, events, article, directory, recentNews
        )
    finally:
        schedule.stop()
        window.close()


@pytest.fixture
def appRuleSchedule(runningSchedule: RunningSchedule) -> RunningSchedule:
    run = runningSchedule
    run.saveSettings(
        replace(run.window.appSettings, app_display_rules=((_BLOCKED_APP_PATH, "hide"),))
    )
    return run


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


def test_request_now_starts_only_one_request_before_the_wait_ends(
    runningSchedule: RunningSchedule,
) -> None:
    """대기 중에만 다음 조회를 앞당기고 조회·다운로드·표시 동안 추가 요청은 무시한다."""
    run = runningSchedule
    availability = QSignalSpy(run.schedule.requestAvailabilityChanged)
    notices = QSignalSpy(run.schedule.manualRequestFinishedWithoutDisplay)
    run.schedule.requestNow()
    assert run.news.requests == 1

    run.news.finish(None)
    assert run.schedule.canRequestNow() and run.schedule._timer.isActive()
    assert availability.count() == 1

    run.schedule.requestNow()
    run.schedule.requestNow()
    run.schedule._timer.timeout.emit()
    assert run.news.requests == 2 and run.news.isPending
    assert not run.schedule.canRequestNow() and not run.schedule._timer.isActive()
    assert availability.count() == 2

    run.news.finish(run.article)
    run.schedule.requestNow()
    assert run.frames.isPending and run.frames.requests == [run.article.frames_url]
    assert not run.recentNews.loadEntries()
    run.frames.finish(run.directory)
    run.schedule.requestNow()
    assert run.news.requests == 2 and run.window.overlayWindow.isVisible()
    assert not run.schedule.canRequestNow()
    assert [entry.id for entry in run.recentNews.loadEntries()] == [run.article.id]
    assert not run.events.events

    run.window._presentation._timeline.setCurrentTime(PRESENTATION_DURATION_MS)
    assert run.events.events == [EventIn(id=run.article.id, event="shown")]
    assert run.schedule._timer.isActive() and run.schedule.canRequestNow()
    assert availability.count() == 3
    assert notices.count() == 0


@pytest.mark.parametrize(
    ("restrict", "restore"),
    (
        pytest.param(
            lambda run: run.saveOptions(isEnabled=False),
            lambda run: run.saveOptions(),
            id="display-off",
        ),
        pytest.param(
            lambda run: run.window.pauseNewsDisplay(),
            lambda run: run.window.resumeNewsDisplay(),
            id="paused",
        ),
        pytest.param(
            lambda run: run.window.setFullscreen(True),
            lambda run: run.window.setFullscreen(False),
            id="fullscreen",
        ),
        pytest.param(
            lambda run: run.window.setForegroundState(ForegroundState(isInputIdle=True)),
            lambda run: run.window.setForegroundState(ForegroundState()),
            id="input-idle",
        ),
        pytest.param(
            lambda run: run.window.setForegroundState(
                ForegroundState(executablePath=_BLOCKED_APP_PATH)
            ),
            lambda run: run.window.setForegroundState(
                ForegroundState(executablePath=_ALLOWED_APP_PATH)
            ),
            id="blocked-app",
        ),
    ),
)
def test_request_now_preserves_wait_when_display_is_restricted(
    appRuleSchedule: RunningSchedule,
    restrict: Callable[[RunningSchedule], None],
    restore: Callable[[RunningSchedule], None],
) -> None:
    """표시 제한 중 요청을 무시하고 제한이 풀리면 기존 대기를 이어간다."""
    run = appRuleSchedule
    run.news.finish(None)
    assert run.schedule.canRequestNow()

    restrict(run)
    assert not run.schedule.canRequestNow()
    run.schedule.requestNow()
    assert run.news.requests == 1 and not run.schedule._timer.isActive()

    restore(run)
    assert run.news.requests == 1 and run.schedule._timer.isActive()
    assert run.schedule.canRequestNow()
    run.schedule.requestNow()
    assert run.news.requests == 2


def test_request_now_does_not_replace_a_separately_shown_overlay(
    runningSchedule: RunningSchedule, overlayImagePath: Path
) -> None:
    """스케줄러가 대기 중이어도 다른 경로로 이미 표시한 오버레이를 바꾸지 않는다."""
    run = runningSchedule
    run.news.finish(None)
    availability = QSignalSpy(run.schedule.requestAvailabilityChanged)
    assert run.window.updateNewsImage(overlayImagePath)
    run.window.showOverlay()
    assert run.window.overlayWindow.isVisible() and not run.schedule.canRequestNow()
    run.schedule.requestNow()
    assert run.news.requests == 1 and run.schedule._timer.isActive()
    assert availability.count() == 1

    run.window.hideOverlay()
    assert run.schedule.canRequestNow() and availability.count() == 2
    run.schedule.stop()
    assert not run.schedule.canRequestNow() and availability.count() == 3
    run.schedule.requestNow()
    assert run.news.requests == 1


@pytest.mark.parametrize("isManual", (False, True), ids=("automatic", "manual"))
@pytest.mark.parametrize(
    ("outcome", "expectedOutcome"),
    (
        ("empty", ManualRequestOutcome.NO_NEWS),
        ("request-failed", ManualRequestOutcome.REQUEST_FAILED),
        ("frames-failed", ManualRequestOutcome.IMAGE_UNAVAILABLE),
        ("frames-missing", ManualRequestOutcome.IMAGE_UNAVAILABLE),
    ),
)
def test_unshown_news_reschedules_and_only_manual_requests_notify(
    runningSchedule: RunningSchedule,
    isManual: bool,
    outcome: str,
    expectedOutcome: ManualRequestOutcome,
) -> None:
    """기사 없음과 조회·준비 실패 뒤 예약을 살리고 수동 조회에만 이유를 알린다."""
    run = runningSchedule
    timer = run.schedule._timer
    notices: list[tuple[ManualRequestOutcome, bool]] = []
    run.schedule.manualRequestFinishedWithoutDisplay.connect(
        lambda reason: notices.append((reason, timer.isActive()))
    )
    if isManual:
        run.news.finish(None)
        run.schedule.requestNow()

    if outcome == "empty":
        run.news.finish(None)
    elif outcome == "request-failed":
        run.news.finish(ApiFailure(ApiError.HTTP, 503))
    else:
        run.news.finish(run.article)
        if outcome == "frames-failed":
            run.frames.finish(FrameFailure(FrameError.HTTP, 503))
        else:
            run.frames.finish(run.directory / "missing")

    assert notices == ([(expectedOutcome, True)] if isManual else [])
    assert run.window.overlayWindow.isHidden() and not run.events.events
    assert not run.recentNews.loadEntries()
    assert timer.isActive()
    assert timer.interval() == DEFAULT_SETTINGS.display_interval_minutes * _MINUTE_MS
    requestCount = run.news.requests
    run.elapseInterval()
    assert run.news.requests == requestCount + 1 and run.news.isPending
    run.news.finish(None)
    assert notices == ([(expectedOutcome, True)] if isManual else [])


@pytest.mark.parametrize("isPreparing", (False, True), ids=("news", "frames"))
def test_cancelled_manual_request_does_not_notify_on_late_failure(
    runningSchedule: RunningSchedule, isPreparing: bool
) -> None:
    """제한으로 취소한 수동 조회의 늦은 실패를 무시하고 다음 자동 조회도 조용히 처리한다."""
    run = runningSchedule
    run.news.finish(None)
    run.schedule.requestNow()
    if isPreparing:
        run.news.finish(run.article)
    notices = QSignalSpy(run.schedule.manualRequestFinishedWithoutDisplay)

    run.window.pauseNewsDisplay()
    run.news.completed.emit(ApiFailure(ApiError.HTTP, 503))
    run.frames.completed.emit(FrameFailure(FrameError.HTTP, 503))
    assert notices.count() == 0 and not run.schedule._timer.isActive()

    run.window.resumeNewsDisplay()
    assert run.news.requests == 3 and run.news.isPending
    run.news.finish(None)
    assert notices.count() == 0 and run.schedule._timer.isActive()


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


@pytest.mark.parametrize("isPreparing", (False, True), ids=("news", "frames"))
def test_input_idle_cancels_pending_work_and_retries_only_when_allowed(
    runningSchedule: RunningSchedule, isPreparing: bool
) -> None:
    """자리 비움 중 취소한 응답은 무시하고 모든 표시 제한이 풀린 뒤 다시 조회한다."""
    run = runningSchedule
    if isPreparing:
        run.news.finish(run.article)

    run.window.setForegroundState(ForegroundState(isInputIdle=True))
    assert run.news.cancellations == (0 if isPreparing else 1)
    assert run.frames.cancellations == (1 if isPreparing else 0)
    run.news.completed.emit(run.article)
    run.frames.completed.emit(run.directory)
    run.schedule._timer.timeout.emit()
    run.schedule.requestNow()
    assert run.news.requests == 1 and not run.news.isPending
    assert not run.frames.isPending and not run.schedule._timer.isActive()
    assert run.window.overlayWindow.isHidden() and not run.events.events

    run.window.setForegroundState(ForegroundState(isFullscreen=True))
    assert run.news.requests == 1 and not run.schedule.canRequestNow()
    run.window.setForegroundState(ForegroundState())
    assert run.news.requests == 2 and run.news.isPending
    run.showArticle()


@pytest.mark.parametrize("isPreparing", (False, True), ids=("news", "frames"))
def test_stop_cancels_pending_work_and_ignores_late_results(
    runningSchedule: RunningSchedule, isPreparing: bool
) -> None:
    """종료 도중 기사나 프레임 응답을 받아도 표시와 조회를 재개하지 않는다."""
    run = runningSchedule
    if isPreparing:
        run.news.finish(run.article)
    assert run.news.isPending is not isPreparing
    assert run.frames.isPending is isPreparing

    run.schedule.stop()
    run.news.completed.emit(run.article)
    run.frames.completed.emit(run.directory)
    run.schedule._timer.timeout.emit()

    assert not run.news.isPending and not run.frames.isPending
    assert run.news.requests == 1
    assert run.frames.requests == ([run.article.frames_url] if isPreparing else [])
    assert not run.schedule._timer.isActive()
    assert run.window.overlayWindow.isHidden() and run.window.newsCard.isHidden()
    assert not run.events.events


def test_fullscreen_restores_current_article_without_starting_another_request(
    runningSchedule: RunningSchedule,
) -> None:
    """전체화면에서는 남은 노출을 보존하고 같은 표시가 끝난 뒤에만 다음을 예약한다."""
    run = runningSchedule
    changes = QSignalSpy(run.window.recentNewsChanged)
    run.showArticle()
    entries = run.recentNews.loadEntries()
    assert [entry.id for entry in entries] == [run.article.id]
    assert changes.count() == 1
    timeline = run.window._presentation._timeline
    timeline.setCurrentTime(PRESENTATION_DURATION_MS // 2)
    run.window.setFullscreen(True)
    assert run.window.overlayWindow.isHidden()
    assert timeline.state() == QAbstractAnimation.State.Paused
    assert not run.schedule._timer.isActive()

    run.window.setFullscreen(False)
    assert run.window.overlayWindow.isVisible() and run.news.requests == 1
    assert run.recentNews.loadEntries() == entries
    assert changes.count() == 1
    assert timeline.currentTime() == PRESENTATION_DURATION_MS // 2
    assert not run.schedule._timer.isActive()

    timeline.setCurrentTime(PRESENTATION_DURATION_MS)
    assert run.window.overlayWindow.isHidden()
    run.elapseInterval()
    assert run.news.requests == 2


@pytest.mark.parametrize("isPreparing", (False, True), ids=("news", "frames"))
def test_switching_to_blocked_app_cancels_pending_work(
    appRuleSchedule: RunningSchedule, isPreparing: bool
) -> None:
    """차단 앱에서 진행 중 요청을 취소하고 늦은 완료가 새 표시를 만들지 않는다."""
    run = appRuleSchedule
    if isPreparing:
        run.news.finish(run.article)

    run.window.setForegroundState(ForegroundState(executablePath=_BLOCKED_APP_PATH))
    assert run.news.cancellations == (0 if isPreparing else 1)
    assert run.frames.cancellations == (1 if isPreparing else 0)
    run.news.completed.emit(run.article)
    run.frames.completed.emit(run.directory)
    assert run.window.overlayWindow.isHidden() and run.window.newsCard.isHidden()
    assert run.news.requests == 1 and not run.events.events

    run.window.setForegroundState(ForegroundState(executablePath=_ALLOWED_APP_PATH))
    assert run.news.requests == 2 and run.news.isPending


def test_overlapping_app_and_fullscreen_restrictions_restore_only_after_both_clear(
    appRuleSchedule: RunningSchedule,
    hoverOverlay: Callable[[OverlayWindow], None],
) -> None:
    """차단 원인이 바뀌어도 남은 노출과 복구 후보를 보존한다."""
    run = appRuleSchedule
    window = run.window
    run.showArticle()
    timeline = window._presentation._timeline
    timeline.setCurrentTime(PRESENTATION_DURATION_MS // 2)
    hoverOverlay(window.overlayWindow)
    assert window.newsCard.isVisible()

    window.setForegroundState(ForegroundState(executablePath=_BLOCKED_APP_PATH))
    assert window.overlayWindow.isHidden() and window.newsCard.isHidden()
    assert timeline.state() == QAbstractAnimation.State.Paused
    assert not window.canRequestNews() and not run.events.events

    window.setForegroundState(ForegroundState(isFullscreen=True, executablePath=_ALLOWED_APP_PATH))
    assert window.overlayWindow.isHidden() and window.canHideOverlay()
    window.setForegroundState(ForegroundState(isOwnWindow=True))
    assert window.overlayWindow.isHidden() and window.canHideOverlay()
    window.setForegroundState(ForegroundState(executablePath=_BLOCKED_APP_PATH))
    assert window.overlayWindow.isHidden() and window.canHideOverlay()

    window.pauseNewsDisplay()
    window.setForegroundState(ForegroundState(executablePath=_ALLOWED_APP_PATH))
    assert window.overlayWindow.isVisible() and not window.canRequestNews()
    assert timeline.currentTime() == PRESENTATION_DURATION_MS // 2
    assert run.news.requests == 1 and not run.events.events

    timeline.setCurrentTime(PRESENTATION_DURATION_MS)
    assert run.events.events == [EventIn(id=run.article.id, event="shown")]


@pytest.mark.parametrize(
    "restriction",
    (
        pytest.param(ForegroundState(isFullscreen=True), id="fullscreen"),
        pytest.param(ForegroundState(executablePath=_BLOCKED_APP_PATH), id="blocked-app"),
    ),
)
def test_input_idle_restores_the_same_article_only_after_all_restrictions_clear(
    appRuleSchedule: RunningSchedule,
    hoverOverlay: Callable[[OverlayWindow], None],
    restriction: ForegroundState,
) -> None:
    """자리 비움 중 노출을 멈추고 다른 제한까지 해제한 뒤 같은 기사를 이어서 표시한다."""
    run = appRuleSchedule
    window = run.window
    run.showArticle()
    timeline = window._presentation._timeline
    timeline.setCurrentTime(PRESENTATION_DURATION_MS // 2)
    hoverOverlay(window.overlayWindow)
    assert window.newsCard.isVisible()

    window.setForegroundState(ForegroundState(isInputIdle=True))
    assert window.overlayWindow.isHidden() and window.newsCard.isHidden()
    assert timeline.state() == QAbstractAnimation.State.Paused
    assert not run.schedule._timer.isActive() and not run.events.events

    combined = replace(restriction, isInputIdle=True)
    window.setForegroundState(combined)
    window.setForegroundState(ForegroundState(isInputIdle=True))
    assert window.overlayWindow.isHidden() and not window.canRequestNews()
    window.setForegroundState(combined)
    window.setForegroundState(restriction)
    assert window.overlayWindow.isHidden() and not window.canRequestNews()
    assert run.news.requests == 1 and not run.events.events

    window.setForegroundState(ForegroundState())
    assert window.overlayWindow.isVisible() and run.news.requests == 1
    assert timeline.currentTime() == PRESENTATION_DURATION_MS // 2
    assert timeline.state() == QAbstractAnimation.State.Running
    assert not run.events.events

    window.dismissOverlay()
    assert window.overlayWindow.isHidden() and run.schedule._timer.isActive()
    assert run.events.events == [EventIn(id=run.article.id, event="shown")]


def test_saving_rules_uses_last_external_app_while_settings_has_focus(
    runningSchedule: RunningSchedule,
) -> None:
    """설정 창에 포커스가 있는 동안에도 현재 앱의 새 규칙을 바로 적용한다."""
    run = runningSchedule
    window = run.window
    run.showArticle()
    window.setForegroundState(ForegroundState(executablePath=_ALLOWED_APP_PATH))
    window.setForegroundState(ForegroundState(isOwnWindow=True))
    original = window.appSettings
    run.saveSettings(replace(original, app_display_rules=((_ALLOWED_APP_PATH, "hide"),)))
    assert window.overlayWindow.isHidden() and window.canHideOverlay()
    assert not run.events.events

    window.dismissOverlay()
    run.saveSettings(original)
    assert window.overlayWindow.isHidden() and not window.canHideOverlay()
    assert run.news.requests == 1
    assert run.events.events == [EventIn(id=run.article.id, event="shown")]


@pytest.mark.parametrize("isFullscreen", (False, True), ids=("visible", "auto-hidden"))
def test_hotkey_dismissal_reports_shown_and_restarts_wait(
    runningSchedule: RunningSchedule, isFullscreen: bool
) -> None:
    """단축키로 닫은 기사를 한 번 기록하고 자동 복구를 취소한다."""
    run = runningSchedule
    run.showArticle()
    if isFullscreen:
        run.window.setFullscreen(True)
        assert run.window.overlayWindow.isHidden() and not run.events.events

    run.window.toggleOverlay()
    run.window.setFullscreen(False)
    assert run.window.overlayWindow.isHidden() and run.news.requests == 1
    assert run.events.events == [EventIn(id=run.article.id, event="shown")]
    assert run.window._presentation._timeline.state() == QAbstractAnimation.State.Stopped
    run.elapseInterval()
    assert run.news.requests == 2


def test_programmatic_hide_does_not_report_shown(runningSchedule: RunningSchedule) -> None:
    """내부 정리 함수로 오버레이를 닫아도 기사 노출을 기록하지 않는다."""
    run = runningSchedule
    run.showArticle()

    run.window.hideOverlay()

    assert run.window.overlayWindow.isHidden() and not run.events.events
    assert run.schedule._timer.isActive()


@pytest.mark.parametrize("isDisabling", (False, True), ids=("shutdown", "display-off"))
def test_ending_display_without_dismissing_article_does_not_report_shown(
    runningSchedule: RunningSchedule, isDisabling: bool
) -> None:
    """앱 종료나 전역 표시 끄기로 중단한 기사는 닫기 이벤트로 세지 않는다."""
    run = runningSchedule
    run.showArticle()
    if isDisabling:
        run.saveOptions(isEnabled=False)
    else:
        run.schedule.stop()
    assert run.window.overlayWindow.isHidden() and not run.events.events
    assert not run.schedule._timer.isActive()


def test_normal_expiry_reports_shown_and_network_failure_does_not_stop_schedule(
    runningSchedule: RunningSchedule,
) -> None:
    """노출 시간이 끝난 기사를 기록하고 이벤트 실패 뒤에도 다시 조회한다."""
    run = runningSchedule
    run.showArticle()
    run.window.setFullscreen(True)
    assert not run.events.events
    run.window.setFullscreen(False)
    timeline = run.window._presentation._timeline
    timeline.setCurrentTime(PRESENTATION_DURATION_MS)
    event = EventIn(id=run.article.id, event="shown")
    assert run.events.events == [event]
    run.events.completed.emit(event, ApiFailure(ApiError.HTTP, 503))
    run.elapseInterval()
    assert run.news.requests == 2


@pytest.mark.parametrize("isDismissed", (False, True), ids=("expiry", "dismiss"))
def test_successful_open_reports_shown_and_opened_once_per_display(
    runningSchedule: RunningSchedule,
    monkeypatch: pytest.MonkeyPatch,
    hoverOverlay: Callable[[OverlayWindow], None],
    isDismissed: bool,
) -> None:
    """실패한 원문 열기는 기록하지 않고 성공한 원문 열기는 노출당 한 번 기록한다."""
    run = runningSchedule
    window = run.window
    openResults = iter((False, True, True))
    monkeypatch.setattr(main_window, "openArticle", lambda _url: next(openResults))
    run.showArticle()
    hoverOverlay(window.overlayWindow)
    button = window.newsCard.findChild(QPushButton)
    assert window.newsCard.isVisible() and button is not None
    button.click()
    assert not run.events.events
    button.click()
    shown = EventIn(id=run.article.id, event="shown")
    opened = EventIn(id=run.article.id, event="opened")
    assert run.events.events == [shown, opened]
    button.click()
    if isDismissed:
        window.dismissOverlay()
    else:
        window.setFullscreen(True)
        window.setFullscreen(False)
        window._presentation._timeline.setCurrentTime(PRESENTATION_DURATION_MS)
    assert run.events.events == [shown, opened]
    assert window.overlayWindow.isHidden() and run.schedule._timer.isActive()

    run.elapseInterval()
    run.showArticle()
    window.dismissOverlay()
    assert run.events.events == [shown, opened, shown]


def test_local_history_write_failure_keeps_shown_event(
    runningSchedule: RunningSchedule, monkeypatch: pytest.MonkeyPatch
) -> None:
    """로컬 파일에 쓰지 못해도 노출 종료와 다음 조회가 기존대로 이어진다."""
    run = runningSchedule

    def failWrite(_article: NextItem) -> None:
        raise OSError("디스크 오류")

    monkeypatch.setattr(run.recentNews, "recordArticle", failWrite)
    run.showArticle()
    assert not run.recentNews.loadEntries()
    run.window._presentation._timeline.setCurrentTime(PRESENTATION_DURATION_MS)
    assert run.events.events == [EventIn(id=run.article.id, event="shown")]
    assert run.schedule._timer.isActive()
