"""/next가 내보낼 기사 한 건 고르기.

후보: 준비 끝(ready), 열어본 적 없음, FRESH_HOURS 안에 모음, 보여준 지 SHOWN_COOLDOWN_MIN 지남,
보여준 횟수 SHOWN_MAX 미만, 프레임 6장이 온전함.
순서: 안 보여준 기사 → 중요도 높은 순 → 직전에 보여준 것과 다른 카테고리 → 트렌드 순위 높은 순
→ 최신 기사.
"""

import json
import logging
import sqlite3
from datetime import datetime, timedelta

from server.config import FRESH_HOURS, SHOWN_COOLDOWN_MIN, SHOWN_MAX
from server.db import KST, toDbTime
from server.services.image_jobs import hasFrames
from shared.schemas import FrameMeta, NextItem

logger = logging.getLogger(__name__)

# 카테고리 다양성: 안 보여줌 여부·중요도가 같은 묶음 안에서만 직전 카테고리를 뒤로 미룬다.
# 직전 = /next가 낸 것이 아니라 앱이 실제로 띄운(shown) 것. /next는 띄우기 전에 다시 불릴 수 있어서다.
# opened만 있는 기록은 띄운 게 아니라 뺀다. 보여준 기록이 없으면 IS (NULL)이라 모든 행이 같은 값이 되어 순서에 영향이 없다.
# 모은 시각보다 늦은 발행 시각은 잘못 읽은 값이라 모르는 것으로 본다(toNextItem도 같다).
# 정렬에도 그 값을 쓰지 않는다. 잘못된 값끼리 비교하면 응답은 둘 다 null인데 순서가 바뀐다.
# 시각은 문자열로 비교한다. DB가 시각 모양을 하나로 강제하므로(db.TIME_GLOB) 순서가 맞다.
NEXT_SQL = """
SELECT a.*
FROM articles a LEFT JOIN article_views v ON v.id = a.id
WHERE a.status = 'ready'
  AND v.opened_at IS NULL
  AND a.collected_at >= :fresh_since
  AND COALESCE(v.shown_count, 0) < :shown_max
  AND (v.last_shown_at IS NULL OR v.last_shown_at <= :cooldown_until)
ORDER BY COALESCE(v.shown_count, 0) > 0,
         a.importance DESC,
         a.category IS (
             SELECT pa.category FROM article_views pv JOIN articles pa ON pa.id = pv.id
             WHERE pv.last_shown_at IS NOT NULL
             ORDER BY pv.last_shown_at DESC LIMIT 1
         ),
         a.trend_rank IS NULL, a.trend_rank,
         CASE WHEN a.published_at <= a.collected_at THEN a.published_at END DESC NULLS LAST
"""


def pickNext(connection: sqlite3.Connection, now: datetime | None = None) -> NextItem | None:
    """보여줄 기사 한 건을 NextItem으로 돌려준다. 후보가 없으면 None.

    보여줌 기록은 하지 않는다. 실제로 띄웠는지는 앱이 /events의 shown으로 알려 준다.
    """
    now = now or datetime.now(KST)
    rows = connection.execute(
        NEXT_SQL,
        {
            "fresh_since": toDbTime(now - timedelta(hours=FRESH_HOURS)),
            "cooldown_until": toDbTime(now - timedelta(minutes=SHOWN_COOLDOWN_MIN)),
            "shown_max": SHOWN_MAX,
        },
    )
    for row in rows:
        # ready로 저장한 뒤에 프레임이 지워지거나 깨졌을 수 있다. 그대로 내보내면 앱이 그림을 못 띄운다.
        try:
            if hasFrames(toFrameMeta(row)):
                return toNextItem(row)
        except ValueError:
            # pydantic 검증 실패와 JSON 오류 모두 ValueError다. 한 행이 잘못됐다고 /next가 500을 내면 안 된다.
            logger.warning("%s 값이 잘못되어 건너뜀", row["id"], exc_info=True)
            continue
        logger.warning("%s 프레임이 없거나 깨져 건너뜀: %s", row["id"], row["frame_dir"])
    return None


def toFrameMeta(row: sqlite3.Row) -> FrameMeta:
    """articles 행에 적힌 프레임 폴더를 FrameMeta로 바꾼다."""
    return FrameMeta(id=row["id"], category=row["category"], frame_dir=row["frame_dir"])


def toNextItem(row: sqlite3.Row) -> NextItem:
    """articles 행 하나를 앱에 내보낼 NextItem으로 바꾼다."""
    publishedAt = row["published_at"]
    # parseTime이 미래 시각을 버리기 전에 저장된 행이 남아 있다. 지금 시각과 비교하면 몇 시간 뒤 다시 맞는 값처럼 보인다.
    if publishedAt is not None and publishedAt > row["collected_at"]:
        publishedAt = None
    return NextItem(
        id=row["id"],
        category=row["category"],
        object_en=row["object_en"],
        object_type=row["object_type"],
        object_candidates=json.loads(row["object_candidates"]),
        title=row["title"],
        source=row["source"],
        published_at=publishedAt,
        url=row["url"],
        summary=row["summary"],
        frames_url=toFrameMeta(row).framesUrl(),
    )
