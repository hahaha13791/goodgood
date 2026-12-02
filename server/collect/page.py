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

import httpx
from bs4 import BeautifulSoup

from server.collect.normalize import parseTime
from server.config import HTTP_TIMEOUT_SEC, OG_IMAGE_SKIP_WORDS, OG_PAGE_MAX_BYTES

logger = logging.getLogger(__name__)


class BlockedAddressError(Exception):
    """공용 인터넷이 아닌 주소(사설망·로컬)로 가는 요청."""


def checkPublicHost(request: httpx.Request) -> None:
    """요청마다(리다이렉트 포함) 호스트가 공용 주소인지 본다. 기사 주소로 내부망을 찌르지 못하게.

    연결할 때 DNS를 다시 물어 답이 바뀔 수 있어(DNS rebinding) checkConnectedAddress로 한 번 더 본다.
    """
    host = request.url.host
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as error:
        raise BlockedAddressError(f"주소를 찾지 못함: {host}") from error
    for info in infos:
        if not ipaddress.ip_address(info[4][0]).is_global:
            raise BlockedAddressError(f"공용 주소가 아님: {host}")


def checkConnectedAddress(response: httpx.Response) -> None:
    """실제로 연결된 IP가 공용 주소인지 본다. 본문을 읽기 전이라 내부 주소의 응답 내용은 읽지 않는다.

    연결 주소를 알 수 없으면 막는다(확인 못 한 곳은 안전하지 않다고 본다).
    """
    stream = response.extensions.get("network_stream")
    address = stream.get_extra_info("server_addr") if stream else None
    if not address or not ipaddress.ip_address(address[0]).is_global:
        raise BlockedAddressError(f"실제 연결 주소가 공용 주소가 아님: {response.url.host}")


def readPageHead(url: str) -> bytes:
    """기사 페이지 앞부분(OG_PAGE_MAX_BYTES까지)만 받는다."""
    hooks = {"request": [checkPublicHost], "response": [checkConnectedAddress]}
    client = httpx.Client(timeout=HTTP_TIMEOUT_SEC, follow_redirects=True, event_hooks=hooks)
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
