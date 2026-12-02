"""수집 한 번: 트렌드 RSS(해외 키워드 제외) → 모자라면 네이버로 채우기 → 새 기사만 페이지 읽기(사진·요약·시각) → DB 저장 → collect_runs 기록.

스케줄러가 COLLECT_INTERVAL_MIN마다 collectOnce를 부른다(연결은 #102).
"""

import logging
import sqlite3
from datetime import datetime

from server.collect.naver import fillArticles
from server.collect.normalize import articleId
from server.collect.page import fillFromPage
from server.collect.trends import fetchTrends
from server.db import KST, toDbTime

logger = logging.getLogger(__name__)

INSERT_SQL = """
INSERT OR IGNORE INTO articles
    (id, url, title, source, summary, published_at, collected_at, keyword, trend_rank, image_url)
VALUES
    (:id, :url, :title, :source, :summary, :published_at, :collected_at, :keyword, :trend_rank,
     :image_url)
"""
RUN_SQL = """
INSERT INTO collect_runs (started_at, finished_at, ok, fetched, inserted, error)
VALUES (?, ?, ?, ?, ?, ?)
"""


def collectOnce(connection: sqlite3.Connection) -> int:
    """한 번 수집해 새로 넣은 기사 수를 돌려준다. 실패해도 예외를 내지 않고 collect_runs에 남긴다.

    기사가 0건이면 실패로 기록한다. RSS를 못 받았거나 RSS 모양이 바뀐 것을 /health에서 알아채기 위해서다.
    """
    startedAt = toDbTime(datetime.now(KST))
    fetched = inserted = 0
    error = None
    try:
        articles = fillArticles(fetchTrends())
        fetched = len(articles)
        if not articles:
            raise RuntimeError("가져온 기사 0건")
        # 이미 있는 기사는 기사 페이지를 다시 받지 않도록 페이지 읽기 전에 뺀다.
        rows = {articleId(article["url"]): article for article in articles}
        known = {
            row[0]
            for row in connection.execute(
                f"SELECT id FROM articles WHERE id IN ({','.join('?' * len(rows))})", list(rows)
            )
        }
        newArticles = [{**a, "id": i} for i, a in rows.items() if i not in known]
        collectedAt = toDbTime(datetime.now(KST))
        added = 0
        with connection:
            for article in fillFromPage(newArticles):
                params = {
                    "summary": "",
                    "published_at": None,
                    **article,
                    "collected_at": collectedAt,
                }
                # 기사 한 건이 DB 조건(제목 없음 등)에 걸려도 그 기사만 빼고 나머지는 넣는다.
                try:
                    added += connection.execute(INSERT_SQL, params).rowcount
                except sqlite3.Error:
                    logger.exception("기사 저장 실패, 건너뜀: %s", article.get("url"))
        # 커밋이 끝난 뒤에야 센다. 커밋이 실패해 롤백되면 실제로 들어간 기사는 0건이다.
        inserted = added
    except Exception as exc:  # 주의: 수집 실패로 스케줄러·서버가 멈추면 안 되어서 모두 잡는다
        logger.exception("수집 실패")
        error = str(exc)
    try:
        with connection:
            connection.execute(
                RUN_SQL,
                (startedAt, toDbTime(datetime.now(KST)), error is None, fetched, inserted, error),
            )
    except sqlite3.Error:
        # 기록을 못 남겨도 수집한 기사는 이미 저장됐다. /health 시각만 갱신되지 않는다.
        logger.exception("수집 기록 저장 실패")
    logger.info("수집 끝: 가져옴 %d, 새 기사 %d", fetched, inserted)
    return inserted
