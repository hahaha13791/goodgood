"""server.selector: /next 후보 조건과 순서."""

from datetime import datetime, timedelta

import pytest

from server import db
from server.db import KST, toDbTime
from server.selector import pickNext

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=KST)


def ago(**delta) -> str:
    return toDbTime(NOW - timedelta(**delta))


@pytest.fixture
def connection(tmp_path):
    return db.connect(tmp_path / "news.db")


def addArticle(connection, articleId: str, **values) -> None:
    row = {
        "id": articleId,
        "url": f"https://example.com/{articleId}",
        "title": "제목",
        "collected_at": ago(hours=1),
        "status": "ready",
        "category": "society",
        "object_en": "snow",
        "importance": 3,
        "frame_dir": f"generated/frames/{articleId}",
        **values,
    }
    columns = ", ".join(row)
    marks = ", ".join("?" * len(row))
    with connection:
        connection.execute(f"INSERT INTO articles ({columns}) VALUES ({marks})", list(row.values()))


def addView(connection, articleId: str, shownCount=0, lastShownAt=None, openedAt=None) -> None:
    with connection:
        connection.execute(
            "INSERT INTO article_views VALUES (?, ?, ?, ?)",
            (articleId, shownCount, lastShownAt, openedAt),
        )


def test_returns_next_item(connection):
    addArticle(connection, "06a87cd6e52b2d42", object_candidates='["road"]')
    item = pickNext(connection, NOW)
    assert item.id == "06a87cd6e52b2d42"
    assert item.frames_url == "/frames/06a87cd6e52b2d42/"
    assert item.object_candidates == ["road"]


def test_no_candidate_returns_none(connection):
    addArticle(connection, "0000000000000001", status="analyzed")
    addArticle(connection, "0000000000000002", status="hidden")
    addArticle(connection, "0000000000000003", collected_at=ago(hours=25))
    assert pickNext(connection, NOW) is None


def test_opened_article_is_excluded(connection):
    addArticle(connection, "0000000000000001")
    addView(connection, "0000000000000001", openedAt=ago(days=1))
    assert pickNext(connection, NOW) is None


def test_shown_cooldown_and_max(connection):
    addArticle(connection, "0000000000000001")
    addView(connection, "0000000000000001", shownCount=1, lastShownAt=ago(minutes=59))
    assert pickNext(connection, NOW) is None
    assert pickNext(connection, NOW + timedelta(minutes=1)).id == "0000000000000001"

    addArticle(connection, "0000000000000002")
    addView(connection, "0000000000000002", shownCount=3, lastShownAt=ago(days=1))
    with connection:
        connection.execute("DELETE FROM article_views WHERE id = '0000000000000001'")
        connection.execute("DELETE FROM articles WHERE id = '0000000000000001'")
    assert pickNext(connection, NOW) is None


@pytest.mark.parametrize(
    ("winner", "loser"),
    [
        ({"importance": 3}, {"importance": 5, "shown": True}),
        ({"importance": 5}, {"importance": 4}),
        ({"trend_rank": 1}, {"trend_rank": 2}),
        ({"trend_rank": 9}, {"trend_rank": None}),
        ({"published_at": ago(hours=1)}, {"published_at": ago(hours=2)}),
        ({"published_at": ago(hours=9)}, {"published_at": None}),
    ],
)
def test_order(connection, winner, loser):
    for articleId, values in (("0000000000000001", loser), ("0000000000000002", winner)):
        values = dict(values)
        shown = values.pop("shown", False)
        addArticle(connection, articleId, **values)
        if shown:
            addView(connection, articleId, shownCount=1, lastShownAt=ago(hours=2))
    assert pickNext(connection, NOW).id == "0000000000000002"
