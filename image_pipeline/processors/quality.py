"""⑩ 배경을 지운 대상에 품질 점수 매기기.

그림으로 만들었을 때 무엇인지 알아보기 어려울 대상을 0~1 점수로 잡는다. 실제 기사 사진에서
알아보기 어려웠던 것은 넷이었다: 전경·간판처럼 옆으로 넓은 것, 군중처럼 여러 조각으로 나뉜 것,
얼굴 클로즈업처럼 사진 위쪽에서 잘린 것, 본회의장·전시장처럼 무엇이 대상인지 배경 제거가 확신하지
못해 반투명하게 남긴 것. 신호마다 0~1로 바꾸고 가장 낮은 값을 점수로 쓴다.
신호가 pipeline.json의 기준값과 같으면 0.5가 되게 바꾸므로, min_quality가 0.5이면 신호 하나라도
기준을 넘으면 미달이다.

cutout.removeBackground 결과(원래 사진 크기)를 받는다. cleanCutout 결과는 대상을 잘라 가운데에
놓아서 사진 위쪽에서 잘렸는지 알 수 없다.
"""

from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image

from image_pipeline.config import loadPipelineConfig
from image_pipeline.context import StageError

# 사진 위쪽 테두리에서 이 두께 안에 대상이 있으면 닿았다고 본다.
# rembg 마스크 가장자리가 한두 px 안쪽에서 끝나는 경우가 있어서 1px보다 넉넉히 본다.
TOP_BAND_PX = 3
# 투명도가 이 값(255가 완전 불투명) 이상이면 배경 제거가 대상이라고 확신한 곳으로 본다
SURE_ALPHA = 230
# 옆으로 넓음 점수가 1이 되는 가로 ÷ 세로(정사각형, 이보다 세로로 길면 모두 1)
BEST_WIDE_RATIO = 1.0
# 옆으로 넓음 점수가 0이 되는 가로 ÷ 세로. pipeline.json의 quality_max_wide_ratio는 이보다 작아야 한다
WORST_WIDE_RATIO = 4.0
# 점수는 소수 셋째 자리까지 쓴다. 기록(result.json)에 남는 값과 미달 판단에 쓰는 값을 같게 하려고
# 여기서 자른다(자르지 않으면 기록은 0.5인데 0.4999라 미달인 경우가 생긴다).
SCORE_DECIMALS = 3


@dataclass(frozen=True)
class CutoutSignals:
    """품질 점수를 매기는 재료. 모두 남긴 덩어리(cleanCutout이 남기는 것과 같은 덩어리) 기준."""

    # 대상을 감싼 네모의 가로 ÷ 세로
    wideRatio: float
    # 남긴 덩어리 ÷ 배경 제거 뒤 남은 모든 조각 (투명도의 합으로 센다)
    mainPieceRatio: float
    # 사진 위쪽 테두리 중 대상이 닿은 길이의 비율
    topTouchRatio: float
    # 남긴 덩어리 중 반투명(SURE_ALPHA 미만)한 곳의 비율
    softRatio: float


def measureCutout(cutImage: Image.Image) -> CutoutSignals:
    """배경 제거 결과에서 신호 네 개를 잰다. 남은 대상이 없으면 StageError(cutout_too_small)."""
    config = loadPipelineConfig()
    alpha = np.asarray(cutImage.convert("RGBA"))[..., 3]
    mask = (alpha >= config["cutout_alpha_threshold"]).astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    if count <= 1:
        raise StageError("cutout_too_small", "배경 제거 뒤 남은 대상이 없음")
    # 주의: cleanCutout과 같은 덩어리를 봐야 실제로 그릴 대상의 점수가 된다. 그래서 넓이가 아니라
    # cleanCutout처럼 투명도의 합으로 고른다.
    alphaSums = np.bincount(labels.ravel(), weights=alpha.ravel(), minlength=count)
    largest = 1 + int(np.argmax(alphaSums[1:]))
    width = stats[largest, cv2.CC_STAT_WIDTH]
    height = stats[largest, cv2.CC_STAT_HEIGHT]
    topBand = labels[:TOP_BAND_PX] == largest
    keptAlpha = alpha[labels == largest]
    return CutoutSignals(
        wideRatio=float(width / height),
        # 비율도 투명도의 합으로 센다. 넓이로 세면 cleanCutout이 버리는 옅은 안개가 점수를 깎는다.
        mainPieceRatio=float(alphaSums[largest] / alphaSums[1:].sum()),
        topTouchRatio=float(topBand.any(axis=0).mean()),
        softRatio=float((keptAlpha < SURE_ALPHA).mean()),
    )


def scoreSignals(signals: CutoutSignals) -> float:
    """신호 네 개를 0~1 점수로. 신호마다 기준값에서 0.5가 되게 바꾼 것 중 가장 낮은 값."""
    config = loadPipelineConfig()
    score = min(
        _toScore(
            signals.wideRatio, BEST_WIDE_RATIO, config["quality_max_wide_ratio"], WORST_WIDE_RATIO
        ),
        _toScore(signals.mainPieceRatio, 1.0, config["quality_min_main_piece_ratio"], 0.0),
        _toScore(signals.topTouchRatio, 0.0, config["quality_max_top_touch_ratio"], 1.0),
        _toScore(signals.softRatio, 0.0, config["quality_max_soft_ratio"], 1.0),
    )
    return round(score, SCORE_DECIMALS)


def scoreCutout(cutImage: Image.Image) -> float:
    """배경 제거 결과의 품질 점수(0~1). pipeline.json의 min_quality 미만이면 알아보기 어려운 그림이다."""
    return scoreSignals(measureCutout(cutImage))


def _toScore(value: float, best: float, limit: float, worst: float) -> float:
    """best에서 1, limit에서 0.5, worst에서 0인 꺾은선으로 바꾼다. 범위 밖은 1이나 0.

    예: 옆으로 넓음(best 1.0, limit 1.8, worst 4.0)에서 1.4 → 0.75, 2.9 → 0.25
    limit이 best와 worst 사이에 있지 않으면 ValueError(pipeline.json 기준값을 잘못 적은 것).
    """
    # 주의: 기준값이 끝값 밖에 있으면 꺾은선이 뒤집혀 나쁠수록 점수가 오른다. 조용히 틀리지 않게 멈춘다
    if not (best < limit < worst or worst < limit < best):
        raise ValueError(f"품질 기준값 {limit}이 좋은 값 {best}과 나쁜 값 {worst} 사이에 있지 않음")
    points = sorted([(best, 1.0), (limit, 0.5), (worst, 0.0)])
    return float(np.interp(value, [x for x, _ in points], [y for _, y in points]))
