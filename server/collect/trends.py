"""Google Trends 실시간 인기 검색어 RSS(KR)에서 키워드와 관련 기사를 뽑는다.

주의: feedparser는 한 항목 안의 ht:news_item 여러 개 중 마지막 것만 남겨서 ElementTree로 직접 읽는다.
"""

import logging
import re
import xml.etree.ElementTree as ET

import httpx

from server.config import (
    ARTICLES_PER_KEYWORD,
    HANGUL_MIN_RATIO,
    HTTP_TIMEOUT_SEC,
    TOP_KEYWORDS,
    TRENDS_RSS_URL,
)

logger = logging.getLogger(__name__)

HT = "{https://trends.google.com/trending/rss}"


def hangulRatio(text: str) -> float:
    """공백을 뺀 글자 중 한글 비율."""
    letters = re.sub(r"\s", "", text)
    return len(re.findall("[가-힣]", letters)) / len(letters) if letters else 0.0


def parseTrends(xmlText: bytes) -> list[dict]:
    """RSS 본문에서 기사 목록을 뽑는다. 키는 articles 표 칸 이름과 같다.

    trend_rank는 RSS 안 순서(1부터). URL이나 제목이 없는 기사는 건너뛴다.
    기사 제목이 모두 외국어인 키워드는 한국 뉴스가 아니라고 보고 버린다(한국에 사는 외국인·해외 팬 검색).
    """
    articles = []
    items = ET.fromstring(xmlText).iter("item")
    for rank, item in enumerate(items, start=1):
        if rank > TOP_KEYWORDS:
            break
        keyword = (item.findtext("title") or "").strip()
        newsItems = [
            news
            for news in item.findall(f"{HT}news_item")
            if news.findtext(f"{HT}news_item_url") and news.findtext(f"{HT}news_item_title")
        ]
        titles = [news.findtext(f"{HT}news_item_title") for news in newsItems]
        if titles and all(hangulRatio(title) < HANGUL_MIN_RATIO for title in titles):
            logger.info("외국어 기사만 있어 버린 키워드: %s", keyword)
            continue
        for news in newsItems[:ARTICLES_PER_KEYWORD]:
            articles.append(
                {
                    "keyword": keyword,
                    "trend_rank": rank,
                    "title": news.findtext(f"{HT}news_item_title").strip(),
                    "url": news.findtext(f"{HT}news_item_url").strip(),
                    "source": news.findtext(f"{HT}news_item_source") or None,
                    "image_url": news.findtext(f"{HT}news_item_picture") or None,
                }
            )
    return articles


def fetchTrends() -> list[dict]:
    """RSS를 받아 기사 목록으로. 받거나 읽지 못하면 빈 목록과 로그 (수집 주기는 계속 돈다)."""
    try:
        response = httpx.get(TRENDS_RSS_URL, timeout=HTTP_TIMEOUT_SEC, follow_redirects=True)
        response.raise_for_status()
        return parseTrends(response.content)
    except (httpx.HTTPError, ET.ParseError) as error:
        logger.warning("트렌드 RSS 수집 실패: %s", error)
        return []
