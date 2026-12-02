"""server.services.image_jobs: analyzed 기사 한 건을 골라 generate()를 부른다. generate는 가짜로 바꾼다."""

from datetime import datetime, timedelta

import pytest

from server import db
from server.config import FRESH_HOURS
from server.services import image_jobs
from shared.schemas import PipelineInput

NOW = datetime(2026, 12, 2, 10, 0, tzinfo=db.KST)
FRESH = db.toDbTime(NOW - timedelta(hours=1))
STALE = db.toDbTime(NOW - timedelta(hours=FRESH_HOURS + 1))


@pytest.fixture
def connection(tmp_path):
    connection = db.connect(tmp_path / "news.db")
    with connection:
        for n, (status, importance, collectedAt) in enumerate(
            [
                ("analyzed", 3, FRESH),
                ("analyzed", 5, FRESH),
                ("hidden", 5, FRESH),
                ("analyzed", 5, STALE),
            ]
        ):
            connection.execute(
                "INSERT INTO articles (id, url, title, collected_at, status, category, object_en,"
                " object_candidates, importance, image_url) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    f"{n:016x}",
                    f"https://news.example.com/{n}",
                    f"기사 {n}",
                    collectedAt,
                    status,
                    "society",
                    "snowman",
                    '["snow"]',
                    importance,
                    "shared/mock/photos/snowman.jpg",
                ),
            )
    return connection


def attempts(connection, articleId: str) -> int:
    row = connection.execute("SELECT generate_attempts FROM articles WHERE id = ?", (articleId,))
    return row.fetchone()[0]


def test_picks_most_important_fresh_analyzed(connection, monkeypatch):
    sent = []
    monkeypatch.setattr(image_jobs, "generate", sent.append)
    assert image_jobs.generateNext(connection, NOW) == f"{1:016x}"
    assert len(sent) == 1
    assert isinstance(sent[0], PipelineInput)
    assert sent[0].id == f"{1:016x}"
    assert sent[0].object_candidates == ["snow"]
    assert sent[0].image_url == "shared/mock/photos/snowman.jpg"


def test_exception_is_counted_and_does_not_raise(connection, monkeypatch):
    def broken(pipelineInput):
        raise RuntimeError("C 오류")

    monkeypatch.setattr(image_jobs, "generate", broken)
    assert image_jobs.generateNext(connection, NOW) == f"{1:016x}"
    assert attempts(connection, f"{1:016x}") == 1


def test_bad_row_is_counted_and_does_not_raise(connection, monkeypatch):
    with connection:
        connection.execute(
            "UPDATE articles SET object_en = 'Not Valid!' WHERE id = ?", (f"{1:016x}",)
        )
    monkeypatch.setattr(image_jobs, "generate", lambda pipelineInput: None)
    assert image_jobs.generateNext(connection, NOW) == f"{1:016x}"
    assert attempts(connection, f"{1:016x}") == 1


def test_nothing_to_generate(connection, monkeypatch):
    with connection:
        connection.execute("UPDATE articles SET status = 'ready'")

    def fail(pipelineInput):
        raise AssertionError("부르면 안 됨")

    monkeypatch.setattr(image_jobs, "generate", fail)
    assert image_jobs.generateNext(connection, NOW) is None
