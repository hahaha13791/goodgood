"""Qt 뉴스 표시 흐름을 목업과 실제 B 서버의 HTTP 경로에서 확인한다."""

import json
import socket
import sqlite3
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager, suppress
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from itertools import cycle
from pathlib import Path
from threading import Thread
from time import monotonic, sleep
from typing import Literal

import pytest
import uvicorn
from PySide6.QtCore import QEvent, QTimer, QUrl, QVariantAnimation
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QTextBrowser
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from desktop.feed.api_client import EventClient
from desktop.feed.scheduler import NewsScheduler
from desktop.main_window import MainWindow
from desktop.overlay_window import OverlayWindow
from desktop.widgets import news_card
from image_pipeline import generator
from image_pipeline.processors import ai_image
from server import api, db
from server.services import image_jobs
from shared.mock import MOCK_DIR, mock_server
from shared.schemas import FRAME_COUNT, EventIn, FrameMeta, NextItem
from shared.schemas.frames import FRAMES_PREFIX


@dataclass(frozen=True)
class ResponseRecord:
    """처리된 HTTP 응답 상태와 이벤트 몸체."""

    method: str
    path: str
    status: int
    event: EventIn | None


class LocalServer:
    """실제 ASGI 앱을 테스트 전용 루프백 소켓에 실행한다."""

    def __init__(self, app: ASGIApp, sock: socket.socket) -> None:
        self.url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        self.records: list[ResponseRecord] = []
        self._app = app
        config = uvicorn.Config(self._record, interface="asgi3", lifespan="off", log_level="error")
        self._server = uvicorn.Server(config)
        self._thread = Thread(target=self._server.run, kwargs={"sockets": [sock]}, daemon=True)

    def start(self) -> None:
        """루프백 소켓이 요청을 받기 시작할 때까지 기다린다."""
        self._thread.start()
        deadline = monotonic() + 5
        while not self._server.started and self._thread.is_alive() and monotonic() < deadline:
            sleep(0.01)
        assert self._server.started

    def stop(self) -> None:
        """시작한 서버 스레드의 종료를 기다린다."""
        if self._thread.ident is not None:
            self._server.should_exit = True
            self._thread.join(timeout=5)
            assert not self._thread.is_alive()

    async def _record(self, scope: Scope, receive: Receive, send: Send) -> None:
        """앱의 요청과 응답을 변경하지 않고 검사할 정보를 남긴다."""
        path = scope.get("path", "")
        method = scope.get("method", "")
        queued: deque[Message] = deque()
        event = None
        if path == "/events" and method == "POST":
            body = bytearray()
            while True:
                message = await receive()
                queued.append(message)
                body.extend(message.get("body", b""))
                if not message.get("more_body", False):
                    break
            with suppress(ValueError):
                event = EventIn.model_validate_json(bytes(body))

        async def readRequest() -> Message:
            return queued.popleft() if queued else await receive()

        async def writeResponse(message: Message) -> None:
            if message["type"] == "http.response.start":
                self.records.append(ResponseRecord(method, path, message["status"], event))
            await send(message)

        await self._app(scope, readRequest, writeResponse)


@dataclass
class MockScenario:
    """같은 서버에서 실패 응답을 정상 응답으로 바꾼다."""

    mode: str = "normal"


