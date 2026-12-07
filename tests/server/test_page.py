"""server.collect.page: 기사 페이지에서 사진·요약·발행 시각 읽기. 실제 사이트에는 접속하지 않는다."""

import httpcore
import httpx
import pytest

from server.collect import page

PAGE = "https://news.example.com/article/1"


@pytest.fixture
def serve(monkeypatch):
    """페이지 클라이언트의 연결을 가짜 응답으로 바꾼다. 주소 검사는 PublicOnlyBackend 테스트에서 따로 본다."""

    def use(handler):
        monkeypatch.setattr(
            page,
            "makeClient",
            lambda: httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True),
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
        (
            '<meta property="og:image" content="https://ssl.pstatic.net/static.news/image/news/'
            'ogtag/navernews_800x420_20221201.jpg">',
            None,
        ),
        (
            '<meta property="og:image" content="https://imgnews.pstatic.net/image/001/2026/12/07/a.jpg">',
            "https://imgnews.pstatic.net/image/001/2026/12/07/a.jpg",
        ),
        (
            '<meta property="og:image" content="https://images.publisher.example/photo/ogtag-election.jpg">',
            "https://images.publisher.example/photo/ogtag-election.jpg",
        ),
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


def test_one_broken_article_does_not_stop_others(serve, monkeypatch):
    serve(
        lambda request: html('<meta property="og:image" content="https://img.example.com/a.jpg">')
    )
    realRead = page.readPageMeta

    def readOrBreak(url):
        if "broken" in url:
            raise UnicodeError("이상한 호스트 이름")
        return realRead(url)

    monkeypatch.setattr(page, "readPageMeta", readOrBreak)
    articles = [
        {"url": "https://broken.example.com/1", "image_url": "https://rss.example.com/t.jpg"},
        {"url": PAGE, "image_url": None},
    ]
    filled = page.fillFromPage(articles)
    assert filled[0]["image_url"] == "https://rss.example.com/t.jpg"
    assert filled[1]["image_url"] == "https://img.example.com/a.jpg"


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


def fakeDns(monkeypatch, answers):
    """socket.getaddrinfo를 가짜로. 물어본 호스트를 기록한다."""
    asked = []

    def resolve(host, port, type=0):
        asked.append(host)
        return [(None, None, None, None, (address, port)) for address in answers[host]]

    monkeypatch.setattr(page.socket, "getaddrinfo", resolve)
    return asked


@pytest.mark.parametrize(
    "answers",
    [
        ["127.0.0.1"],
        ["192.168.0.10"],
        ["10.0.0.5"],
        ["169.254.169.254"],
        ["::1"],
        ["93.184.216.34", "10.0.0.5"],
    ],
)
def test_private_address_is_blocked_before_connecting(monkeypatch, answers):
    fakeDns(monkeypatch, {"news.example.com": answers})
    connected = []
    monkeypatch.setattr(
        page.socket, "create_connection", lambda *args, **kwargs: connected.append(args)
    )
    with pytest.raises(page.BlockedAddressError):
        page.PublicOnlyBackend().connect_tcp("news.example.com", 443)
    assert connected == []


def test_connects_to_the_checked_ip(monkeypatch):
    # 검사에 쓴 DNS 답 그대로 연결한다. DNS는 한 번만 물으므로 그 사이 답이 바뀔 틈이 없다.
    asked = fakeDns(monkeypatch, {"news.example.com": ["93.184.216.34"]})
    connected = []

    def record(address, *args, **kwargs):
        connected.append(address)
        raise OSError("여기서 멈춤")

    monkeypatch.setattr(page.socket, "create_connection", record)
    with pytest.raises(httpcore.ConnectError):
        page.PublicOnlyBackend().connect_tcp("news.example.com", 443)
    assert connected == [("93.184.216.34", 443)]
    assert asked == ["news.example.com"]


def test_unknown_host_is_blocked(monkeypatch):
    def fail(*args, **kwargs):
        raise page.socket.gaierror("없음")

    monkeypatch.setattr(page.socket, "getaddrinfo", fail)
    with pytest.raises(page.BlockedAddressError):
        page.resolvePublicAddress("nope.invalid", 443)


def test_client_uses_public_only_backend():
    client = page.makeClient()
    assert isinstance(client._transport._pool._network_backend, page.PublicOnlyBackend)
    assert client.trust_env is False


def test_localhost_page_is_blocked_for_real():
    # 실제 DNS로 localhost를 조회해 막히는지. 연결은 하지 않는다.
    assert page.readPageMeta("http://localhost:8000/health") == {
        "image_url": None,
        "summary": None,
        "published_at": None,
    }
