"""분석 한 번: 아직 분석 안 한(collected) 기사를 규칙 필터·AI로 분석해 analyzed 또는 hidden으로 저장한다.

AI 분석에 실패한 기사는 collected로 남겨 다음에 다시 분석하고, FRESH_HOURS가 지나면 AI에 보내지 않고 hidden으로 둔다.
hidden은 그림 생성(C 호출, analyzed만 대상)과 /next(ready만 대상) 어디에도 가지 않는다.
server.scheduler가 수집 다음에 analyzePending을 부른다.
"""

import json
import logging
import sqlite3
from datetime import datetime, timedelta

from server.analyzers.ai import analyzeArticles
from server.analyzers.rules import ruleReason
from server.config import FRESH_HOURS, HIDE_IMPORTANCE_MAX
from server.db import KST, toDbTime

logger = logging.getLogger(__name__)

RESULT_SQL = """
UPDATE articles
SET status = :status, category = :category, object_en = :object_en, object_type = :object_type,
    object_candidates = :object_candidates, importance = :importance
WHERE id = :id AND status = 'collected'
"""
# 규칙에 걸렸거나 AI 분석을 끝내 못 한 기사는 AI 결과가 없으니 이유만 남긴다.
HIDE_SQL = """
UPDATE articles SET status = 'hidden', analyze_error = ? WHERE id = ? AND status = 'collected'
"""


def analyzePending(connection: sqlite3.Connection) -> int:
    """collected 기사를 모두 분석해 저장하고, 상태를 바꾼 기사 수를 돌려준다."""
    articles = [
        {"id": row[0], "title": row[1], "summary": row[2], "collected_at": row[3]}
        for row in connection.execute(
            "SELECT id, title, summary, collected_at FROM articles WHERE status = 'collected'"
        )
    ]
    if not articles:
        return 0
    # 이보다 먼저 모은 기사는 어차피 /next에 나가지 않으니 AI에 보내지 않고 숨긴다.
    staleBefore = toDbTime(datetime.now(KST) - timedelta(hours=FRESH_HOURS))
    toSend = [a for a in articles if a["collected_at"] >= staleBefore]
    # 주의: AI 호출은 트랜잭션 밖에서 한다. 응답을 기다리는 수십 초 동안 DB를 잠그지 않기 위해서다.
    results = analyzeArticles(toSend) if toSend else {}
    changed = 0
    with connection:
        for article in articles:
            result = results.get(article["id"])
            if result is None:
                reason = ruleReason(article["title"])
                if reason:
                    error = f"규칙 {reason}"
                elif article["collected_at"] < staleBefore:
                    error = "AI 분석 실패"
                else:
                    continue  # collected로 남겨 다음 분석 때 다시 보낸다
                changed += connection.execute(HIDE_SQL, (error, article["id"])).rowcount
                continue
            isHidden = result["importance"] <= HIDE_IMPORTANCE_MAX
            params = {
                **result,
                "id": article["id"],
                "status": "hidden" if isHidden else "analyzed",
                "object_candidates": json.dumps(result["object_candidates"]),
            }
            changed += connection.execute(RESULT_SQL, params).rowcount
    logger.info("분석 끝: 기사 %d건 중 %d건 저장", len(articles), changed)
    return changed
