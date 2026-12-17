"""가짜 서버 (A가 B 없이 앱을 개발할 때 사용).

실행:  python -m shared.mock.mock_server
주소:  http://127.0.0.1:8001  (실제 서버는 8000. 포트를 나눠 둘을 동시에 띄울 수 있음)

실제 서버와 같은 API 모양으로 응답합니다.
- GET  /next                  next_items.json에서 차례대로 한 건 (다 돌면 처음부터)
- GET  /next?empty=1          보여줄 게 없을 때처럼 204 (앱의 빈 응답 처리 시험용)
- GET  /frames/{폴더}/{파일}  frames/{폴더}/frame_00.png … (폴더는 재사용 시 다른 기사·공용 폴더일 수 있음)
- POST /events                받은 이벤트(shown/opened)를 콘솔에 출력만, 늘 204
- GET  /health                연결 상태
- GET  /feed                  전체 목록 (디버깅용)

반복 방지는 하지 않습니다. 그건 실제 서버(B)가 합니다.

오류 시험 (목업 전용, 실제 API에는 없음): 주소에 ?case=이름 을 붙이거나,
환경 변수 MOCK_SCENARIO=이름 으로 서버를 켜면 모든 요청이 그 오류를 냅니다.
이름 목록은 shared/mock/edge/README.md 또는 GET /scenarios 에서 봅니다.
"""

import io
import itertools
import json
import os
import time
from datetime import datetime, timedelta, timezone

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from PIL import Image

from shared.mock import MOCK_DIR, MOCK_SERVER_PORT
from shared.schemas import FRAME_SIZE_PX, EventIn, Health, NextItem

FRAMES_ROOT = MOCK_DIR / "frames"
EDGE_DIR = MOCK_DIR / "edge"

app = FastAPI(title="목업 서버")

# 시작할 때 한 번 읽고 형식 검사까지 해 둔다. 목업이 깨졌으면 여기서 바로 알 수 있다.
nextItems = [
    NextItem.model_validate(item)
    for item in json.loads((MOCK_DIR / "next_items.json").read_text(encoding="utf-8"))
]
itemCycle = itertools.cycle(nextItems)


def loadEdge(name: str) -> list[dict]:
    return json.loads((EDGE_DIR / name).read_text(encoding="utf-8"))


# 잘못된 응답 본문: 스키마 오류(invalid) + 스키마는 통과하지만 규칙 위반(schema_gap)
badPayloads = {
    row["case"]: row for row in loadEdge("invalid_cases.json") + loadEdge("schema_gap_cases.json")
}
BAD_NEXT = sorted(name for name, row in badPayloads.items() if row["model"] == "NextItem")
BAD_HEALTH = sorted(name for name, row in badPayloads.items() if row["model"] == "Health")

KST = timezone(timedelta(hours=9))  # 시각은 늘 +09:00 (PC 시간대와 상관없이)
SLOW_SEC = 15  # 앱 타임아웃보다 길게
NEXT_FAULTS = {
    "empty": "204 본문 없음",
    "server_error": "503 서버 오류 (/health도 503)",
    "not_found": "404",
    "slow": f"{SLOW_SEC}초 뒤 정상 응답 (타임아웃 시험)",
    "bad_json": "200인데 깨진 JSON",
    "html_body": "200인데 HTML 본문 (프록시 오류 페이지 흉내)",
    "empty_body_200": "200인데 본문 없음",
    "json_list": "200인데 기사 하나가 아니라 목록",
    "json_null": "200인데 null",
}
FRAME_FAULTS = {
    "missing_frame": "frame_03.png만 404",
    "corrupt_frame": "frame_03.png가 PNG가 아님",
    "wrong_size_frame": "frame_03.png만 128×128",
    "no_alpha_frame": "frame_03.png만 투명 없음(RGB)",
    "empty_frame": "frame_03.png가 0바이트",
    "all_frames_missing": "6장 모두 404",
}
FAULT_FRAME = "frame_03.png"
HEALTH_FAULTS = {
    "health_degraded": "/health ok=false",
    "health_uncollected": "/health 수집 전 (시각 null)",
    "health_scheduler_stopped": "/health 서버는 켜졌지만 수집이 멈춤 (scheduler_running=false)",
}
EVENT_FAULTS = {"events_error": "POST /events가 500"}


def selectedMode(case: str | None) -> str:
    return case or os.getenv("MOCK_SCENARIO", "normal")


@app.get("/scenarios")
def getScenarios() -> dict:
    """오류 시나리오 목록 (목업 전용)."""
    return {
        "next": NEXT_FAULTS | {name: badPayloads[name]["why"] for name in BAD_NEXT},
        "frames": FRAME_FAULTS,
        "health": HEALTH_FAULTS | {name: badPayloads[name]["why"] for name in BAD_HEALTH},
        "events": EVENT_FAULTS,
    }


