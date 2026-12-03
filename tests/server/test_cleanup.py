"""server.cleanup: 오래된 기사와 보여줌 기록을 함께 지운다."""

from datetime import datetime, timedelta

import pytest

from server import db
from server.cleanup import deleteOldArticles
from server.config import ARTICLE_KEEP_DAYS

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=db.KST)
OLD_ID = f"{1:016x}"
KEPT_ID = f"{2:016x}"


@pytest.fixture
def connection(tmp_path):
    """기간이 1초 지난 기사와 딱 기간만큼 된 기사. 둘 다 보여줌 기록이 있다."""
    connection = db.connect(tmp_path / "news.db")
    keepSince = NOW - timedelta(days=ARTICLE_KEEP_DAYS)
    with connection:
        for articleId, collectedAt in (
            (OLD_ID, keepSince - timedelta(seconds=1)),
            (KEPT_ID, keepSince),
        ):
            connection.execute(
                "INSERT INTO articles (id, url, title, collected_at) VALUES (?, 'u', 't', ?)",
                (articleId, db.toDbTime(collectedAt)),
            )
            connection.execute("INSERT INTO article_views (id) VALUES (?)", (articleId,))
    return connection


def ids(connection, table: str) -> list[str]:
    return [row["id"] for row in connection.execute(f"SELECT id FROM {table} ORDER BY id")]


def test_deletes_old_article_with_its_views(connection):
    assert deleteOldArticles(connection, NOW) == 1
    assert ids(connection, "articles") == [KEPT_ID]
    assert ids(connection, "article_views") == [KEPT_ID]


def test_db_error_deletes_nothing_and_does_not_raise(connection):
    """기사 지우기에서 오류가 나면 먼저 지운 보여줌 기록도 되돌아온다."""
    connection.execute(
        "CREATE TRIGGER block BEFORE DELETE ON articles BEGIN SELECT RAISE(ABORT, 'x'); END"
    )
    assert deleteOldArticles(connection, NOW) == 0
    assert ids(connection, "articles") == [OLD_ID, KEPT_ID]
    assert ids(connection, "article_views") == [OLD_ID, KEPT_ID]
