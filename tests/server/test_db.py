"""server.db: 표 만들기와 버전 확인."""

import sqlite3
from datetime import UTC, datetime

import pytest

from server import db
from server.config import SCHEMA_VERSION


def tableNames(connection: sqlite3.Connection) -> set[str]:
    rows = connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    return {row["name"] for row in rows}


def test_connect_creates_tables(tmp_path):
    connection = db.connect(tmp_path / "sub" / "news.db")
    assert tableNames(connection) == {"articles", "article_views", "collect_runs"}
    assert connection.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION


def test_connect_twice_keeps_data(tmp_path):
    path = tmp_path / "news.db"
    first = db.connect(path)
    with first:
        first.execute(
            "INSERT INTO articles (id, url, title, collected_at) VALUES (?, ?, ?, ?)",
            ("06a87cd6e52b2d42", "https://example.com/1", "첫눈", "2026-12-01T09:00:00+09:00"),
        )
    first.close()
    second = db.connect(path)
    row = second.execute("SELECT status, object_candidates FROM articles").fetchone()
    assert (row["status"], row["object_candidates"]) == ("collected", "[]")


def test_unknown_status_is_rejected(tmp_path):
    connection = db.connect(tmp_path / "news.db")
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            "INSERT INTO articles (id, url, title, collected_at, status) VALUES (?, ?, ?, ?, ?)",
            ("06a87cd6e52b2d42", "u", "t", "2026-12-01T09:00:00+09:00", "shown"),
        )


def test_newer_db_version_stops(tmp_path):
    path = tmp_path / "news.db"
    raw = sqlite3.connect(path)
    raw.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    raw.close()
    with pytest.raises(RuntimeError):
        db.connect(path)


def test_to_db_time_converts_to_kst():
    utc = datetime(2026, 12, 1, 0, 0, 30, 999, tzinfo=UTC)
    assert db.toDbTime(utc) == "2026-12-01T09:00:30+09:00"
    with pytest.raises(ValueError):
        db.toDbTime(datetime(2026, 12, 1))


@pytest.mark.parametrize(
    "value",
    ["2026-12-01T00:00:00Z", "2026-12-01T09:00:00.123+09:00", "2026-12-01 09:00:00", "어제"],
)
def test_other_time_format_is_rejected(tmp_path, value):
    connection = db.connect(tmp_path / "news.db")
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            "INSERT INTO articles (id, url, title, collected_at) VALUES (?, ?, ?, ?)",
            ("06a87cd6e52b2d42", "u", "t", value),
        )
