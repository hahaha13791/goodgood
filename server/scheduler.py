"""주기 작업 두 개: 오래된 기사 지우기 → 수집 → 분석, C 호출. 서버(api.py)가 켜질 때 시작하고 꺼질 때 멈춘다.

C와의 약속상 generate()는 한 번에 한 건만 부른다. C 호출 작업은 하나뿐이고 max_instances=1이라
앞 실행이 안 끝났으면 다음 차례를 건너뛴다.
"""

import logging
import threading
from contextlib import closing
from datetime import datetime

from apscheduler.schedulers.background import BackgroundScheduler

from server import db
from server.analyzers.run import analyzePending
from server.cleanup import deleteOldArticles
from server.collect.run import collectOnce
from server.config import COLLECT_INTERVAL_MIN, GENERATE_INTERVAL_SEC
from server.services.image_jobs import generateNext

logger = logging.getLogger(__name__)

# 주의: 멈춘 BackgroundScheduler는 작업 스레드 풀도 닫혀서 다시 쓰지 않고, 시작할 때마다 새로 만든다.
_scheduler: BackgroundScheduler | None = None
# 서버가 꺼질 때 C 호출 반복과 수집 뒤 분석을 새로 시작하지 않게 한다.
_stopping = threading.Event()


def collectAndAnalyze() -> None:
    """오래된 기사를 지우고, 수집 한 번 뒤 새로 모은 기사를 분석한다."""
    # db.connect 주의대로 작업마다 따로 연결한다.
    with closing(db.connect()) as connection:
        deleteOldArticles(connection)
        collectOnce(connection)
        # 수집 중에 서버가 꺼지기 시작했으면 AI 호출을 새로 시작하지 않는다. 다음 실행 때 분석한다.
        if not _stopping.is_set():
            analyzePending(connection)


def generateAll() -> None:
    """그림이 필요한 기사가 없어지거나 서버가 꺼질 때까지 한 건씩 C를 부른다."""
    with closing(db.connect()) as connection:
        while not _stopping.is_set() and generateNext(connection) is not None:
            pass


def startJobs() -> None:
    """두 작업을 시작한다. 수집은 바로 한 번 돌고 COLLECT_INTERVAL_MIN마다 다시 돈다."""
    global _scheduler
    _stopping.clear()
    _scheduler = BackgroundScheduler(timezone=db.KST)
    _scheduler.add_job(
        collectAndAnalyze,
        "interval",
        minutes=COLLECT_INTERVAL_MIN,
        next_run_time=datetime.now(db.KST),
        max_instances=1,
        coalesce=True,
    )
    _scheduler.add_job(
        generateAll, "interval", seconds=GENERATE_INTERVAL_SEC, max_instances=1, coalesce=True
    )
    _scheduler.start()
    logger.info("스케줄러 시작")


def stopJobs() -> None:
    """작업을 멈춘다. 돌던 C 호출은 지금 기사 한 건까지만 하고 끝난다."""
    _stopping.set()
    if _scheduler is not None and _scheduler.running:
        _scheduler.shutdown(wait=False)
        logger.info("스케줄러 멈춤")


def isRunning() -> bool:
    """스케줄러가 돌고 있는지. /health에 내보낼 값이다(#134)."""
    return _scheduler is not None and _scheduler.running
