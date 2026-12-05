"""⑥ 윤곽선 → SVG.

바깥 윤곽은 흰 면과 테두리 선으로, 안쪽 선은 선으로 그린다.
좌표는 작업 크기(line_work_px) 그대로 쓰고 viewBox로 프레임 크기(256px)에 맞춘다.
색은 기본값이고 카테고리 스타일(#42)에서 바꾼다. 굵기는 style.json의 line_width_px(프레임 기준).
"""

import numpy as np

from image_pipeline.config import loadStyle
from image_pipeline.context import StageError
from shared.schemas import FRAME_SIZE_PX

DEFAULT_FILL_COLOR = "#ffffff"
DEFAULT_LINE_COLOR = "#222222"
# 안쪽 선은 바깥 테두리보다 가늘게 그린다
INNER_LINE_WIDTH_RATIO = 0.5


def contoursToSvg(
    outline: list[np.ndarray], lines: list[np.ndarray], workPx: int, sizePx: int = FRAME_SIZE_PX
) -> str:
    """바깥 윤곽선과 안쪽 선을 sizePx 크기 SVG 문자열로 만든다.

    바깥 윤곽선이 하나도 없으면 그릴 대상이 없으므로 StageError(low_quality).
    """
    if not outline:
        raise StageError("low_quality", "선 그림을 만들 바깥 윤곽선이 없음")
    # 굵기 설정은 프레임(256px) 기준이라 작업 크기 좌표로 바꾼다
    outlineWidth = loadStyle()["line_width_px"] * workPx / sizePx
    innerWidth = outlineWidth * INNER_LINE_WIDTH_RATIO
    outlinePath = " ".join(_pathData(part) for part in outline)
    linePaths = "".join(f'<path d="{_pathData(line)}"/>' for line in lines)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{sizePx}" height="{sizePx}" '
        f'viewBox="0 0 {workPx} {workPx}">'
        f'<path class="outline" d="{outlinePath}" fill="{DEFAULT_FILL_COLOR}" fill-rule="evenodd" '
        f'stroke="{DEFAULT_LINE_COLOR}" stroke-width="{outlineWidth:.1f}" stroke-linejoin="round"/>'
        f'<g class="lines" fill="none" stroke="{DEFAULT_LINE_COLOR}" '
        f'stroke-width="{innerWidth:.1f}" stroke-linecap="round" stroke-linejoin="round">'
        f"{linePaths}</g></svg>"
    )


def _pathData(points: np.ndarray) -> str:
    """점 목록을 닫힌 SVG 경로로. 예: M10.0,20.0 L30.0,40.0 L50.0,60.0 Z"""
    coords = [f"{x:.1f},{y:.1f}" for x, y in np.asarray(points).reshape(-1, 2)]
    return f"M{coords[0]} L{' '.join(coords[1:])} Z"
