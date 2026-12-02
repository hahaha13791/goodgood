"""server.collect.run: 새 기사만 저장, collect_runs 기록, 실패해도 예외 없음. 네트워크는 쓰지 않는다."""

import sqlite3

import pytest
from fastapi.testclient import TestClient

from server import api, db
from server.collect import run

ARTICLES = [
    {
        "keyword": "첫눈",
        "trend_rank": 1,
        "title": "서울 첫눈",
        "url": "https://news.example.com/snow/1?utm_source=x",
        "source": "예시일보",
        "image_url": None,
        "summary": "올해 첫눈",
        "published_at": "2026-12-01T09:30:00+09:00",
    },
    {
        "keyword": "반도체",
        "trend_rank": 2,
        "title": "반도체 수출",
        "url": "https://news.example.com/chip/1",
        "source": None,
        "image_url": "https://img.example.com/chip.jpg",
    },
]


@pytest.fixture
def connection(tmp_path):
    return db.connect(tmp_path / "news.db")


@pytest.fixture
def fake(monkeypatch):
    """수집 단계를 가짜로 바꾼다. 페이지 읽기에 넘어온 기사 id를 모은다."""
    imageAsked = []

    def fillFromPage(articles):
        imageAsked.extend(article["id"] for article in articles)
        return [
            {**article, "image_url": article["image_url"] or "https://og.example.com/a.jpg"}
            for article in articles
        ]

    monkeypatch.setattr(run, "fetchTrends", lambda: list(ARTICLES))
    monkeypatch.setattr(run, "fillArticles", lambda articles: articles)
    monkeypatch.setattr(run, "fillFromPage", fillFromPage)
    return imageAsked


def lastRun(connection) -> dict:
    return dict(connection.execute("SELECT * FROM collect_runs ORDER BY run_id DESC").fetchone())


def test_inserts_only_new_articles(connection, fake):
    assert run.collectOnce(connection) == 2
    rows = {row["url"]: dict(row) for row in connection.execute("SELECT * FROM articles")}
    snow = rows["https://news.example.com/snow/1?utm_source=x"]
    assert snow["id"] == run.articleId("https://news.example.com/snow/1")
    assert snow["status"] == "collected"
    assert snow["summary"] == "올해 첫눈"
    assert snow["image_url"] == "https://og.example.com/a.jpg"
    assert rows["https://news.example.com/chip/1"]["summary"] == ""
    assert rows["https://news.example.com/chip/1"]["published_at"] is None

    # 두 번째 수집: 같은 기사는 넣지 않고 페이지도 다시 읽지 않는다
    fake.clear()
    assert run.collectOnce(connection) == 0
    assert fake == []
    assert connection.execute("SELECT COUNT(*) FROM articles").fetchone()[0] == 2
    last = lastRun(connection)
    assert (last["ok"], last["fetched"], last["inserted"], last["error"]) == (1, 2, 0, None)


def test_failure_is_recorded_not_raised(connection, monkeypatch):
    def broken():
        raise ValueError("RSS 모양이 이상함")

    monkeypatch.setattr(run, "fetchTrends", broken)
    assert run.collectOnce(connection) == 0
    assert lastRun(connection)["ok"] == 0
    assert "RSS 모양이 이상함" in lastRun(connection)["error"]


def test_zero_articles_is_failure(connection, monkeypatch):
    monkeypatch.setattr(run, "fetchTrends", list)
    monkeypatch.setattr(run, "fillArticles", lambda articles: articles)
    run.collectOnce(connection)
    assert lastRun(connection)["ok"] == 0
    assert lastRun(connection)["error"] == "가져온 기사 0건"


def test_health_shows_successful_collect(tmp_path, fake):
    dbPath = tmp_path / "news.db"
    connection = db.connect(dbPath)
    run.collectOnce(connection)
    finishedAt = lastRun(connection)["finished_at"]
    connection.close()

    def tempConnection():
        conn = db.connect(dbPath)
        try:
            yield conn
        finally:
            conn.close()

    api.app.dependency_overrides[api.getConnection] = tempConnection
    try:
        assert TestClient(api.app).get("/health").json()["last_collected_at"] == finishedAt
    finally:
        api.app.dependency_overrides.clear()


