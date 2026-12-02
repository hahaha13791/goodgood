"""네이버 뉴스 검색 API(NAVER API HUB)로 트렌드 기사의 요약과 발행 시각을 채운다.

키(.env의 NAVER_CLIENT_ID/SECRET, API HUB에서 발급)가 없거나 호출이 실패하면 보강 없이 그대로 넘긴다.
"""

import html
import logging
import os
import re
import time

import httpx

from server.collect.normalize import articleId, parseTime
from server.config import (
    ARTICLES_PER_KEYWORD,
    HTTP_TIMEOUT_SEC,
    NAVER_DISPLAY,
    NAVER_MIN_INTERVAL_SEC,
    NAVER_NEWS_URL,
)

logger = logging.getLogger(__name__)

TAG_RE = re.compile(r"<[^>]+>")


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
    return [
        {
            "url": item.get("originallink") or item["link"],
            "title": cleanText(item["title"]),
            "summary": cleanText(item.get("description", "")),
            "published_at": parseTime(item.get("pubDate")),
        }
        for item in items
        if item.get("originallink") or item.get("link")
    ]


def enrichArticles(articles: list[dict]) -> list[dict]:
    """트렌드 기사에 요약·발행 시각을 채우고, 키워드 기사가 모자라면 네이버 기사로 채운다.

    같은 기사인지는 정규화한 주소의 id로 맞춘다. 키가 없으면 받은 목록을 그대로 돌려준다.
    """
    if not os.getenv("NAVER_CLIENT_ID") or not os.getenv("NAVER_CLIENT_SECRET"):
        logger.info("네이버 키가 없어 보강을 건너뜀")
        return articles
    result = []
    keywords = dict.fromkeys(article["keyword"] for article in articles)
    quotaLeft = True
    for index, keyword in enumerate(keywords):
        group = [article for article in articles if article["keyword"] == keyword]
        found = {}
        if quotaLeft:
            if index:
                time.sleep(NAVER_MIN_INTERVAL_SEC)
            try:
                found = {articleId(item["url"]): item for item in searchNaver(keyword)}
            except QuotaExceededError:
                logger.warning("네이버 호출 한도 초과, 이번 수집의 남은 보강을 건너뜀")
                quotaLeft = False
        for article in group:
            match = found.pop(articleId(article["url"]), None)
            if match:
                article = {
                    **article,
                    "summary": match["summary"],
                    "published_at": match["published_at"],
                }
            result.append(article)
        extra = list(found.values())[: max(0, ARTICLES_PER_KEYWORD - len(group))]
        base = {"keyword": keyword, "trend_rank": group[0]["trend_rank"], "source": None}
        result.extend({**base, **item, "image_url": None} for item in extra)
    return result