def nextFault(mode: str) -> Response | None:
    if mode == "empty":
        return Response(status_code=204)
    if mode == "server_error":
        return JSONResponse({"detail": "simulated server error"}, status_code=503)
    if mode == "not_found":
        return JSONResponse({"detail": "Not Found"}, status_code=404)
    if mode == "bad_json":
        return Response('{"id": "06a87cd6e52b2d42", "title": ', media_type="application/json")
    if mode == "html_body":
        return Response("<html><body>502 Bad Gateway</body></html>", media_type="text/html")
    if mode == "empty_body_200":
        return Response(b"", status_code=200, media_type="application/json")
    if mode == "json_list":
        return JSONResponse([item.model_dump() for item in nextItems[:2]])
    if mode == "json_null":
        return JSONResponse(None)
    if mode in BAD_NEXT:
        return JSONResponse(badPayloads[mode]["payload"])
    if mode in FRAME_FAULTS:
        # 프레임만 망가진 기사: 목업 전용 폴더 별칭
        faulty = nextItems[0].model_copy(update={"frames_url": f"/frames/__{mode}__/"})
        return JSONResponse(faulty.model_dump())
    return None


@app.get("/next", response_model=NextItem)
def getNext(empty: bool = False, case: str | None = None) -> NextItem | Response:
    if empty:
        return Response(status_code=204)
    mode = selectedMode(case)
    if mode == "slow":
        time.sleep(SLOW_SEC)
    fault = nextFault(mode)
    if fault is not None:
        return fault
    return next(itemCycle)


def brokenFrame(mode: str) -> Response:
    if mode in ("missing_frame", "all_frames_missing"):
        raise HTTPException(status_code=404)
    if mode == "corrupt_frame":
        return Response(b"not a PNG", media_type="image/png")
    if mode == "empty_frame":
        return Response(b"", media_type="image/png")
    buffer = io.BytesIO()
    if mode == "wrong_size_frame":
        Image.new("RGBA", (FRAME_SIZE_PX // 2,) * 2, (255, 0, 0, 128)).save(buffer, format="PNG")
    else:  # no_alpha_frame
        Image.new("RGB", (FRAME_SIZE_PX,) * 2, (255, 0, 0)).save(buffer, format="PNG")
    return Response(buffer.getvalue(), media_type="image/png")


@app.get("/frames/{subPath:path}")
def getFrame(subPath: str) -> Response:
    folder, _, fileName = subPath.rpartition("/")
    mode = folder.strip("_")
    if folder == f"__{mode}__" and mode in FRAME_FAULTS:
        if mode == "all_frames_missing" or fileName == FAULT_FRAME:
            return brokenFrame(mode)
        subPath = f"{nextItems[0].frames_url.strip('/').split('/')[-1]}/{fileName}"
    filePath = (FRAMES_ROOT / subPath).resolve()
    # ../ 같은 경로로 frames 폴더 밖 파일을 읽지 못하게 막는다.
    if FRAMES_ROOT.resolve() not in filePath.parents or not filePath.is_file():
        raise HTTPException(status_code=404)
    return FileResponse(filePath)


@app.post("/events", status_code=204)
async def postEvent(request: Request, case: str | None = None) -> Response:
    if selectedMode(case) == "events_error":
        return JSONResponse({"detail": "simulated server error"}, status_code=500)
    try:
        event = EventIn.model_validate(await request.json())
    except ValueError as error:  # 깨진 JSON, 형식 오류 → 422
        return JSONResponse({"detail": str(error)}, status_code=422)
    print(f"[목업 이벤트] {event.event} {event.id}")
    return Response(status_code=204)


@app.get("/health", response_model=Health)
def getHealth(case: str | None = None) -> Health | Response:
    mode = selectedMode(case)
    if mode in BAD_HEALTH:
        return JSONResponse(badPayloads[mode]["payload"])
    if mode == "server_error":
        return JSONResponse({"detail": "simulated server error"}, status_code=503)
    if mode == "health_degraded":
        return Health(ok=False, last_collected_at=None)
    if mode == "health_uncollected":
        return Health(ok=True, last_collected_at=None, scheduler_running=True)
    now = datetime.now(KST).isoformat(timespec="seconds")
    if mode == "health_scheduler_stopped":
        return Health(ok=True, last_collected_at=now, scheduler_running=False)
    return Health(ok=True, last_collected_at=now, scheduler_running=True)


@app.get("/feed")
def getFeed(limit: int = 50) -> dict:
    return {"items": [item.model_dump() for item in nextItems[:limit]]}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=MOCK_SERVER_PORT)
