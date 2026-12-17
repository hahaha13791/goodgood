"""server.api: 목업 데이터를 임시 DB에 넣고 응답 모양과 반복 방지를 확인한다."""

import json
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from server import api, db
from server.services import image_jobs
from shared.mock import MOCK_DIR
from shared.schemas import FrameMeta, Health, NextItem

MOCK_ITEMS = [
    NextItem.model_validate(item)
    for item in json.loads((MOCK_DIR / "next_items.json").read_text(encoding="utf-8"))
]
FIRST_ID = MOCK_ITEMS[0].id


def hoursAgo(hours: int) -> str:
    return db.toDbTime(datetime.now(db.KST) - timedelta(hours=hours))


def fillMockArticles(connection) -> None:
    """목업 기사를 준비 끝(ready) 상태로 넣는다. 프레임 폴더는 frames_url에서 거꾸로 만든다."""
    with connection:
        for item in MOCK_ITEMS:
            folder = item.frames_url.removeprefix("/frames/").rstrip("/")
            connection.execute(
                "INSERT INTO articles (id, url, title, source, summary, published_at, collected_at,"
                " status, category, object_en, object_type, object_candidates, importance,"
                " frame_dir) VALUES (?, ?, ?, ?, ?, ?, ?, 'ready', ?, ?, ?, ?, 3, ?)",
                (
                    item.id,
                    item.url,
                    item.title,
                    item.source,
                    item.summary,
                    item.published_at,
                    hoursAgo(1),
                    item.category,
                    item.object_en,
                    item.object_type,
                    json.dumps(item.object_candidates),
                    f"generated/frames/{folder}",
                ),
            )


@pytest.fixture
def dbPath(tmp_path):
    return tmp_path / "news.db"


@pytest.fixture
def client(dbPath, monkeypatch):
    def tempConnection():
        connection = db.connect(dbPath)
        try:
            yield connection
        finally:
            connection.close()

    api.app.dependency_overrides[api.getConnection] = tempConnection
    monkeypatch.setattr(api, "FRAMES_DIR", MOCK_DIR / "frames")
    monkeypatch.setattr(image_jobs, "FRAMES_DIR", MOCK_DIR / "frames")
    yield TestClient(api.app)
    api.app.dependency_overrides.clear()


@pytest.fixture
def filled(client, dbPath):
    connection = db.connect(dbPath)
    fillMockArticles(connection)
    connection.close()
    return client


def test_next_matches_mock_item(filled):
    response = filled.get("/next")
    assert response.status_code == 200
    item = NextItem.model_validate(response.json())
    assert item in MOCK_ITEMS


def test_next_is_204_when_empty(client):
    response = client.get("/next")
    assert response.status_code == 204
    assert response.content == b""


def test_next_is_204_when_no_frames(filled, monkeypatch, tmp_path):
    monkeypatch.setattr(image_jobs, "FRAMES_DIR", tmp_path)
    assert filled.get("/next").status_code == 204


def test_next_is_204_when_frame_dir_is_null(filled, dbPath):
    with db.connect(dbPath) as connection:
        connection.execute("UPDATE articles SET frame_dir = NULL")
    assert filled.get("/next").status_code == 204


def test_feed_skips_invalid_row(filled, dbPath):
    with db.connect(dbPath) as connection:
        connection.execute("UPDATE articles SET frame_dir = NULL WHERE id = ?", (FIRST_ID,))
    response = filled.get("/feed")
    assert response.status_code == 200
    assert {item["id"] for item in response.json()["items"]} == {item.id for item in MOCK_ITEMS[1:]}


def test_opened_article_does_not_come_back(filled):
    seen = []
    while (response := filled.get("/next")).status_code == 200:
        articleId = response.json()["id"]
        assert articleId not in seen
        seen.append(articleId)
        assert filled.post("/events", json={"id": articleId, "event": "opened"}).status_code == 204
    assert response.status_code == 204
    assert sorted(seen) == sorted(item.id for item in MOCK_ITEMS)


def test_shown_article_waits_for_cooldown(filled):
    first = filled.get("/next").json()["id"]
    filled.post("/events", json={"id": first, "event": "shown"})
    assert filled.get("/next").json()["id"] != first


@pytest.mark.parametrize(
    "body",
    [
        {"id": "ffffffffffffffff", "event": "shown"},
        {"id": "ffffffffffffffff", "event": "opened"},
        {"id": FIRST_ID, "event": "opened"},
    ],
)
def test_events_always_204(filled, body):
    assert filled.post("/events", json=body).status_code == 204
    assert filled.post("/events", json=body).status_code == 204


