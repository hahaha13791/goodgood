"""분석 한 번: 아직 분석 안 한(collected) 기사를 규칙 필터·AI로 분석해 analyzed 또는 hidden으로 저장한다.

hidden은 그림 생성(C 호출, analyzed만 대상)과 /next(ready만 대상) 어디에도 가지 않는다.
스케줄러가 수집 다음에 analyzePending을 부른다(연결은 #102).
"""

import json
import logging
import sqlite3

from server.analyze.ai import analyzeArticles
from server.analyze.rules import ruleReason
from server.config import HIDE_IMPORTANCE_MAX

logger = logging.getLogger(__name__)

RESULT_SQL = """
UPDATE articles
SET status = :status, category = :category, object_en = :object_en, object_type = :object_type,
    object_candidates = :object_candidates, importance = :importance
WHERE id = :id AND status = 'collected'
"""
# 규칙에 걸린 기사는 AI 결과가 없으니 걸린 표시만 남긴다.
RULE_SQL = """
UPDATE articles SET status = 'hidden', analyze_error = ? WHERE id = ? AND status = 'collected'
"""


def analyzePending(connection: sqlite3.Connection) -> int:
    """collected 기사를 모두 분석해 저장하고, 상태를 바꾼 기사 수를 돌려준다."""
    articles = [
        {"id": row[0], "title": row[1], "summary": row[2]}
        for row in connection.execute(
            "SELECT id, title, summary FROM articles WHERE status = 'collected'"
        )
    ]
    if not articles:
        return 0
    # 주의: AI 호출은 트랜잭션 밖에서 한다. 응답을 기다리는 수십 초 동안 DB를 잠그지 않기 위해서다.
    results = analyzeArticles(articles)
    changed = 0
    with connection:
        for article in articles:
            result = results.get(article["id"])
            if result is None:
                reason = ruleReason(article["title"])
                changed += connection.execute(RULE_SQL, (f"규칙 {reason}", article["id"])).rowcount
                continue
            hidden = result["importance"] <= HIDE_IMPORTANCE_MAX
            params = {
                **result,
                "id": article["id"],
                "status": "hidden" if hidden else "analyzed",
                "object_candidates": json.dumps(result["object_candidates"]),
            }
            changed += connection.execute(RESULT_SQL, params).rowcount
    logger.info("분석 끝: 기사 %d건 중 %d건 저장", len(articles), changed)
    return changed
