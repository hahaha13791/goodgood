"""server.collect.naver: 네이버 검색으로 요약·발행 시각 보강.

주의: 실제 API는 부르지 않는다. 하루(25,000회)·한 달(775,000회) 한도를 넘으면 키가 막힌다.
"""

import httpx
import pytest

from server.collect import naver

TREND = [
    {
        "keyword": "첫눈",
        "trend_rank": 1,
        "title": "서울 첫눈",
        "url": "https://news.example.com/snow/1",
        "source": "예시일보",
        "image_url": "https://img.example.com/snow1.jpg",
    }
]
NAVER_JSON = {
    "items": [
        {
            "title": "서울 <b>첫눈</b> &quot;늦었다&quot;",
            "originallink": "https://news.example.com/snow/1/?utm_source=naver",
            "link": "https://n.news.naver.com/article/1",
            "description": "올해 <b>첫눈</b>이 내렸다 &amp; 쌓였다",
            "pubDate": "Tue, 01 Dec 2026 09:30:00 +0900",
        },
        {
            "title": "다른 <b>첫눈</b> 기사",
            "originallink": "",
            "link": "https://n.news.naver.com/article/2",
            "description": "요약",
            "pubDate": "Tue, 01 Dec 2026 08:00:00 +0900",
        },
        {
            "title": "세 번째는 넘쳐서 안 들어간다",
            "originallink": "https://news.example.com/snow/3",
            "link": "",
            "description": "",
            "pubDate": "",
        },
    ]
}


def useNaver(monkeypatch, handler) -> list:
    """키를 넣고 httpx.get을 가짜 응답으로 바꾼다. 요청을 모아 돌려준다."""
    monkeypatch.setenv("NAVER_CLIENT_ID", "id")
    monkeypatch.setenv("NAVER_CLIENT_SECRET", "secret")
    requests = []

    def record(request):
        requests.append(request)
        return handler(request)

    client = httpx.Client(transport=httpx.MockTransport(record))
    monkeypatch.setattr(naver.httpx, "get", lambda url, **kwargs: client.get(url, **kwargs))
    monkeypatch.setattr(naver.time, "sleep", lambda seconds: None)
    return requests


def test_enrich_fills_and_tops_up(monkeypatch):
    requests = useNaver(monkeypatch, lambda request: httpx.Response(200, json=NAVER_JSON))
    articles = naver.enrichArticles(TREND)
    assert articles[0] == {
        **TREND[0],
        "summary": "올해 첫눈이 내렸다 & 쌓였다",
        "published_at": "2026-12-01T09:30:00+09:00",
    }
    # 키워드당 2건이 되도록 네이버 기사 하나만 더한다
    assert articles[1:] == [
        {
            "keyword": "첫눈",
            "trend_rank": 1,
            "source": None,
            "url": "https://n.news.naver.com/article/2",
            "title": "다른 첫눈 기사",
            "summary": "요약",
            "published_at": "2026-12-01T08:00:00+09:00",
            "image_url": None,
        }
    ]
    assert requests[0].headers["X-NCP-APIGW-API-KEY-ID"] == "id"
    assert requests[0].headers["X-NCP-APIGW-API-KEY"] == "secret"
    assert requests[0].url.params["query"] == "첫눈"


def test_no_key_skips(monkeypatch):
    monkeypatch.delenv("NAVER_CLIENT_ID", raising=False)
    monkeypatch.delenv("NAVER_CLIENT_SECRET", raising=False)
    assert naver.enrichArticles(TREND) == TREND


@pytest.mark.parametrize(
    "handler",
    [
        lambda request: httpx.Response(401),
        lambda request: httpx.Response(200, content=b"not json"),
        lambda request: httpx.Response(200, json={"errorMessage": "x"}),
        lambda request: (_ for _ in ()).throw(httpx.ReadTimeout("timeout")),
    ],
)
def test_failure_keeps_articles(monkeypatch, caplog, handler):
    useNaver(monkeypatch, handler)
    assert naver.enrichArticles(TREND) == TREND
    assert "네이버 검색 실패" in caplog.text


def test_quota_exceeded_stops_calling(monkeypatch, caplog):
    requests = useNaver(monkeypatch, lambda request: httpx.Response(429))
    second = {**TREND[0], "keyword": "반도체", "url": "https://news.example.com/chip/1"}
    assert naver.enrichArticles([TREND[0], second]) == [TREND[0], second]
    assert len(requests) == 1
    assert "한도 초과" in caplog.text


def test_waits_between_calls(monkeypatch):
    useNaver(monkeypatch, lambda request: httpx.Response(200, json={"items": []}))
    waits = []
    monkeypatch.setattr(naver.time, "sleep", waits.append)
    second = {**TREND[0], "keyword": "반도체"}
    naver.enrichArticles([TREND[0], second])
    assert waits == [naver.NAVER_MIN_INTERVAL_SEC]
