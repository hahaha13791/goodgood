"""기사 페이지 앞부분의 메타 정보로 대표 사진 주소, 요약, 발행 시각을 채운다.

- 사진: Google RSS 사진은 300px 안팎 썸네일이라 og:image(보통 1000px 이상)를 먼저 쓰고, 못 찾을 때만 RSS 사진을 쓴다.
  사진 자체는 받지 않는다. 주소만 넘기면 C가 받는다.
- 요약·발행 시각: Google 기사와 네이버 검색 결과는 언론사가 거의 겹치지 않아서 기사 페이지에서 읽는다.
  og:description, article:published_time, 없으면 ld+json의 datePublished.
"""

import ipaddress
import json
import logging
import socket
from urllib.parse import urljoin, urlsplit

import httpcore
import httpx
from bs4 import BeautifulSoup

from server.collect.normalize import parseTime
from server.config import (
    HTTP_TIMEOUT_SEC,
    OG_IMAGE_SKIP_PREFIXES,
    OG_IMAGE_SKIP_WORDS,
    OG_PAGE_MAX_BYTES,
)

logger = logging.getLogger(__name__)


class BlockedAddressError(Exception):
    """공용 인터넷이 아닌 주소(사설망·로컬)로 가는 연결."""


def resolvePublicAddress(host: str, port: int) -> str:
    """호스트를 한 번 조회해 모든 답이 공용 주소일 때만 첫 IP를 돌려준다. 아니면 BlockedAddressError."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError) as error:
        raise BlockedAddressError(f"주소를 찾지 못함: {host}") from error
    addresses = [info[4][0] for info in infos]
    if not addresses or not all(ipaddress.ip_address(a).is_global for a in addresses):
        raise BlockedAddressError(f"공용 주소가 아님: {host}")
    return addresses[0]


class PublicOnlyBackend(httpcore.SyncBackend):
    """TCP 연결 직전에 주소를 검사하고, 검사한 그 IP로 연결한다(리다이렉트 포함 모든 연결).

    검사와 연결이 같은 DNS 답을 쓰므로, 그 사이 답이 바뀌는 DNS rebinding으로 내부망에 요청이 나가지 않는다.
    HTTPS 인증서 확인(SNI)은 httpcore가 원래 호스트 이름으로 하므로 IP로 연결해도 그대로 된다.
    """

    def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        address = resolvePublicAddress(host, port)
        return super().connect_tcp(address, port, timeout, local_address, socket_options)


def makeClient() -> httpx.Client:
    """기사 페이지용 httpx 클라이언트. 모든 연결이 PublicOnlyBackend를 거친다."""
    transport = httpx.HTTPTransport()
    # 주의: httpx에 연결 방식을 바꾸는 공개 옵션이 없어 내부 속성을 바꿔 끼운다.
    # httpx를 올리다 이 속성이 없어지면 test_client_uses_public_only_backend가 깨진다.
    transport._pool._network_backend = PublicOnlyBackend()
    # 프록시를 거치면 연결 대상이 프록시가 되어 검사가 무의미해서 환경 변수 프록시는 쓰지 않는다.
    return httpx.Client(
        transport=transport, timeout=HTTP_TIMEOUT_SEC, follow_redirects=True, trust_env=False
    )


def readPageHead(url: str) -> bytes:
    """기사 페이지 앞부분(OG_PAGE_MAX_BYTES까지)만 받는다."""
    client = makeClient()
    with client, client.stream("GET", url) as response:
        response.raise_for_status()
        data = b""
        for chunk in response.iter_bytes():
            data += chunk
            if len(data) >= OG_PAGE_MAX_BYTES:
                break
    return data[:OG_PAGE_MAX_BYTES]


def metaContent(soup: BeautifulSoup, *keys: str) -> str:
    """property나 name이 keys 중 하나인 첫 meta의 content. 없으면 빈 문자열."""
    for key in keys:
        tag = soup.find("meta", attrs={"property": key}) or soup.find("meta", attrs={"name": key})
        if tag and (tag.get("content") or "").strip():
            return tag["content"].strip()
    return ""


def findDatePublished(value: object) -> str | None:
    """ld+json 안 어디에 있든 첫 datePublished 값. 사이트마다 @graph·목록으로 감싸는 모양이 달라서 다 뒤진다."""
    if isinstance(value, dict):
        if isinstance(value.get("datePublished"), str):
            return value["datePublished"]
        value = list(value.values())
    if isinstance(value, list):
        for child in value:
            if found := findDatePublished(child):
                return found
    return None


def imageFrom(pageUrl: str, content: str) -> str | None:
    """og:image 값을 절대 주소로. http(s)가 아니거나 로고·기본 그림이면 None."""
    if not content:
        return None
    imageUrl = urljoin(pageUrl, content)
    parts = urlsplit(imageUrl)
    if parts.scheme not in ("http", "https"):
        return None
    if any(word in parts.path.lower() for word in OG_IMAGE_SKIP_WORDS):
        return None
    if f"{parts.hostname}{parts.path}".startswith(OG_IMAGE_SKIP_PREFIXES):
        return None
    return imageUrl


def readPageMeta(pageUrl: str) -> dict:
    """기사 페이지의 image_url, summary, published_at. 못 찾은 값은 None, 못 받으면 모두 None."""
    meta = {"image_url": None, "summary": None, "published_at": None}
    if urlsplit(pageUrl).scheme not in ("http", "https"):
        return meta
    try:
        data = readPageHead(pageUrl)
    except (httpx.HTTPError, BlockedAddressError) as error:
        logger.info("기사 페이지 읽기 실패 (%s): %s", pageUrl, error)
        return meta
    soup = BeautifulSoup(data, "html.parser")
    published = metaContent(soup, "article:published_time")
    if not published:
        for script in soup.find_all("script", type="application/ld+json"):
            try:
                published = findDatePublished(json.loads(script.string or ""))
            except json.JSONDecodeError:
                continue
            if published:
                break
    return {
        "image_url": imageFrom(pageUrl, metaContent(soup, "og:image")),
        "summary": metaContent(soup, "og:description", "description") or None,
        "published_at": parseTime(published),
    }


def fillFromPage(articles: list[dict]) -> list[dict]:
    """기사마다 페이지를 한 번 읽어 채운다.

    사진은 og:image를 먼저 쓰고, 요약·발행 시각은 이미 있는 값(네이버 기사)을 먼저 쓴다.
    """
    filled = []
    for article in articles:
        try:
            meta = readPageMeta(article["url"])
        except Exception:  # 주의: 기사 한 건의 이상한 주소·페이지 때문에 수집 전체가 멈추면 안 된다
            logger.exception("기사 페이지 처리 실패, RSS 값 유지: %s", article.get("url"))
            meta = {"image_url": None, "summary": None, "published_at": None}
        filled.append(
            {
                **article,
                "image_url": meta["image_url"] or article.get("image_url"),
                "summary": article.get("summary") or meta["summary"] or "",
                "published_at": article.get("published_at") or meta["published_at"],
            }
        )
    return filled
