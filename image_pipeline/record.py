"""C 내부 기록: 어떤 경로로 그림이 나왔는지, 처음 실패한 이유, 품질 점수.

공통 스키마(FrameMeta)에는 넣지 않는 값이라 C만 읽는다.
generated/debug/{id}/result.json 에 남긴다. 같은 기사를 다시 돌리면 {id}_2, {id}_3 …
"""

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

from shared.config import ROOT

DEBUG_DIR = ROOT / "generated" / "debug"

# 그림이 나온 경로
Source = Literal["photo", "ai", "default"]

# 사진(또는 Claude가 그린 그림)이 실패한 이유
FailReason = Literal[
    "no_image", "bad_image", "cutout_too_small", "low_quality", "timeout", "internal"
]


@dataclass
class Record:
    """result.json 한 건에 남기는 내용."""

    id: str
    source: Source
    photo_error: FailReason | None = None
    ai_error: FailReason | None = None
    # 기사 사진의 품질 점수(0~1, processors/quality.py). 점수를 매기기 전에 멈췄으면 None
    quality: float | None = None
    elapsed_sec: float = 0.0
    # 돌려준 프레임 폴더. AI 그림과 기본 그림은 여러 기사가 같은 공용 폴더를 가리킨다
    frame_dir: str = ""


def writeRecord(record: Record, folderName: str, debugDir: Path = DEBUG_DIR) -> Path:
    """기록 파일을 쓰고 경로를 돌려준다."""
    recordDir = debugDir / folderName
    recordDir.mkdir(parents=True, exist_ok=True)
    recordPath = recordDir / "result.json"
    recordPath.write_text(
        json.dumps(asdict(record), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return recordPath