@contextmanager
def serve(app: ASGIApp, *, isAvailable: bool = True) -> Iterator[LocalServer]:
    """목업과 실제 B가 운용하는 8001·8000 대신 충돌 없는 테스트 포트를 쓴다."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        server = LocalServer(app, sock)
        try:
            if isAvailable:
                server.start()
            yield server
        finally:
            server.stop()


@pytest.fixture
def mockScenario(monkeypatch: pytest.MonkeyPatch) -> MockScenario:
    """기존 목업 HTTP 엔드포인트에 적용할 응답 상황을 제공한다."""
    scenario = MockScenario()
    monkeypatch.setattr(mock_server, "selectedMode", lambda case: case or scenario.mode)
    monkeypatch.setattr(mock_server, "itemCycle", cycle((mock_server.nextItems[0],)))
    monkeypatch.setattr(mock_server, "SLOW_SEC", 2)
    return scenario


@contextmanager
def runFeed(
    url: str, tmp_path: Path, *, timeoutMs: int = 3000
) -> Iterator[tuple[MainWindow, NewsScheduler]]:
    """운영 코드와 같은 창과 스케줄러를 실제 Qt 이벤트 처리에 연결한다."""
    window = MainWindow(configPath=tmp_path / "config.json", serverUrl=url)
    scheduler = NewsScheduler(window, url, cacheDir=tmp_path / "frames", timeoutMs=timeoutMs)
    window.show()
    try:
        yield window, scheduler
    finally:
        scheduler.stop()
        window.close()


def waitFor(predicate: Callable[[], bool]) -> None:
    """Qt를 돌리며 네트워크 응답이나 위젯 상태 전환을 기다린다."""
    deadline = monotonic() + 8
    while not predicate():
        assert monotonic() < deadline, "Qt 뉴스 표시 흐름이 제한 시간 안에 진행되지 않았습니다."
        QApplication.processEvents()
        sleep(0.01)


def frameResponses(server: LocalServer) -> list[ResponseRecord]:
    """서버에 도착해 실제 응답한 프레임 요청을 반환한다."""
    return [record for record in server.records if record.path.startswith("/frames/")]


def eventResponses(server: LocalServer, event: str, articleId: str) -> list[ResponseRecord]:
    """같은 기사 ID와 유형을 가진 이벤트 POST 응답을 반환한다."""
    return [
        record
        for record in server.records
        if record.method == "POST"
        and record.path == "/events"
        and record.event is not None
        and record.event.id == articleId
        and record.event.event == event
    ]


def openCard(
    window: MainWindow,
    article: NextItem,
    hoverOverlay: Callable[[OverlayWindow], None],
) -> QPushButton:
    """실제 호버 필터로 카드의 기사와 원문 열기 버튼을 확인한다."""
    hoverOverlay(window.overlayWindow)
    assert window.newsCard.isVisible()
    text = window.newsCard.findChild(QTextBrowser)
    button = window.newsCard.findChild(QPushButton)
    assert text is not None and button is not None
    assert article.title in text.toPlainText()
    assert article.summary in text.toPlainText()
    return button


def endExposure(window: MainWindow) -> None:
    """호버를 끝내고 기존 노출 애니메이션을 정상 종료 시점으로 보낸다."""
    QApplication.sendEvent(window.overlayWindow, QEvent(QEvent.Type.Leave))
    QApplication.sendEvent(window.newsCard, QEvent(QEvent.Type.Leave))
    waitFor(lambda: not window.newsCard.isVisible())
    timeline = window.findChild(QVariantAnimation)
    assert timeline is not None
    timeline.setCurrentTime(timeline.duration())


@pytest.mark.parametrize("eventStatus", (204, 500))
def test_mock_http_feed_displays_matching_article_and_continues_after_events(
    qtApp: QApplication,
    mockScenario: MockScenario,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    hoverOverlay: Callable[[OverlayWindow], None],
    caplog: pytest.LogCaptureFixture,
    eventStatus: int,
) -> None:
    """프레임 다운로드와 캐시, 최초 기사 이벤트 및 다음 기사 표시를 잇는다."""
    article = mock_server.nextItems[0]
    following = article.model_copy(
        update={
            "id": "aaaaaaaaaaaaaaaa",
            "title": "같은 그림의 다음 뉴스",
            "source": None,
            "published_at": None,
            "summary": "",
        }
    )
    monkeypatch.setattr(mock_server, "itemCycle", cycle((article, following)))
    openedUrls: list[str] = []

    def openUrl(url: QUrl) -> bool:
        openedUrls.append(url.toString())
        return True

    # OS 브라우저 호출만 관찰한다. 카드 동작과 이벤트 전송은 실제 경로다.
    monkeypatch.setattr(news_card.QDesktopServices, "openUrl", openUrl)
    mockScenario.mode = "normal" if eventStatus == 204 else "events_error"
    with serve(mock_server.app) as server, runFeed(server.url, tmp_path) as (window, scheduler):
        scheduler.start()
        waitFor(window.overlayWindow.isVisible)
        expected = {f"{article.frames_url}frame_{index:02d}.png" for index in range(FRAME_COUNT)}
        frames = frameResponses(server)
        assert len(frames) == FRAME_COUNT
        assert {record.path for record in frames} == expected
        assert all(record.method == "GET" and record.status == 200 for record in frames)
        assert len(list((tmp_path / "frames").rglob("frame_*.png"))) == FRAME_COUNT

        openCard(window, article, hoverOverlay).click()
        assert openedUrls == [article.url]
        waitFor(
            lambda: all(eventResponses(server, kind, article.id) for kind in ("shown", "opened"))
        )
        for event in ("shown", "opened"):
            assert [record.status for record in eventResponses(server, event, article.id)] == [
                eventStatus
            ]

        endExposure(window)
        assert not window.overlayWindow.isVisible()
        waitFor(scheduler._timer.isActive)

        scheduler._timer.timeout.emit()
        waitFor(window.overlayWindow.isVisible)
        openCard(window, following, hoverOverlay)
        text = window.newsCard.findChild(QTextBrowser)
        assert text is not None and text.toPlainText() == following.title
        endExposure(window)
        waitFor(lambda: bool(eventResponses(server, "shown", following.id)))
        assert [record.status for record in eventResponses(server, "shown", following.id)] == [
            eventStatus
        ]
        assert len(eventResponses(server, "shown", article.id)) == 1
        if eventStatus == 500:
            waitFor(lambda: "뉴스 shown 이벤트를 보내지 못했습니다" in caplog.text)
            assert "뉴스 opened 이벤트를 보내지 못했습니다" in caplog.text
        assert frameResponses(server) == frames
        waitFor(scheduler._timer.isActive)

        mockScenario.mode = "normal"
        scheduler._timer.timeout.emit()
        waitFor(window.overlayWindow.isVisible)
        assert frameResponses(server) == frames


@pytest.mark.parametrize(
    ("fault", "expectedWarning"),
    (
        ("empty", None),
        ("slow", "ApiError.TIMEOUT"),
        ("offline", "다음 기사 조회에 실패했습니다"),
        ("server_error", "statusCode=503"),
        ("bad_json", "ApiError.INVALID_RESPONSE"),
        ("next_title_missing", "ApiError.INVALID_RESPONSE"),
        ("missing_frame", "statusCode=404"),
        ("corrupt_frame", "FrameError.INVALID_FRAME"),
    ),
)
def test_mock_http_feed_retries_after_a_fault_with_gui_responsive(
    qtApp: QApplication,
    mockScenario: MockScenario,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    fault: str,
    expectedWarning: str | None,
) -> None:
    """빈 응답과 장애를 구분하고 입력 오류를 기록한 뒤 정상 조회로 돌아간다."""
    mockScenario.mode = fault
    timeoutMs = 1000 if fault == "slow" else 3000
    with (
        serve(mock_server.app, isAvailable=fault != "offline") as server,
        runFeed(server.url, tmp_path, timeoutMs=timeoutMs) as (window, scheduler),
    ):
        uiEvents: list[bool] = []
        QTimer.singleShot(0, lambda: uiEvents.append(scheduler._timer.isActive()))
        scheduler.start()
        waitFor(lambda: bool(uiEvents))
        if fault == "slow":
            assert uiEvents == [False]

        waitFor(scheduler._timer.isActive)
        assert not window.overlayWindow.isVisible()
        assert not window.newsCard.isVisible()
        assert not any(record.event is not None for record in server.records)
        assert not list((tmp_path / "frames").rglob("frame_*.png"))
        warnings = [
            record.getMessage()
            for record in caplog.records
            if record.name == "desktop.feed.scheduler"
        ]
        if expectedWarning is None:
            assert not warnings
        else:
            assert any(expectedWarning in message for message in warnings)
        if fault == "empty":
            assert any(record.path == "/next" and record.status == 204 for record in server.records)
        if fault == "missing_frame":
            assert any(record.status == 404 for record in frameResponses(server))

        mockScenario.mode = "normal"
        if fault == "offline":
            server.start()
        scheduler._timer.timeout.emit()
        waitFor(window.overlayWindow.isVisible)
        assert len(list((tmp_path / "frames").rglob("frame_*.png"))) == FRAME_COUNT


def test_local_cache_access_error_is_logged_and_feed_recovers(
    qtApp: QApplication,
    mockScenario: MockScenario,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """캐시 경로 검사 중 권한 오류가 나도 표시 흐름을 다음 조회에서 복구한다."""
    cacheDir = tmp_path / "frames"
    isSymlink = Path.is_symlink

    def checkSymlink(path: Path) -> bool:
        if path.parent == cacheDir:
            raise PermissionError("캐시 경로 접근 실패")
        return isSymlink(path)

    with serve(mock_server.app) as server, runFeed(server.url, tmp_path) as (window, scheduler):
        with monkeypatch.context() as patch:
            patch.setattr(Path, "is_symlink", checkSymlink)
            scheduler.start()
            waitFor(scheduler._timer.isActive)

        assert window.overlayWindow.isHidden() and not frameResponses(server)
        assert "캐시 경로 접근 실패" in caplog.text
        assert "FrameError.CACHE" in caplog.text
        scheduler._timer.timeout.emit()
        waitFor(window.overlayWindow.isVisible)
        assert len(frameResponses(server)) == FRAME_COUNT


def seedArticle(dbPath: Path, article: NextItem, *, status: Literal["analyzed", "ready"]) -> None:
    """기존 B DB 스키마에 목업 기사와 완료된 수집 시각을 넣는다."""
    collectedAt = db.toDbTime(datetime.now(db.KST))
    frameFolder = article.frames_url.removeprefix("/frames/").rstrip("/")
    frameDir = f"{FRAMES_PREFIX}{frameFolder}" if status == "ready" else None
    with closing(db.connect(dbPath)) as connection, connection:
        connection.execute(
            """INSERT INTO articles (
                id, url, title, source, summary, published_at, collected_at, status, category,
                object_en, object_type, object_candidates, importance, frame_dir
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 3, ?)""",
            (
                article.id,
                article.url,
                article.title,
                article.source,
                article.summary,
                article.published_at,
                collectedAt,
                status,
                article.category,
                article.object_en,
                article.object_type,
                json.dumps(article.object_candidates),
                frameDir,
            ),
        )
        connection.execute(
            "INSERT INTO collect_runs (started_at, finished_at, ok) VALUES (?, ?, 1)",
            (collectedAt, collectedAt),
        )


def useBStorage(monkeypatch: pytest.MonkeyPatch, dbPath: Path, framesDir: Path) -> None:
    """B의 SQLite 연결과 두 프레임 조회 경로를 테스트 데이터에 연결한다."""

    def tempConnection() -> Iterator[sqlite3.Connection]:
        with closing(db.connect(dbPath)) as connection:
            yield connection

    monkeypatch.setitem(api.app.dependency_overrides, api.getConnection, tempConnection)
    monkeypatch.setattr(api, "FRAMES_DIR", framesDir)
    monkeypatch.setattr(image_jobs, "FRAMES_DIR", framesDir)


def test_b_server_http_feed_collects_health_displays_and_persists_events(
    qtApp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    hoverOverlay: Callable[[OverlayWindow], None],
) -> None:
    """실제 B의 HTTP 핸들러와 임시 SQLite DB에서 조회·표시·이벤트를 검증한다."""
    article = mock_server.nextItems[0]
    following = article.model_copy(
        update={
            "id": "aaaaaaaaaaaaaaaa",
            "title": "같은 그림의 다음 뉴스",
            "url": f"{article.url}?article=next",
        }
    )
    dbPath = tmp_path / "news.db"
    seedArticle(dbPath, article, status="ready")
    useBStorage(monkeypatch, dbPath, MOCK_DIR / "frames")
    monkeypatch.setattr(news_card.QDesktopServices, "openUrl", lambda _url: True)
    with serve(api.app) as server, runFeed(server.url, tmp_path) as (window, scheduler):
        scheduler.start()
        window.showSettings()
        dialog = window._settingsDialog
        assert dialog is not None
        status = dialog.findChild(QLabel, "serverStatus")
        assert status is not None
        waitFor(lambda: status.text() == "정상")
        dialog.reject()

        waitFor(window.overlayWindow.isVisible)
        assert any(record.path == "/next" and record.status == 200 for record in server.records)
        frames = frameResponses(server)
        assert len(frames) == FRAME_COUNT and all(record.status == 200 for record in frames)
        openCard(window, article, hoverOverlay).click()
        waitFor(lambda: bool(eventResponses(server, "opened", article.id)))
        waitFor(lambda: bool(eventResponses(server, "shown", article.id)))
        endExposure(window)
        waitFor(scheduler._timer.isActive)

        seedArticle(dbPath, following, status="ready")
        scheduler._timer.timeout.emit()
        waitFor(window.overlayWindow.isVisible)
        openCard(window, following, hoverOverlay)
        window.toggleOverlay()
        assert window.overlayWindow.isHidden()
        waitFor(lambda: bool(eventResponses(server, "shown", following.id)))
        waitFor(scheduler._timer.isActive)

        assert any(record.path == "/health" and record.status == 200 for record in server.records)
        assert [record.status for record in eventResponses(server, "opened", article.id)] == [204]
        assert [record.status for record in eventResponses(server, "shown", article.id)] == [204]
        assert [record.status for record in eventResponses(server, "shown", following.id)] == [204]
        assert frameResponses(server) == frames
        scheduler._timer.timeout.emit()
        waitFor(
            lambda: any(
                record.path == "/next" and record.status == 204 for record in server.records
            )
        )
        waitFor(scheduler._timer.isActive)
        assert window.overlayWindow.isHidden()

        with closing(db.connect(dbPath)) as connection:
            values = connection.execute(
                "SELECT id, shown_count, last_shown_at, opened_at FROM article_views"
            )
            rows = {row["id"]: row for row in values}
        assert rows[article.id]["shown_count"] == 1
        assert rows[article.id]["last_shown_at"] is not None
        assert rows[article.id]["opened_at"] is not None
        assert rows[following.id]["shown_count"] == 1
        assert rows[following.id]["last_shown_at"] is not None
        assert rows[following.id]["opened_at"] is None


def test_generated_default_frames_reach_desktop_and_record_dismissal(
    qtApp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    hoverOverlay: Callable[[OverlayWindow], None],
) -> None:
    """C 기본 그림을 B가 준비하면 A가 HTTP로 받아 표시하고 직접 닫기를 한 번 기록한다."""
    article = mock_server.nextItems[0]
    dbPath = tmp_path / "news.db"
    framesDir = tmp_path / "generated" / "frames"
    debugDir = tmp_path / "generated" / "debug"
    desktopDir = tmp_path / "desktop"
    seedArticle(dbPath, article, status="analyzed")
    useBStorage(monkeypatch, dbPath, framesDir)
    # 실제 C 진입점을 거치되, 기존 AI 그림과 인증 키는 읽지 않고 결과를 임시 경로에 저장한다.
    monkeypatch.delenv(ai_image.KEY_NAME, raising=False)
    monkeypatch.setattr(ai_image, "SAVE_DIR", tmp_path / "ai_drawings")
    monkeypatch.setattr(
        generator, "generate", partial(generator.generate, framesDir=framesDir, debugDir=debugDir)
    )

    with closing(db.connect(dbPath)) as connection:
        assert image_jobs.generateNext(connection) == article.id
        generated = connection.execute(
            "SELECT status, frame_dir FROM articles WHERE id = ?", (article.id,)
        ).fetchone()
    assert generated is not None and generated["status"] == "ready"
    meta = FrameMeta(id=article.id, category=article.category, frame_dir=generated["frame_dir"])
    (recordPath,) = debugDir.glob("*/result.json")
    assert json.loads(recordPath.read_text(encoding="utf-8"))["source"] == "default"

    with serve(api.app) as server, runFeed(server.url, desktopDir) as (window, scheduler):
        scheduler.start()
        waitFor(window.overlayWindow.isVisible)
        openCard(window, article, hoverOverlay)
        assert [record.status for record in server.records if record.path == "/next"] == [200]
        assert sorted(
            (record.method, record.path, record.status) for record in frameResponses(server)
        ) == [("GET", meta.framesUrl() + name, 200) for name in meta.frameNames()]
        generatedFolder = framesDir / meta.frame_dir.removeprefix(FRAMES_PREFIX)
        cachedFrames = sorted((desktopDir / "frames").rglob("frame_*.png"))
        assert [path.name for path in cachedFrames] == meta.frameNames()
        for cachedFrame in cachedFrames:
            assert cachedFrame.read_bytes() == (generatedFolder / cachedFrame.name).read_bytes()

        eventClient = scheduler.findChild(EventClient)
        assert eventClient is not None
        window.dismissOverlay()
        assert window.overlayWindow.isHidden()
        waitFor(lambda: not eventClient._events)
        assert [record for record in server.records if record.path == "/events"] == [
            ResponseRecord("POST", "/events", 204, EventIn(id=article.id, event="shown"))
        ]

    with closing(db.connect(dbPath)) as connection:
        (view,) = connection.execute(
            "SELECT id, shown_count, last_shown_at, opened_at FROM article_views"
        ).fetchall()
    assert view["id"] == article.id and view["shown_count"] == 1
    assert view["last_shown_at"] is not None and view["opened_at"] is None
