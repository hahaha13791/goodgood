"""⑧ 플립북 프레임 효과: 선 그림 한 장을 좌우로 살랑거리는 6장으로 만든다.

그림 맨 아래 가운데를 붙박아 두고 그림 전체를 오뚝이처럼 왼쪽·오른쪽으로 조금씩 기울인다(살랑임).
점마다 따로 옮기지 않고 전체를 함께 돌리므로 그림 모양은 그대로이고, 안쪽 선도 바깥 선에서 떨어지지 않는다.
기울기는 6장에 한 번 왕복하는 사인 곡선이라, 마지막 장에서 첫 장으로 넘어갈 때도 이어진다.
무작위 값을 쓰지 않아서 같은 선이면 언제 돌려도 같은 6장이 나온다.
"""

import math

import numpy as np

from image_pipeline.config import loadPipelineConfig
from shared.schemas import FRAME_COUNT, FRAME_SIZE_PX

# 첫 장이 한 번 왕복 중 어디인지(0~1).
# 주의: 0에서 시작하면 기울기가 0, 0.87, 0.87, 0, -0.87, -0.87로 겹쳐 6장 중 3장만 다른 그림이 된다
START_TURN = 1 / 24


def swayFrames(
    outline: list[np.ndarray], lines: list[np.ndarray], workPx: int
) -> list[tuple[list[np.ndarray], list[np.ndarray]]]:
    """프레임 FRAME_COUNT장 각각의 (바깥 윤곽선, 안쪽 선). 점은 작업 크기(workPx) 좌표.

    세기는 pipeline.json의 sway_px(프레임 기준). 붙박이 점에서 가장 먼 점이 움직이는 거리라서,
    그림 크기와 상관없이 어떤 점도 이보다 많이 움직이지 않는다. outline은 비어 있지 않아야 한다.
    """
    outlinePoints = np.concatenate(outline)
    xs, ys = outlinePoints.T
    pivot = np.array([(xs.min() + xs.max()) / 2, ys.max()], dtype=np.float64)
    radiusPx = np.linalg.norm(outlinePoints - pivot, axis=1).max()
    maxAngle = loadPipelineConfig()["sway_px"] * workPx / FRAME_SIZE_PX / radiusPx
    frameLines = []
    for index in range(FRAME_COUNT):
        angle = maxAngle * math.sin(2 * math.pi * (START_TURN + index / FRAME_COUNT))
        frameLines.append(
            (
                [_rotate(part, pivot, angle) for part in outline],
                [_rotate(line, pivot, angle) for line in lines],
            )
        )
    return frameLines


def _rotate(points: np.ndarray, pivot: np.ndarray, angle: float) -> np.ndarray:
    """점들을 pivot을 중심으로 angle(라디안)만큼 돌린다. 양수면 오른쪽으로 기운다(y가 아래로 가는 좌표)."""
    cos, sin = math.cos(angle), math.sin(angle)
    # 행 벡터에 곱하므로 보통 쓰는 회전 행렬을 뒤집은 모양이다
    rotated = (points - pivot) @ np.array([[cos, sin], [-sin, cos]]) + pivot
    return rotated.astype(np.float32)