@pytest.mark.parametrize(
    "content",
    [
        b"{broken",
        json.dumps({"id": "XYZ", "event": "shown"}).encode(),
        json.dumps({"id": FIRST_ID, "event": "clicked"}).encode(),
    ],
)
def test_broken_event_is_422(client, content):
    headers = {"Content-Type": "application/json"}
    assert client.post("/events", content=content, headers=headers).status_code == 422


def test_health_shows_last_successful_collect(client, dbPath):
    assert Health.model_validate(client.get("/health").json()) == Health(ok=True)
    finished = hoursAgo(2)
    connection = db.connect(dbPath)
    with connection:
        # 더 최근이지만 실패한 수집(ok=0)은 무시해야 한다.
        connection.execute(
            "INSERT INTO collect_runs (started_at, finished_at, ok) VALUES (?, ?, 1), (?, ?, 0)",
            (hoursAgo(3), finished, hoursAgo(1), hoursAgo(0)),
        )
    connection.close()
    health = Health.model_validate(client.get("/health").json())
    assert health.last_collected_at == finished


@pytest.mark.parametrize("running", [True, False])
def test_health_shows_scheduler_state(client, monkeypatch, running):
    monkeypatch.setattr(api.scheduler, "isRunning", lambda: running)
    health = Health.model_validate(client.get("/health").json())
    assert health.ok is True
    assert health.scheduler_running is running


def test_frames_serves_png(filled):
    item = NextItem.model_validate(filled.get("/next").json())
    meta = FrameMeta(id=item.id, category=item.category, frame_dir=f"generated/frames/{item.id}")
    for name in meta.frameNames():
        response = filled.get(item.frames_url + name)
        assert response.status_code == 200
        assert response.content.startswith(b"\x89PNG")


@pytest.mark.parametrize(
    "path",
    ["/frames/../__init__.py", "/frames/..%2F__init__.py", "/frames/06a87cd6e52b2d42/nope.png"],
)
def test_frames_blocks_outside_and_missing(client, path):
    assert client.get(path).status_code == 404


def test_feed_items_are_next_items(filled):
    items = filled.get("/feed").json()["items"]
    assert len(items) == len(MOCK_ITEMS)
    for item in items:
        NextItem.model_validate(item)


def viewRow(dbPath, articleId: str) -> dict:
    connection = db.connect(dbPath)
    row = connection.execute("SELECT * FROM article_views WHERE id = ?", (articleId,)).fetchone()
    connection.close()
    return dict(row)


def test_resent_shown_is_not_counted_until_cooldown(filled, dbPath):
    shown = {"id": FIRST_ID, "event": "shown"}
    assert filled.post("/events", json=shown).status_code == 204
    before = viewRow(dbPath, FIRST_ID)
    assert filled.post("/events", json=shown).status_code == 204
    assert viewRow(dbPath, FIRST_ID) == before

    # 60분 넘게 지난 뒤 실제로 다시 띄운 것은 센다
    longAgo = db.toDbTime(datetime.now(db.KST) - timedelta(minutes=61))
    connection = db.connect(dbPath)
    with connection:
        connection.execute(
            "UPDATE article_views SET last_shown_at = ? WHERE id = ?", (longAgo, FIRST_ID)
        )
    connection.close()
    assert filled.post("/events", json=shown).status_code == 204
    after = viewRow(dbPath, FIRST_ID)
    assert after["shown_count"] == 2
    assert after["last_shown_at"] > longAgo


def test_shown_after_opened_only_is_counted(filled, dbPath):
    filled.post("/events", json={"id": FIRST_ID, "event": "opened"})
    filled.post("/events", json={"id": FIRST_ID, "event": "shown"})
    assert viewRow(dbPath, FIRST_ID)["shown_count"] == 1


def test_demo_mode_loads_bundle_without_scheduler(monkeypatch):
    loaded = []
    monkeypatch.setattr(api, "DEMO_MODE", True)
    monkeypatch.setattr(api.demo, "loadDemo", lambda: loaded.append(True) or 0)
    monkeypatch.setattr(api.scheduler, "startJobs", lambda: pytest.fail("데모에서 스케줄러가 켜짐"))
    with TestClient(api.app):
        assert loaded == [True]
