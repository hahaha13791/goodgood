"""오래된 기사 지우기: 수집한 지 ARTICLE_KEEP_DAYS일이 지난 기사와 그 기사의 보여줌 기록을 지운다.

server.scheduler가 수집 전에 부른다. 프레임 폴더는 C만 정리하는 약속(shared/schemas/frames.py)이라 건드리지 않는다.
"""

import logging
import sqlite3
from datetime import datetime, timedelta

from server.config import ARTICLE_KEEP_DAYS
from server.db import KST, toDbTime

logger = logging.getLogger(__name__)

VIEWS_SQL = """
DELETE FROM article_views WHERE id IN (SELECT id FROM articles WHERE collected_at < ?)
"""
ARTICLES_SQL = "DELETE FROM articles WHERE collected_at < ?"


def deleteOldArticles(connection: sqlite3.Connection, now: datetime | None = None) -> int:
    """지운 기사 수를 돌려준다. DB 오류가 나면 아무것도 지우지 않고 0."""
    keepSince = toDbTime((now or datetime.now(KST)) - timedelta(days=ARTICLE_KEEP_DAYS))
    try:
        with connection:
            # 주의: article_views가 articles를 외래 키로 가리켜서 먼저 지워야 한다.
            connection.execute(VIEWS_SQL, (keepSince,))
            deleted = connection.execute(ARTICLES_SQL, (keepSince,)).rowcount
    except sqlite3.Error:
        # 못 지워도 다음 주기에 다시 지우면 된다. 수집과 분석을 막지 않는다.
        logger.exception("오래된 기사 지우기 실패")
        return 0
    if deleted:
        logger.info("오래된 기사 %d건 지움", deleted)
    return deleted
