"""server.collect.page: 기사 페이지에서 사진·요약·발행 시각 읽기. 실제 사이트에는 접속하지 않는다."""

import httpx
import pytest

from server.collect import page

PAGE = "https://news.example.com/article/1"


@pytest.fixture
def serve(monkeypatch):
    """httpx.Client를 가짜 응답으로 바꾼다. 공용 주소 검사는 그대로 거친다."""
    realClient = httpx.Client

    def use(handler, publicHost=True):
        def resolve(host, port):
            address = "93.184.216.34" if publicHost else "127.0.0.1"
            return [(None, None, None, None, (address, 0))]

        monkeypatch.setattr(page.socket, "getaddrinfo", resolve)
        monkeypatch.setattr(
            page.httpx,
            "Client",
            lambda **kwargs: realClient(transport=httpx.MockTransport(handler), **kwargs),
        )

    return use


def html(head: str) -> httpx.Response:
    return httpx.Response(200, text=f"<html><head>{head}</head><body>본문</body></html>")


@pytest.mark.parametrize(
    ("head", "expected"),
    [
        (
            '<meta property="og:image" content="https://img.example.com/a.jpg">',
            "https://img.example.com/a.jpg",
        ),
        ('<meta name="og:image" content=" /img/b.png ">', "https://news.example.com/img/b.png"),
        ('<meta property="og:image" content="">', None),
        ('<meta property="og:image" content="data:image/png;base64,AAAA">', None),
        ("<title>사진 없음</title>", None),
        ('<meta property="og:image" content="https://img.example.com/common/Logo_og.png">', None),
        ('<meta property="og:image" content="/images/og_default.jpg">', None),
    ],
)
def test_find_og_image(serve, head, expected):
    serve(lambda request: html(head))
    assert page.readPageMeta(PAGE)["image_url"] == expected


@pytest.mark.parametrize(
    "handler",
    [
        lambda request: httpx.Response(404),
        lambda request: (_ for _ in ()).throw(httpx.ReadTimeout("timeout")),
    ],
)
def test_failure_is_none(serve, handler):
    serve(handler)
    assert page.readPageMeta(PAGE)["image_url"] is None


def test_private_address_is_blocked(serve):
    requests = []
    serve(
        lambda request: requests.append(request) or html('<meta property="og:image" content="x">'),
        publicHost=False,
    )
    assert page.readPageMeta("http://localhost:8000/next")["image_url"] is None
    assert requests == []


def test_non_http_url_is_none():
    assert page.readPageMeta("file:///C:/secret.txt")["image_url"] is None


def test_reads_only_page_head(serve, monkeypatch):
    monkeypatch.setattr(page, "OG_PAGE_MAX_BYTES", 100)
    late = '<meta property="og:image" content="https://img.example.com/late.jpg">'
    serve(lambda request: html("x" * 200 + late))
    assert page.readPageMeta(PAGE)["image_url"] is None


def test_fill_prefers_og_image(serve):
    pages = {
        "/has-og": html('<meta property="og:image" content="https://img.example.com/big.jpg">'),
        "/no-og": html("<title>사진 없음</title>"),
    }
    serve(lambda request: pages[request.url.path])
    base = "https://news.example.com"
    articles = [
        {"url": f"{base}/has-og", "image_url": "https://rss.example.com/thumb.jpg"},
        {"url": f"{base}/no-og", "image_url": "https://rss.example.com/thumb.jpg"},
        {"url": f"{base}/no-og", "image_url": None},
    ]
    assert [a["image_url"] for a in page.fillFromPage(articles)] == [
        "https://img.example.com/big.jpg",
        "https://rss.example.com/thumb.jpg",
        None,
    ]


def test_redirect_to_private_address_is_blocked(monkeypatch):
    addresses = {"news.example.com": "93.184.216.34", "internal.example.com": "192.168.0.10"}
    monkeypatch.setattr(
        page.socket,
        "getaddrinfo",
        lambda host, port: [(None, None, None, None, (addresses[host], 0))],
    )
    seen = []

    def handler(request):
        seen.append(request.url.host)
        return httpx.Response(302, headers={"Location": "http://internal.example.com/admin"})

    realClient = httpx.Client
    monkeypatch.setattr(
        page.httpx,
        "Client",
        lambda **kwargs: realClient(transport=httpx.MockTransport(handler), **kwargs),
    )
    assert page.readPageMeta(PAGE)["image_url"] is None
    assert seen == ["news.example.com"]


@pytest.mark.parametrize(
    ("head", "expected"),
    [
        (
            '<meta property="article:published_time" content="2026-12-01T22:00:01+09:00">',
            "2026-12-01T22:00:01+09:00",
        ),
        (
            '<meta property="article:published_time" content="2026-12-01T07:11:43.423Z">',
            "2026-12-01T16:11:43+09:00",
        ),
        (
            '<script type="application/ld+json">{"@graph": [{"@type": "WebPage"},'
            ' {"@type": "NewsArticle", "datePublished": "2026-11-30T18:19:58+09:00"}]}</script>',
            "2026-11-30T18:19:58+09:00",
        ),
        (
            '<script type="application/ld+json">[{"datePublished": "2026-12-01 16:52:47"}]</script>',
            "2026-12-01T16:52:47+09:00",
        ),
        ('<script type="application/ld+json">{broken</script>', None),
        ("<title>시각 없음</title>", None),
    ],
)
def test_published_at(serve, head, expected):
    serve(lambda request: html(head))
    assert page.readPageMeta(PAGE)["published_at"] == expected


@pytest.mark.parametrize(
    ("head", "expected"),
    [
        (
            '<meta property="og:description" content=" 첫눈이 &quot;늦게&quot; 왔다 ">',
            '첫눈이 "늦게" 왔다',
        ),
        ('<meta name="description" content="일반 설명">', "일반 설명"),
        ("<title>요약 없음</title>", None),
    ],
)
def test_summary(serve, head, expected):
    serve(lambda request: html(head))
    assert page.readPageMeta(PAGE)["summary"] == expected


def test_fill_keeps_existing_summary_and_time(serve):
    head = (
        '<meta property="og:description" content="페이지 요약">'
        '<meta property="article:published_time" content="2026-12-01T09:00:00+09:00">'
    )
    serve(lambda request: html(head))
    naverArticle = {
        "url": PAGE,
        "summary": "네이버 요약",
        "published_at": "2026-12-01T08:00:00+09:00",
    }
    rssArticle = {"url": PAGE, "image_url": None}
    filled = page.fillFromPage([naverArticle, rssArticle])
    assert (filled[0]["summary"], filled[0]["published_at"]) == (
        "네이버 요약",
        "2026-12-01T08:00:00+09:00",
    )
    assert (filled[1]["summary"], filled[1]["published_at"]) == (
        "페이지 요약",
        "2026-12-01T09:00:00+09:00",
    )


def test_fill_failed_page_keeps_article(serve):
    serve(lambda request: httpx.Response(403))
    filled = page.fillFromPage([{"url": PAGE, "image_url": "https://rss.example.com/t.jpg"}])
    assert filled == [
        {
            "url": PAGE,
            "image_url": "https://rss.example.com/t.jpg",
            "summary": "",
            "published_at": None,
        }
    ]
