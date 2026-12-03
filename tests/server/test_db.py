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


def test_connect_works_while_another_connection_writes(tmp_path):
    path = tmp_path / "news.db"
    writer = db.connect(path)
    writer.execute("BEGIN IMMEDIATE")
    reader = db.connect(path)  # 쓰기 잠금이 필요하면 5초 뒤 database is locked
    assert reader.execute("SELECT COUNT(*) FROM articles").fetchone()[0] == 0
    writer.rollback()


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


@pytest.mark.parametrize("version", [0, SCHEMA_VERSION])
def test_older_db_stops_without_change(tmp_path, monkeypatch, version):
    """버전 0인데 표가 있는 DB와, 코드 버전이 올라간 뒤의 지금 DB."""
    path = tmp_path / "news.db"
    raw = sqlite3.connect(path)
    raw.execute("CREATE TABLE articles (id TEXT PRIMARY KEY)")
    raw.execute("INSERT INTO articles VALUES ('old')")
    raw.execute(f"PRAGMA user_version = {version}")
    raw.commit()
    monkeypatch.setattr(db, "SCHEMA_VERSION", SCHEMA_VERSION + 1)
    # 다른 연결이 쓰는 중이어도 잠금 오류가 아니라 안내가 나와야 한다
    raw.execute("BEGIN IMMEDIATE")
    with pytest.raises(RuntimeError) as errorInfo:
        db.connect(path)
    raw.rollback()
    assert "news.db" in str(errorInfo.value)
    assert "옮기거나 지운" in str(errorInfo.value)
    assert raw.execute("PRAGMA user_version").fetchone()[0] == version
    assert raw.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
    assert raw.execute("SELECT * FROM articles").fetchall() == [("old",)]
    assert raw.execute("SELECT COUNT(*) FROM sqlite_master WHERE type = 'table'").fetchone()[0] == 1
    raw.close()
    path.rename(tmp_path / "moved.db")  # 거절한 연결이 닫혀야 Windows에서 옮길 수 있다


def test_connect_uses_wal(tmp_path):
    connection = db.connect(tmp_path / "news.db")
    assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_failed_creation_leaves_no_tables(tmp_path, monkeypatch):
    """표를 만들다 실패하면 아무 표도 남지 않아 다음에 다시 만들 수 있다."""
    path = tmp_path / "news.db"
    with monkeypatch.context() as patch:
        patch.setattr(db, "SCHEMA_SQL", db.SCHEMA_SQL + "CREATE TABLE 잘못된 문장;")
        with pytest.raises(sqlite3.OperationalError):
            db.connect(path)
    assert "articles" in tableNames(db.connect(path))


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
