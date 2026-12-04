"""server.collect.trends: 저장해 둔 RSS 샘플로 키워드·순위·기사 뽑기."""

from pathlib import Path

import httpx
import pytest

from server.collect import trends

SAMPLE = (Path(__file__).parent / "data" / "trends_kr.xml").read_bytes()


def test_parse_sample(monkeypatch):
    monkeypatch.setattr(trends, "ARTICLES_PER_KEYWORD", 2)
    articles = trends.parseTrends(SAMPLE)
    assert [(a["keyword"], a["trend_rank"], a["url"]) for a in articles] == [
        ("첫눈", 1, "https://news.example.com/snow/1"),
        ("첫눈", 1, "https://news.example.com/snow/2"),
        ("반도체 수출", 2, "https://news.example.com/chip/1"),
        # aws(3위)는 외국어 기사만 있어 빠지고, 섞인 키워드는 영어 기사만 빠진다
        ("섞인 키워드", 4, "https://news.example.com/mix/2"),
    ]
    assert articles[0] == {
        "keyword": "첫눈",
        "trend_rank": 1,
        "title": '서울 첫눈 "평년보다 일주일 늦어"',
        "url": "https://news.example.com/snow/1",
        "source": "예시일보",
        "image_url": "https://img.example.com/snow1.jpg",
    }
    assert articles[1]["image_url"] is None


def test_top_keywords_limit(monkeypatch):
    monkeypatch.setattr(trends, "TOP_KEYWORDS", 1)
    assert {a["keyword"] for a in trends.parseTrends(SAMPLE)} == {"첫눈"}


@pytest.mark.parametrize(
    "handler",
    [
        lambda request: httpx.Response(503),
        lambda request: httpx.Response(200, content=b"<rss><broken"),
        lambda request: (_ for _ in ()).throw(httpx.ConnectTimeout("timeout")),
    ],
)
def test_fetch_failure_is_empty_list(monkeypatch, caplog, handler):
    client = httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(trends.httpx, "get", lambda url, **kwargs: client.get(url))
    assert trends.fetchTrends() == []
    assert "트렌드 RSS 수집 실패" in caplog.text


def test_fetch_success(monkeypatch):
    monkeypatch.setattr(trends, "ARTICLES_PER_KEYWORD", 2)
    client = httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, content=SAMPLE))
    )
    monkeypatch.setattr(trends.httpx, "get", lambda url, **kwargs: client.get(url))
    assert len(trends.fetchTrends()) == 4


@pytest.mark.parametrize(
    ("text", "ratio"),
    [("서울 첫눈", 1.0), ("AWS 발표", 0.4), ("LeBron dunk", 0.0), ("", 0.0)],
)
def test_hangul_ratio(text, ratio):
    assert trends.hangulRatio(text) == ratio
