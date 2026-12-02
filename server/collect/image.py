"""기사 대표 사진 주소를 기사 페이지의 og:image에서 찾는다.

Google RSS 사진은 300px 안팎 썸네일이라 og:image(보통 1000px 이상)를 먼저 쓰고, 못 찾을 때만 RSS 사진을 쓴다.
사진 자체는 받지 않는다. 주소만 넘기면 C가 받는다.
"""

import ipaddress
import logging
import socket
from urllib.parse import urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup

from server.config import HTTP_TIMEOUT_SEC, OG_IMAGE_SKIP_WORDS, OG_PAGE_MAX_BYTES

logger = logging.getLogger(__name__)


class BlockedAddressError(Exception):
    """공용 인터넷이 아닌 주소(사설망·로컬)로 가는 요청."""


def checkPublicHost(request: httpx.Request) -> None:
    """요청마다(리다이렉트 포함) 호스트가 공용 주소인지 본다. 기사 주소로 내부망을 찌르지 못하게."""
    # shortcut: 확인 뒤 DNS 답이 바뀌는 경우(DNS rebinding)는 못 막는다, 외부에서 주소를 받게 되면 보강
    host = request.url.host
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as error:
        raise BlockedAddressError(f"주소를 찾지 못함: {host}") from error
    for info in infos:
        if not ipaddress.ip_address(info[4][0]).is_global:
            raise BlockedAddressError(f"공용 주소가 아님: {host}")


def readPageHead(url: str) -> bytes:
    """기사 페이지 앞부분(OG_PAGE_MAX_BYTES까지)만 받는다."""
    hooks = {"request": [checkPublicHost]}
    client = httpx.Client(timeout=HTTP_TIMEOUT_SEC, follow_redirects=True, event_hooks=hooks)
    with client, client.stream("GET", url) as response:
        response.raise_for_status()
        data = b""
        for chunk in response.iter_bytes():
            data += chunk
            if len(data) >= OG_PAGE_MAX_BYTES:
                break
    return data[:OG_PAGE_MAX_BYTES]


def findOgImage(pageUrl: str) -> str | None:
    """기사 페이지의 og:image 주소. 없거나 못 받거나 로고·기본 그림이면 None."""
    if urlsplit(pageUrl).scheme not in ("http", "https"):
        return None
    try:
        data = readPageHead(pageUrl)
    except (httpx.HTTPError, BlockedAddressError) as error:
        logger.info("og:image 찾기 실패 (%s): %s", pageUrl, error)
        return None
    soup = BeautifulSoup(data, "html.parser")
    tag = soup.find("meta", attrs={"property": "og:image"}) or soup.find(
        "meta", attrs={"name": "og:image"}
    )
    content = (tag.get("content") or "").strip() if tag else ""
    if not content:
        return None
    imageUrl = urljoin(pageUrl, content)
    parts = urlsplit(imageUrl)
    if parts.scheme not in ("http", "https"):
        return None
    if any(word in parts.path.lower() for word in OG_IMAGE_SKIP_WORDS):
        return None
    return imageUrl


def fillImages(articles: list[dict]) -> list[dict]:
    """모든 기사의 image_url을 og:image로 바꾼다. 못 찾으면 RSS 사진(없으면 None)을 그대로 둔다."""
    return [
        {**article, "image_url": findOgImage(article["url"]) or article.get("image_url")}
        for article in articles
    ]
