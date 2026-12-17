"""B ↔ A 데이터 형식: 앱이 서버 API로 주고받는 것."""

from typing import Literal

from pydantic import BaseModel, Field

from shared.schemas.article import NewsBase

# shown: 실제로 화면에 띄움, opened: 카드를 눌러 원문을 엶.
EventType = Literal["shown", "opened"]


class NextItem(NewsBase):
    """GET /next 응답 한 건 = NewsBase + 카드 내용 + 플립북. 보여줄 게 없으면 서버는 204.

    NewsBase 칸 중 앱에 필요 없는 것(object_en 등)은 A가 걸러서 쓴다.
    """

    # 카드
    title: str
    source: str | None = None
    published_at: str | None = Field(default=None, description="ISO 8601, +09:00")
    url: str = Field(description="원문 주소. 카드를 누르면 앱이 브라우저로 연다")
    summary: str = ""

    # 플립북: SERVER_URL + frames_url + frame_00.png … 를 받는다.
    # 장수·속도는 고정(shared.schemas.FRAME_COUNT, FRAME_FPS)이라 칸이 없다.
    frames_url: str = Field(
        description="서버 기준 상대 주소 = FrameMeta.framesUrl(). 예: /frames/{폴더}/"
    )


class EventIn(BaseModel):
    """POST /events 요청. 서버는 늘 204로 받는다(모르는 id, 같은 이벤트 중복도 오류 없이 무시)."""

    id: str = Field(pattern=r"^[0-9a-f]{16}$")
    event: EventType


class Health(BaseModel):
    """GET /health 응답."""

    ok: bool = Field(description="서버가 응답한다. 수집이 멈춰도 true")
    last_collected_at: str | None = Field(
        default=None, description="ISO 8601, +09:00. 예: 2026-11-24T19:20:00+09:00"
    )
    # 기본값 false: 이 칸이 없는 예전 응답도 검사를 통과하고, 모르면 멈춘 것으로 본다.
    scheduler_running: bool = Field(
        default=False,
        description="수집·분석·C 호출 스케줄러가 도는지. ok=true인데 false면 서버는 켜졌지만 수집이 멈춤",
    )
