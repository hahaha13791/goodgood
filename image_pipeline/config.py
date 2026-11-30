"""pipeline.json과 style.json 읽기.

숫자를 코드에 직접 쓰지 않고 이 두 파일에서 가져옵니다.
프레임 장수·속도·크기와 generate() 시간 제한은 팀 고정값이라 shared.schemas의 상수를 씁니다.
"""

import json
from functools import cache

from shared.config import ROOT

PIPELINE_DIR = ROOT / "image_pipeline"
ASSETS_DIR = PIPELINE_DIR / "assets"


@cache
def loadPipelineConfig() -> dict:
    """pipeline.json (사진 받기 제한, 임계값, rembg 모델 이름 등)."""
    return json.loads((PIPELINE_DIR / "pipeline.json").read_text(encoding="utf-8"))


@cache
def loadStyle() -> dict:
    """styles/style.json (선 굵기, 카테고리 색, 흰 테두리 등)."""
    return json.loads((PIPELINE_DIR / "styles" / "style.json").read_text(encoding="utf-8"))
