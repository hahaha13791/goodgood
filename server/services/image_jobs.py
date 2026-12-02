"""C 호출 한 번: analyzed 기사 중 중요도가 가장 높은 한 건을 image_pipeline.generate()에 넘긴다.

C와의 약속상 generate()는 한 번에 한 건만 부른다. 스케줄러가 이 작업을 하나씩만 돌린다(연결은 #102).
"""

import json
import logging
import sqlite3
from datetime import datetime, timedelta

from image_pipeline import generate
from server.config import FRESH_HOURS
from server.db import KST, toDbTime
from shared.schemas import PipelineInput

logger = logging.getLogger(__name__)

# FRESH_HOURS가 지난 기사는 그림을 만들어도 /next에 나가지 않으니 고르지 않는다.
PICK_SQL = """
SELECT * FROM articles
WHERE status = 'analyzed' AND collected_at >= :fresh_since
ORDER BY importance DESC, collected_at DESC
LIMIT 1
"""
ATTEMPT_SQL = """
UPDATE articles SET generate_attempts = generate_attempts + 1
WHERE id = ? AND status = 'analyzed'
"""


def toPipelineInput(row: sqlite3.Row) -> PipelineInput:
    """articles 행 하나를 C 입력으로 바꾼다. 형식이 틀리면 ValidationError."""
    return PipelineInput(
        id=row["id"],
        category=row["category"],
        object_en=row["object_en"],
        object_type=row["object_type"],
        object_candidates=json.loads(row["object_candidates"]),
        image_url=row["image_url"],
    )


def generateNext(connection: sqlite3.Connection, now: datetime | None = None) -> str | None:
    """기사 한 건의 그림을 만든다. 처리한 기사 id를 돌려주고, 고를 기사가 없으면 None."""
    now = now or datetime.now(KST)
    fresh = {"fresh_since": toDbTime(now - timedelta(hours=FRESH_HOURS))}
    row = connection.execute(PICK_SQL, fresh).fetchone()
    if row is None:
        return None
    articleId = row["id"]
    try:
        generate(toPipelineInput(row))
    except Exception:
        # 기사 한 건의 오류로 워커가 멈추면 뒤 기사들도 그림을 못 받는다. 시도로 세고 넘어간다.
        logger.exception("%s 그림 생성 실패", articleId)
        with connection:
            connection.execute(ATTEMPT_SQL, (articleId,))
    return articleId
