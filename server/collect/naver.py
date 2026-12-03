"""네이버 뉴스 검색 API(NAVER API HUB)로 모자란 기사 수를 채운다.

외국어 기사·해외 키워드를 빼고 나면 트렌드 기사가 COLLECT_TARGET보다 적어진다. 그 빈자리를 네이버 기사로 채운다. 요약·발행 시각 보강은 하지 않는다(구글 기사와 언론사가 거의 겹치지 않아 기사 페이지에서 읽음).
키(.env의 NAVER_CLIENT_ID/SECRET, API HUB에서 발급)가 없거나 호출이 실패하면 채우지 않고 그대로 넘긴다.
"""

import html
import logging
import os
import re
import time
from collections import Counter
from urllib.parse import urlsplit

import httpx

from server.collect.normalize import articleId, parseTime
from server.collect.trends import hangulRatio
from server.config import (
    ARTICLES_PER_KEYWORD,
    COLLECT_TARGET,
    HANGUL_MIN_RATIO,
    HTTP_TIMEOUT_SEC,
    NAVER_DISPLAY,
    NAVER_FILL_PER_KEYWORD,
    NAVER_MIN_INTERVAL_SEC,
    NAVER_NEWS_URL,
)

logger = logging.getLogger(__name__)

TAG_RE = re.compile(r"<[^>]+>")


def isValidUrl(url: object) -> bool:
    """http(s)이고 호스트가 있는 주소 문자열인지."""
    if not isinstance(url, str):
        return False
    try:
        parts = urlsplit(url)
        # 주의: 범위 밖 포트는 .port를 읽을 때에야 ValueError가 난다
        hasValidPort = parts.port is None or parts.port > 0
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(parts.hostname) and hasValidPort


class QuotaExceededError(Exception):
    """하루 또는 한 달 호출 한도를 넘었다(429). 이번 수집에서는 더 부르지 않는다."""


def cleanText(text: str) -> str:
    """네이버가 검색어에 붙이는 <b> 같은 태그와 &quot; 같은 엔티티를 없앤다."""
    return html.unescape(TAG_RE.sub("", text)).strip()


def searchNaver(keyword: str) -> list[dict]:
    """키워드로 뉴스를 검색해 articles 칸 이름의 dict 목록으로. 키가 없거나 실패하면 빈 목록.

    한도 초과(429)는 QuotaExceededError로 알린다. 남은 키워드를 계속 부르면 막힌 호출만 쌓인다.
    """
    clientId = os.getenv("NAVER_CLIENT_ID")
    clientSecret = os.getenv("NAVER_CLIENT_SECRET")
    if not clientId or not clientSecret:
        return []
    try:
        response = httpx.get(
            NAVER_NEWS_URL,
            params={"query": keyword, "display": NAVER_DISPLAY, "sort": "sim"},
            headers={"X-NCP-APIGW-API-KEY-ID": clientId, "X-NCP-APIGW-API-KEY": clientSecret},
            timeout=HTTP_TIMEOUT_SEC,
        )
        if response.status_code == 429:
            raise QuotaExceededError
        response.raise_for_status()
        items = response.json()["items"]
    except (httpx.HTTPError, ValueError, KeyError) as error:
        logger.warning("네이버 검색 실패 (%s): %s", keyword, error)
        return []
    articles = []
    for item in items if isinstance(items, list) else []:
        # 기사 한 건의 모양이 이상해도 나머지는 쓴다. 주소·제목이 없으면 그 기사만 건너뛴다.
        if not isinstance(item, dict):
            continue
        url = item.get("originallink") or item.get("link")
        rawTitle = item.get("title")
        title = cleanText(rawTitle) if isinstance(rawTitle, str) else ""
        if not isValidUrl(url) or not title:
            logger.info("네이버 기사 건너뜀 (%s): 주소나 제목이 없거나 형식이 틀림", keyword)
            continue
        description = item.get("description")
        articles.append(
            {
                "url": url,
                "title": title,
                "summary": cleanText(description) if isinstance(description, str) else "",
                "published_at": parseTime(item.get("pubDate")),
            }
        )
    return articles


def fillArticles(articles: list[dict]) -> list[dict]:
    """기사가 COLLECT_TARGET보다 적으면 네이버 기사로 채운다.

    먼저 외국어 기사가 빠져 ARTICLES_PER_KEYWORD보다 적어진 키워드를 같은 키워드 기사로 채우고,
    그래도 모자라면 순위 높은 키워드부터 NAVER_FILL_PER_KEYWORD건씩 더한다.
    이미 있는 기사(정규화한 주소의 id가 같음)는 더하지 않는다. 필요한 만큼만 검색해서 호출을 아낀다.
    """
    shortage = COLLECT_TARGET - len(articles)
    if shortage <= 0:
        return articles
    if not os.getenv("NAVER_CLIENT_ID") or not os.getenv("NAVER_CLIENT_SECRET"):
        logger.info("네이버 키가 없어 채우기를 건너뜀")
        return articles
    result = list(articles)
    seen = {articleId(article["url"]) for article in articles}
    counts = Counter(article["keyword"] for article in articles)
    ranks = dict(sorted({(a["trend_rank"], a["keyword"]) for a in articles}))
    # 1차: 모자란 키워드를 ARTICLES_PER_KEYWORD건까지(대체), 2차: 순위 순으로 더 얹기. 검색 결과는 키워드마다 한 번만 받는다.
    plans = [
        (r, k, ARTICLES_PER_KEYWORD - counts[k])
        for r, k in ranks.items()
        if counts[k] < ARTICLES_PER_KEYWORD
    ]
    if NAVER_FILL_PER_KEYWORD:  # 0이면 더하지 않을 기사를 검색하느라 호출만 쓴다
        plans += [(r, k, NAVER_FILL_PER_KEYWORD) for r, k in ranks.items()]
    found: dict[str, list[dict]] = {}
    for rank, keyword, want in plans:
        if shortage <= 0:
            break
        if keyword not in found:
            if found:
                time.sleep(NAVER_MIN_INTERVAL_SEC)
            try:
                found[keyword] = searchNaver(keyword)
            except QuotaExceededError:
                logger.warning("네이버 호출 한도 초과, 이번 수집의 남은 채우기를 건너뜀")
                break
        added = 0
        for item in found[keyword]:
            if added == min(want, shortage):
                break
            # 트렌드 기사와 같은 기준으로 외국어 기사는 채우지 않는다.
            if articleId(item["url"]) in seen or hangulRatio(item["title"]) < HANGUL_MIN_RATIO:
                continue
            seen.add(articleId(item["url"]))
            result.append(
                {"keyword": keyword, "trend_rank": rank, "source": None, "image_url": None, **item}
            )
            added += 1
        shortage -= added
    return result
