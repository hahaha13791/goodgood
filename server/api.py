"""B 서버 API. 응답 모양은 shared/mock/mock_server.py와 같다.

실행:  python -m server.api
주소:  shared.config.SERVER_URL (http://127.0.0.1:8000)
켜질 때 주기 작업(수집 → 분석, C 호출)을 시작하고 꺼질 때 멈춘다(server.scheduler).

- GET  /next                  보여줄 기사 한 건, 없으면 204
- GET  /frames/{폴더}/{파일}  generated/frames/ 아래 프레임 그림
- POST /events                shown/opened 기록, 늘 204 (형식 오류만 422)
- GET  /health                연결 상태와 마지막 수집 시각
- GET  /feed                  준비된 기사 목록 (디버깅용)
"""

import logging
import sqlite3
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Response
from fastapi.responses import FileResponse

from server import db, demo, scheduler
from server.config import DEMO_MODE, SHOWN_COOLDOWN_MIN
from server.selector import pickNext, toNextItem
from shared.config import FRAMES_DIR, SERVER_URL
from shared.schemas import EventIn, Health, NextItem

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """서버가 켜지면 주기 작업을 시작하고, 꺼지면 멈춘다. 데모 모드면 묶음만 불러온다."""
    if DEMO_MODE:
        # 수집·분석·C 호출이 돌면 오프라인에서 오류 로그만 쌓이고 묶음에 없는 기사가 섞인다.
        logger.info("데모 모드: 기사 %d건", demo.loadDemo())
    else:
        # 주의: 새 DB에서 바로 도는 수집과 첫 요청이 동시에 표를 만들면 충돌한다. 먼저 한 번 만들어 둔다.
        db.connect().close()
        scheduler.startJobs()
    try:
        yield
    finally:
        scheduler.stopJobs()


app = FastAPI(title="B 서버", lifespan=lifespan)

# 모르는 id는 SELECT가 빈 결과라 아무것도 넣지 않는다(/events는 모르는 id를 무시하는 약속).
# 쿨다운 안에 다시 온 shown은 앱의 재전송이라 세지 않는다. 쿨다운 뒤에야 /next가 다시 내보내므로
# 그때 오는 shown만 실제로 다시 띄운 것이다.
SHOWN_SQL = """
INSERT INTO article_views (id, shown_count, last_shown_at)
SELECT id, 1, :now FROM articles WHERE id = :id
ON CONFLICT (id) DO UPDATE SET shown_count = shown_count + 1, last_shown_at = excluded.last_shown_at
WHERE article_views.last_shown_at IS NULL OR article_views.last_shown_at <= :cooldown_until
"""
# 처음 연 시각만 남긴다. 다시 열어도 바꾸지 않는다.
OPENED_SQL = """
INSERT INTO article_views (id, opened_at)
SELECT id, :now FROM articles WHERE id = :id
ON CONFLICT (id) DO UPDATE SET opened_at = COALESCE(opened_at, excluded.opened_at)
"""


def getConnection() -> Iterator[sqlite3.Connection]:
    """요청 하나에 연결 하나. sqlite3 연결은 만든 스레드에서만 써야 해서 요청마다 연다."""
    connection = db.connect()
    try:
        yield connection
    finally:
        connection.close()


Connection = Annotated[sqlite3.Connection, Depends(getConnection)]


@app.get("/next", response_model=NextItem)
def getNext(connection: Connection) -> NextItem | Response:
    """보여줄 기사 한 건. 후보가 없으면 204."""
    item = pickNext(connection)
    return Response(status_code=204) if item is None else item


@app.get("/frames/{subPath:path}")
def getFrame(subPath: str) -> FileResponse:
    """프레임 그림 파일. FRAMES_DIR 밖이나 없는 파일은 404."""
    filePath = (FRAMES_DIR / subPath).resolve()
    # ../ 같은 경로로 frames 폴더 밖 파일을 읽지 못하게 막는다.
    if FRAMES_DIR.resolve() not in filePath.parents or not filePath.is_file():
        raise HTTPException(status_code=404)
    return FileResponse(filePath)


@app.post("/events", status_code=204)
def postEvent(event: EventIn, connection: Connection) -> Response:
    """앱이 기사를 띄웠거나(shown) 열었음(opened)을 기록한다. 깨진 본문은 FastAPI가 422로 막는다."""
    sql = SHOWN_SQL if event.event == "shown" else OPENED_SQL
    now = datetime.now(db.KST)
    params = {
        "id": event.id,
        "now": db.toDbTime(now),
        "cooldown_until": db.toDbTime(now - timedelta(minutes=SHOWN_COOLDOWN_MIN)),
    }
    with connection:
        connection.execute(sql, params)
    logger.info("이벤트 %s %s", event.event, event.id)
    return Response(status_code=204)


@app.get("/health", response_model=Health)
def getHealth(connection: Connection) -> Health:
    """DB에 연결되면 ok. 마지막 수집 시각은 성공한 수집 기록에서 가져온다.

    ok는 서버가 응답한다는 뜻이라 늘 true이고, 수집이 멈췄는지는 scheduler_running으로 따로 알린다.
    그래야 앱이 "서버 꺼짐"과 "서버는 켜졌지만 수집이 멈춤"을 나눠 보여 줄 수 있다.
    """
    row = connection.execute("SELECT MAX(finished_at) FROM collect_runs WHERE ok = 1").fetchone()
    return Health(ok=True, last_collected_at=row[0], scheduler_running=scheduler.isRunning())


@app.get("/feed")
def getFeed(connection: Connection, limit: int = 50) -> dict:
    """준비된 기사를 최근 수집 순으로. 본 기사·열어본 기사도 포함하고 값이 잘못된 행은 뺀다(디버깅용)."""
    rows = connection.execute(
        "SELECT * FROM articles WHERE status = 'ready' ORDER BY collected_at DESC LIMIT ?",
        (limit,),
    )
    items = []
    for row in rows:
        try:
            items.append(toNextItem(row).model_dump())
        except ValueError:
            # /next와 같은 이유로 한 행 때문에 목록 전체가 500이 되지 않게 한다.
            logger.warning("%s 값이 잘못되어 건너뜀", row["id"], exc_info=True)
    return {"items": items}


if __name__ == "__main__":
    import uvicorn
    from dotenv import load_dotenv

    load_dotenv()  # 네이버·AI 분석 키를 os.getenv로 읽을 수 있게
    logging.basicConfig(level=logging.INFO)
    uvicorn.run(app, host="127.0.0.1", port=urlsplit(SERVER_URL).port)
