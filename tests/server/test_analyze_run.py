"""server.analyzers.run: collected 기사를 분석해 analyzed·hidden으로 저장. AI는 가짜로 바꾼다."""

import json
from datetime import datetime, timedelta

import pytest

from server import db
from server.analyzers import run
from server.config import FRESH_HOURS

# 분석기의 현재 시각. 실행 날짜에 따라 기사가 만료돼 결과가 바뀌지 않도록 고정한다.
NOW = datetime(2026, 12, 2, 10, 0, tzinfo=db.KST)


class FrozenDatetime(datetime):
    """now()가 NOW를 돌려주는 datetime. run.datetime 자리에 넣는다."""

    @classmethod
    def now(cls, tz=None):
        return NOW


@pytest.fixture(autouse=True)
def frozenNow(monkeypatch):
    monkeypatch.setattr(run, "datetime", FrozenDatetime)


@pytest.fixture
def connection(tmp_path):
    connection = db.connect(tmp_path / "news.db")
    with connection:
        for n, (title, status) in enumerate(
            [
                ("서울 첫눈", "collected"),
                ("기관 표창 수상", "collected"),
                ("[광고] 패딩 할인", "collected"),
                ("이미 분석한 기사", "analyzed"),
            ]
        ):
            connection.execute(
                "INSERT INTO articles (id, url, title, collected_at, status) VALUES (?, ?, ?, ?, ?)",
                (
                    f"{n:016x}",
                    f"https://news.example.com/{n}",
                    title,
                    db.toDbTime(NOW - timedelta(hours=1)),
                    status,
                ),
            )
    return connection


def result(importance: int) -> dict:
    return {
        "category": "society",
        "object_en": "snowman",
        "object_type": "thing",
        "object_candidates": ["snow", "hat"],
        "importance": importance,
    }


def rows(connection) -> dict:
    return {
        row["title"]: dict(row) for row in connection.execute("SELECT * FROM articles ORDER BY id")
    }


def test_results_are_saved_by_importance(connection, monkeypatch):
    sent = []

    def fakeAnalyze(articles):
        sent.extend(a["title"] for a in articles)
        return {f"{0:016x}": result(4), f"{1:016x}": result(2)}

    monkeypatch.setattr(run, "analyzeArticles", fakeAnalyze)
    assert run.analyzePending(connection) == 3
    saved = rows(connection)
    assert "이미 분석한 기사" not in sent
    assert saved["서울 첫눈"]["status"] == "analyzed"
    assert saved["서울 첫눈"]["importance"] == 4
    assert json.loads(saved["서울 첫눈"]["object_candidates"]) == ["snow", "hat"]
    assert saved["기관 표창 수상"]["status"] == "hidden"
    assert saved["[광고] 패딩 할인"]["status"] == "hidden"
    assert saved["[광고] 패딩 할인"]["analyze_error"] == "규칙 [광고]"
    assert saved["[광고] 패딩 할인"]["category"] is None


def test_ai_failure_keeps_fresh_articles_for_next_time(connection, monkeypatch):
    stale = db.toDbTime(NOW - timedelta(hours=FRESH_HOURS + 1))
    fresh = db.toDbTime(NOW)
    with connection:
        connection.execute("UPDATE articles SET collected_at = ?", (fresh,))
        connection.execute(
            "UPDATE articles SET collected_at = ? WHERE id = ?", (stale, f"{1:016x}")
        )
    monkeypatch.setattr(run, "analyzeArticles", lambda articles: {})
    assert run.analyzePending(connection) == 2
    saved = rows(connection)
    assert saved["서울 첫눈"]["status"] == "collected"
    assert saved["기관 표창 수상"]["status"] == "hidden"
    assert saved["기관 표창 수상"]["analyze_error"] == "AI 분석 실패"
    assert saved["[광고] 패딩 할인"]["status"] == "hidden"


def test_stale_articles_are_hidden_without_sending(connection, monkeypatch):
    stale = db.toDbTime(NOW - timedelta(hours=FRESH_HOURS + 1))
    with connection:
        connection.execute("UPDATE articles SET collected_at = ?", (stale,))
    sent = []

    def fakeAnalyze(articles):
        sent.extend(articles)
        return {a["id"]: result(5) for a in articles}

    monkeypatch.setattr(run, "analyzeArticles", fakeAnalyze)
    assert run.analyzePending(connection) == 3
    saved = rows(connection)
    assert sent == []
    assert saved["서울 첫눈"]["status"] == "hidden"
    assert saved["서울 첫눈"]["analyze_error"] == "AI 분석 실패"
    assert saved["[광고] 패딩 할인"]["analyze_error"] == "규칙 [광고]"


def test_nothing_collected_skips_ai(connection, monkeypatch):
    connection.execute("UPDATE articles SET status = 'analyzed'")

    def fail(articles):
        raise AssertionError("부르면 안 됨")

    monkeypatch.setattr(run, "analyzeArticles", fail)
    assert run.analyzePending(connection) == 0
