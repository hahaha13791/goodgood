"""server.collect.image: og:image 찾기. 실제 사이트에는 접속하지 않는다."""

import httpx
import pytest

from server.collect import image

PAGE = "https://news.example.com/article/1"


@pytest.fixture
def serve(monkeypatch):
    """httpx.Client를 가짜 응답으로 바꾼다. 공용 주소 검사는 그대로 거친다."""
    realClient = httpx.Client

    def use(handler, publicHost=True):
        def resolve(host, port):
            address = "93.184.216.34" if publicHost else "127.0.0.1"
            return [(None, None, None, None, (address, 0))]

        monkeypatch.setattr(image.socket, "getaddrinfo", resolve)
        monkeypatch.setattr(
            image.httpx,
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
    assert image.findOgImage(PAGE) == expected


@pytest.mark.parametrize(
    "handler",
    [
        lambda request: httpx.Response(404),
        lambda request: (_ for _ in ()).throw(httpx.ReadTimeout("timeout")),
    ],
)
def test_failure_is_none(serve, handler):
    serve(handler)
    assert image.findOgImage(PAGE) is None


def test_private_address_is_blocked(serve):
    requests = []
    serve(
        lambda request: requests.append(request) or html('<meta property="og:image" content="x">'),
        publicHost=False,
    )
    assert image.findOgImage("http://localhost:8000/next") is None
    assert requests == []


def test_non_http_url_is_none():
    assert image.findOgImage("file:///C:/secret.txt") is None


def test_reads_only_page_head(serve, monkeypatch):
    monkeypatch.setattr(image, "OG_PAGE_MAX_BYTES", 100)
    late = '<meta property="og:image" content="https://img.example.com/late.jpg">'
    serve(lambda request: html("x" * 200 + late))
    assert image.findOgImage(PAGE) is None


def test_fill_images_prefers_og_image(serve):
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
    assert [a["image_url"] for a in image.fillImages(articles)] == [
        "https://img.example.com/big.jpg",
        "https://rss.example.com/thumb.jpg",
        None,
    ]


def test_redirect_to_private_address_is_blocked(monkeypatch):
    addresses = {"news.example.com": "93.184.216.34", "internal.example.com": "192.168.0.10"}
    monkeypatch.setattr(
        image.socket,
        "getaddrinfo",
        lambda host, port: [(None, None, None, None, (addresses[host], 0))],
    )
    seen = []

    def handler(request):
        seen.append(request.url.host)
        return httpx.Response(302, headers={"Location": "http://internal.example.com/admin"})

    realClient = httpx.Client
    monkeypatch.setattr(
        image.httpx,
        "Client",
        lambda **kwargs: realClient(transport=httpx.MockTransport(handler), **kwargs),
    )
    assert image.findOgImage(PAGE) is None
    assert seen == ["news.example.com"]
