"""server.collect.naver: 기사가 모자랄 때 네이버 뉴스 검색으로 채우기.

주의: 실제 API는 부르지 않는다. 하루(25,000회)·한 달(775,000회) 한도를 넘으면 키가 막힌다.
"""

import httpx
import pytest

from server import config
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
    # config 값을 조정해도 깨지지 않게 테스트가 가정하는 값으로 고정한다
    monkeypatch.setattr(naver, "ARTICLES_PER_KEYWORD", 2)
    return requests


SECOND = {
    **TREND[0],
    "keyword": "반도체",
    "trend_rank": 2,
    "url": "https://news.example.com/chip/1",
}


def test_fill_adds_new_naver_articles(monkeypatch):
    requests = useNaver(monkeypatch, lambda request: httpx.Response(200, json=NAVER_JSON))
    articles = naver.fillArticles(TREND)
    assert articles[0] == TREND[0]
    # 첫 네이버 기사는 트렌드 기사와 같은 주소(utm만 다름)라 빼고 다음 2건을 더한다
    assert articles[1:] == [
        {
            "keyword": "첫눈",
            "trend_rank": 1,
            "source": None,
            "image_url": None,
            "url": "https://n.news.naver.com/article/2",
            "title": "다른 첫눈 기사",
            "summary": "요약",
            "published_at": "2026-12-01T08:00:00+09:00",
        },
        {
            "keyword": "첫눈",
            "trend_rank": 1,
            "source": None,
            "image_url": None,
            "url": "https://news.example.com/snow/3",
            "title": "세 번째는 넘쳐서 안 들어간다",
            "summary": "",
            "published_at": None,
        },
    ]
    assert requests[0].headers["X-NCP-APIGW-API-KEY-ID"] == "id"
    assert requests[0].headers["X-NCP-APIGW-API-KEY"] == "secret"
    assert requests[0].url.params["query"] == "첫눈"


def test_enough_articles_skips_search(monkeypatch):
    requests = useNaver(monkeypatch, lambda request: httpx.Response(200, json=NAVER_JSON))
    monkeypatch.setattr(naver, "COLLECT_TARGET", 1)
    assert naver.fillArticles(TREND) == TREND
    assert requests == []


def test_default_config_fills_shortage(monkeypatch):
    requests = useNaver(monkeypatch, lambda request: httpx.Response(200, json=NAVER_JSON))
    for name in ("ARTICLES_PER_KEYWORD", "COLLECT_TARGET"):
        monkeypatch.setattr(naver, name, getattr(config, name))
    # 외국어 키워드 하나가 빠져 9건만 남은 수집
    articles = [
        {**TREND[0], "keyword": f"키워드{n}", "trend_rank": n, "url": f"https://example.com/{n}"}
        for n in range(1, 10)
    ]
    filled = naver.fillArticles(articles)
    # 모자란 1건을 1위 키워드의 네이버 기사로 채우고, 더 검색하지 않는다
    assert filled[:9] == articles and len(filled) == 10
    assert filled[9]["keyword"] == "키워드1"
    assert [request.url.params["query"] for request in requests] == ["키워드1"]


def test_fill_stops_at_target(monkeypatch):
    useNaver(monkeypatch, lambda request: httpx.Response(200, json=NAVER_JSON))
    monkeypatch.setattr(naver, "COLLECT_TARGET", 2)
    assert len(naver.fillArticles(TREND)) == 2


def test_fill_takes_turns_until_target(monkeypatch):
    def byQuery(request):
        query = request.url.params["query"]
        items = [
            {"title": f"{query} 기사 {n}", "originallink": f"https://n.example.com/{query}/{n}"}
            for n in range(10)
        ]
        return httpx.Response(200, json={"items": items})

    requests = useNaver(monkeypatch, byQuery)
    monkeypatch.setattr(naver, "ARTICLES_PER_KEYWORD", 1)
    monkeypatch.setattr(naver, "COLLECT_TARGET", 10)
    second = {**SECOND, "trend_rank": 2}
    third = {**SECOND, "keyword": "환율", "trend_rank": 3, "url": "https://news.example.com/won/1"}
    articles = naver.fillArticles([TREND[0], second, third])
    # 키워드가 3개뿐이어도 순위 순으로 한 건씩 돌아가며 10건을 채우고, 검색은 키워드마다 한 번이다
    assert len(articles) == 10
    assert [a["keyword"] for a in articles[3:]] == ["첫눈", "반도체", "환율"] * 2 + ["첫눈"]
    assert [request.url.params["query"] for request in requests] == ["첫눈", "반도체", "환율"]


