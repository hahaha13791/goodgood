"""공통 스키마 = 파트 간 호출 규칙.

    from shared.schemas import PipelineInput, FrameMeta, NextItem, EventIn, Health

- article.py : NewsBase(공통 뼈대), PipelineInput(B → C)
- frames.py  : FrameMeta(C → B·A, meta.json)
- feed.py    : NextItem·EventIn·Health(B ↔ A 서버 API)

각 파트 내부 형식(앱 설정, DB, 중간 결과)은 각자 폴더에 둔다.
"""

from shared.schemas.article import (
    CATEGORIES,
    GENERATE_TIMEOUT_SEC,
    Category,
    NewsBase,
    ObjectType,
    PipelineInput,
)
from shared.schemas.feed import EventIn, EventType, Health, NextItem
from shared.schemas.frames import FRAME_COUNT, FRAME_FPS, FRAME_SIZE_PX, FrameMeta

__all__ = [
    "CATEGORIES",
    "Category",
    "GENERATE_TIMEOUT_SEC",
    "EventIn",
    "EventType",
    "FRAME_COUNT",
    "FRAME_FPS",
    "FRAME_SIZE_PX",
    "FrameMeta",
    "Health",
    "NewsBase",
    "NextItem",
    "ObjectType",
    "PipelineInput",
]
