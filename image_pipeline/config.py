"""pipeline.json과 style.json 읽기.

숫자를 코드에 직접 쓰지 않고 이 두 파일에서 가져옵니다.
style.json을 못 읽을 때를 위해 같은 값을 DEFAULT_STYLE에도 둡니다(둘이 같은지는 테스트가 봅니다).
프레임 장수·속도·크기와 generate() 시간 제한은 팀 고정값이라 shared.schemas의 상수를 씁니다.
"""

import copy
import json
import logging
import math
import re
from functools import cache
from pathlib import Path

from shared.config import ROOT
from shared.schemas import CATEGORIES, FRAME_SIZE_PX

logger = logging.getLogger(__name__)

PIPELINE_DIR = ROOT / "image_pipeline"
ASSETS_DIR = PIPELINE_DIR / "assets"
STYLE_PATH = PIPELINE_DIR / "styles" / "style.json"

# style.json의 색은 "#rrggbb" 모양만 받는다
COLOR_PATTERN = re.compile(r"#[0-9a-fA-F]{6}")
# 굵기·여백(px)의 상한. 프레임의 1/8: padding_px가 1/4(64)이면 placeholder.py의 동그라미가 점이 된다
MAX_STYLE_PX = FRAME_SIZE_PX // 8
STYLE_PX_KEYS = ("line_width_px", "border_width_px", "padding_px")
STYLE_COLOR_KEYS = ("line_color", "border_color", "silhouette_color")
# 안티앨리어싱과 크기 바꾸기로 그림 가장자리가 대상 밖으로 더 번지는 몫(프레임 px)
EDGE_BLEED_PX = 2

# style.json을 못 읽거나 값 하나가 틀렸을 때 그 자리에 쓰는 값.
# 주의: style.json과 같은 값으로 둔다. 한쪽만 고치면 test_default_style_matches_repo_file이 알려 준다.
DEFAULT_STYLE: dict = {
    "line_width_px": 6,
    "line_color": "#222222",
    "border_width_px": 8,
    "border_color": "#ffffff",
    "silhouette_color": "#3a3f4b",
    "padding_px": 24,
    "category_colors": {
        "politics": "#4a6fd9",
        "economy": "#2e9e6b",
        "society": "#d9874a",
        "world": "#3fa7c4",
        "tech": "#9c81ee",
        "entertainment": "#d94a8c",
        "sports": "#3cb043",
        "life": "#e0b030",
        "disaster": "#d94a4a",
        "etc": "#8a8f98",
    },
}


@cache
def loadPipelineConfig() -> dict:
    """pipeline.json (사진 받기 제한, 임계값, rembg 모델 이름 등)."""
    return json.loads((PIPELINE_DIR / "pipeline.json").read_text(encoding="utf-8"))


@cache
def loadStyle() -> dict:
    """styles/style.json (선 굵기, 카테고리 색, 흰 테두리 등). 고친 값은 프로그램을 다시 켜면 반영된다."""
    return readStyle(STYLE_PATH)


def readStyle(stylePath: Path) -> dict:
    """style.json을 읽는다. 틀린 값 때문에 그림 만들기가 멈추지 않게 기본값으로 채운다.

    파일이 없거나 깨졌으면 전부, 값 하나가 없거나 틀렸으면 그 값만 DEFAULT_STYLE을 쓰고 경고 로그를 남긴다.
    팀이 카테고리 색을 직접 고치는 파일이라 이렇게 둔다.
    흰 테두리가 사진 그림의 여백보다 굵으면 프레임 밖으로 잘리므로 maxBorderPx로 줄이고 경고 로그를 남긴다.
    """
    style = _readStyleFile(stylePath)
    limitPx = maxBorderPx(style["line_width_px"])
    if style["border_width_px"] > limitPx:
        logger.warning(
            "border_width_px(%d)가 사진 그림의 여백보다 굵어 프레임 밖으로 잘리므로 %d로 줄여 씀",
            style["border_width_px"],
            limitPx,
        )
        style["border_width_px"] = limitPx
    return style


def maxBorderPx(lineWidthPx: int) -> int:
    """사진 그림의 흰 테두리가 프레임 밖으로 잘리지 않는 가장 굵은 값(프레임 px).

    cleanCutout은 대상의 긴 변 × cutout_margin_ratio만큼 사방에 여백을 둔다. 프레임에서는
    프레임 × 비율 ÷ (1 + 2 × 비율)(지금 약 21.3px)이고, 바깥 선 절반 + 흰 테두리 + 번지는 몫 +
    살랑임(sway_px, 선이 바깥으로 밀리는 양)이 이보다 좁아야 한다. 지금 선 굵기 6px, 살랑임 3px이면 13px까지다.
    """
    config = loadPipelineConfig()
    ratio = config["cutout_margin_ratio"]
    marginPx = FRAME_SIZE_PX * ratio / (1 + 2 * ratio)
    usedPx = lineWidthPx / 2 + EDGE_BLEED_PX + config["sway_px"]
    # 여백보다 "좁아야" 하므로, 딱 맞는 정수일 때도 1을 뺀다
    return max(0, math.ceil(marginPx - usedPx) - 1)


def _readStyleFile(stylePath: Path) -> dict:
    """style.json의 값을 하나씩 확인해 틀린 값만 DEFAULT_STYLE로 채운다."""
    style = copy.deepcopy(DEFAULT_STYLE)
    try:
        # 메모장·PowerShell 5.1이 앞에 붙이는 BOM이 있어도 읽는다
        loaded = json.loads(stylePath.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        logger.warning("style.json을 읽지 못해 기본 스타일을 씀: %s", error)
        return style
    if not isinstance(loaded, dict):
        logger.warning("style.json이 {}로 묶인 객체가 아니라 기본 스타일을 씀")
        return style
    for key in STYLE_PX_KEYS:
        style[key] = _validOrDefault(key, loaded.get(key), _isStylePx, style[key])
    for key in STYLE_COLOR_KEYS:
        style[key] = _validOrDefault(key, loaded.get(key), _isColor, style[key])
    categoryColors = loaded.get("category_colors")
    if not isinstance(categoryColors, dict):
        categoryColors = {}
    for category in CATEGORIES:
        style["category_colors"][category] = _validOrDefault(
            f"category_colors.{category}",
            categoryColors.get(category),
            _isColor,
            style["category_colors"][category],
        )
    return style


def _validOrDefault(name: str, value, isValid, default):
    if isValid(value):
        return value
    logger.warning("style.json의 %s 값이 없거나 틀려서 기본값 %r을 씀: %r", name, default, value)
    return default


def _isStylePx(value) -> bool:
    # 주의: True/False도 int라서 따로 거른다
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= MAX_STYLE_PX


def _isColor(value) -> bool:
    return isinstance(value, str) and COLOR_PATTERN.fullmatch(value) is not None