def test_fill_searches_only_needed(monkeypatch):
    requests = useNaver(monkeypatch, lambda request: httpx.Response(200, json=NAVER_JSON))
    full = [TREND[0], {**TREND[0], "url": "https://news.example.com/snow/9"}]
    second = [SECOND, {**SECOND, "url": "https://news.example.com/chip/9"}]
    monkeypatch.setattr(naver, "COLLECT_TARGET", 5)
    articles = naver.fillArticles(second + full)
    # 1건만 모자라면 순위 1위(첫눈)에 얹고, 반도체는 검색하지 않는다
    assert [request.url.params["query"] for request in requests] == ["첫눈"]
    assert [a["keyword"] for a in articles[4:]] == ["첫눈"]


def test_short_keyword_is_filled_first(monkeypatch):
    requests = useNaver(monkeypatch, lambda request: httpx.Response(200, json=NAVER_JSON))
    full = [TREND[0], {**TREND[0], "url": "https://news.example.com/snow/9"}]
    monkeypatch.setattr(naver, "COLLECT_TARGET", 5)
    articles = naver.fillArticles(full + [SECOND])
    # 외국어 기사가 빠져 1건인 반도체(2위)를 순위가 낮아도 먼저 채우고, 남은 1건은 1위(첫눈)에 얹는다
    assert [request.url.params["query"] for request in requests] == ["반도체", "첫눈"]
    assert [a["keyword"] for a in articles[3:]] == ["반도체", "첫눈"]


def test_no_key_skips(monkeypatch):
    monkeypatch.delenv("NAVER_CLIENT_ID", raising=False)
    monkeypatch.delenv("NAVER_CLIENT_SECRET", raising=False)
    assert naver.fillArticles(TREND) == TREND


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
    assert naver.fillArticles(TREND) == TREND
    assert "네이버 검색 실패" in caplog.text


def test_quota_exceeded_stops_calling(monkeypatch, caplog):
    requests = useNaver(monkeypatch, lambda request: httpx.Response(429))
    assert naver.fillArticles([TREND[0], SECOND]) == [TREND[0], SECOND]
    assert len(requests) == 1
    assert "한도 초과" in caplog.text


def test_waits_between_calls(monkeypatch):
    useNaver(monkeypatch, lambda request: httpx.Response(200, json={"items": []}))
    waits = []
    monkeypatch.setattr(naver.time, "sleep", waits.append)
    naver.fillArticles([TREND[0], SECOND])
    assert waits == [naver.NAVER_MIN_INTERVAL_SEC]


def test_broken_items_are_skipped(monkeypatch):
    broken = {
        "items": [
            {"originallink": "https://news.example.com/no-title"},
            {"title": "주소 없는 기사"},
            "문자열 항목",
            {
                "title": "<b>멀쩡한</b> 기사",
                "link": "https://news.example.com/ok",
                "description": None,
            },
        ]
    }
    useNaver(monkeypatch, lambda request: httpx.Response(200, json=broken))
    assert naver.searchNaver("첫눈") == [
        {
            "url": "https://news.example.com/ok",
            "title": "멀쩡한 기사",
            "summary": "",
            "published_at": None,
        }
    ]


def test_items_not_list_is_empty(monkeypatch):
    useNaver(monkeypatch, lambda request: httpx.Response(200, json={"items": "x"}))
    assert naver.searchNaver("첫눈") == []


def test_foreign_naver_articles_are_not_added(monkeypatch):
    foreign = {
        "items": [
            {"title": "LeBron James dunk", "link": "https://news.example.com/en"},
            {"title": "巴菲特 每日市场简报", "link": "https://news.example.com/zh"},
            {"title": "<b>첫눈</b> 소식", "link": "https://news.example.com/ko"},
        ]
    }
    useNaver(monkeypatch, lambda request: httpx.Response(200, json=foreign))
    articles = naver.fillArticles(TREND)
    assert [a["url"] for a in articles[1:]] == ["https://news.example.com/ko"]


def test_wrong_types_and_bad_urls_are_skipped(monkeypatch):
    mixed = {
        "items": [
            {"title": 123, "link": "https://news.example.com/number-title"},
            {"title": ["목록 제목"], "link": "https://news.example.com/list-title"},
            {"title": "주소가 숫자", "link": 42},
            {"title": "자바스크립트 주소", "link": "javascript:alert(1)"},
            {"title": "호스트 없는 주소", "link": "https://"},
            {"title": "포트가 이상한 주소", "link": "https://news.example.com:99999/x"},
            {
                "title": "요약·시각이 이상한 정상 기사",
                "link": "https://news.example.com/ok",
                "description": ["목록"],
                "pubDate": 20261201,
            },
        ]
    }
    useNaver(monkeypatch, lambda request: httpx.Response(200, json=mixed))
    assert naver.searchNaver("첫눈") == [
        {
            "url": "https://news.example.com/ok",
            "title": "요약·시각이 이상한 정상 기사",
            "summary": "",
            "published_at": None,
        }
    ]