class FlakyConnection:
    """sqlite3 연결을 감싸 정해진 때 실패를 낸다. sqlite3.Connection은 C 타입이라 메서드를 바꿔 끼울 수 없다."""

    def __init__(self, real, failCommits=0, failRunRecord=False, failInsertAt=None):
        self.real = real
        self.failCommits = failCommits
        self.failRunRecord = failRunRecord
        self.failInsertAt = failInsertAt
        self.inserts = 0

    def execute(self, sql, params=()):
        if self.failRunRecord and "collect_runs" in sql:
            raise sqlite3.OperationalError("database is locked")
        if "INSERT INTO articles" in sql:
            self.inserts += 1
            if self.inserts == self.failInsertAt:
                raise sqlite3.OperationalError("disk I/O error")
        return self.real.execute(sql, params)

    def __enter__(self):
        return self.real.__enter__()

    def __exit__(self, excType, exc, tb):
        if excType is None and self.failCommits:
            self.failCommits -= 1
            self.real.rollback()
            raise sqlite3.OperationalError("disk I/O error")
        return self.real.__exit__(excType, exc, tb)


def count(connection) -> int:
    return connection.execute("SELECT COUNT(*) FROM articles").fetchone()[0]


def test_bad_article_is_skipped_others_saved(connection, monkeypatch):
    monkeypatch.setattr(run, "fetchTrends", lambda: list(ARTICLES))
    monkeypatch.setattr(run, "fillArticles", lambda articles: articles)
    # 첫 기사는 제목이 없어 DB의 NOT NULL에 걸린다
    monkeypatch.setattr(
        run, "fillFromPage", lambda articles: [{**articles[0], "title": None}, *articles[1:]]
    )
    assert run.collectOnce(connection) == 1
    assert count(connection) == 1
    last = lastRun(connection)
    assert (last["ok"], last["fetched"], last["inserted"]) == (1, 2, 1)


def test_commit_failure_rolls_back_and_counts_zero(connection, fake):
    flaky = FlakyConnection(connection, failCommits=1)
    assert run.collectOnce(flaky) == 0
    assert count(connection) == 0
    last = lastRun(connection)
    assert (last["ok"], last["inserted"]) == (0, 0)
    assert "disk I/O error" in last["error"]


def test_run_record_failure_does_not_raise(connection, fake, caplog):
    flaky = FlakyConnection(connection, failRunRecord=True)
    assert run.collectOnce(flaky) == 2
    assert count(connection) == 2
    assert connection.execute("SELECT COUNT(*) FROM collect_runs").fetchone()[0] == 0
    assert "수집 기록 저장 실패" in caplog.text


def test_all_new_articles_failing_is_not_success(connection, monkeypatch):
    monkeypatch.setattr(run, "fetchTrends", lambda: list(ARTICLES))
    monkeypatch.setattr(run, "fillArticles", lambda articles: articles)
    monkeypatch.setattr(
        run, "fillFromPage", lambda articles: [{**a, "title": None} for a in articles]
    )
    assert run.collectOnce(connection) == 0
    last = lastRun(connection)
    assert (last["ok"], last["inserted"]) == (0, 0)
    assert last["error"] == "새 기사 2건 모두 저장 실패"


def test_all_duplicates_is_success(connection, fake):
    run.collectOnce(connection)
    assert run.collectOnce(connection) == 0
    last = lastRun(connection)
    assert (last["ok"], last["inserted"], last["error"]) == (1, 0, None)


def test_db_error_mid_insert_rolls_back_all(connection, fake):
    # 두 번째 기사를 넣다 I/O 오류가 나면 첫 기사까지 롤백되고 0건으로 기록된다
    flaky = FlakyConnection(connection, failInsertAt=2)
    assert run.collectOnce(flaky) == 0
    assert count(connection) == 0
    last = lastRun(connection)
    assert (last["ok"], last["inserted"]) == (0, 0)
    assert "disk I/O error" in last["error"]
