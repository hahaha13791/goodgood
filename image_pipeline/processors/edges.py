"""④ 자동 임계값 엣지, ⑤ 윤곽선 찾기·작은 선 지우기·점 줄이기.

순서: toWorkImage → findOutline(바깥 윤곽) + detectEdges(안쪽 선) → findLines(선 나누기·잡티 지우기)

정리된 그림(cleanCutout·makeSilhouette 결과)은 사진마다 크기가 76~1200px로 제각각이라,
먼저 작업 크기(line_work_px)로 맞춘다. 그래야 선 길이·두께 같은 기준값을 그림 크기와 상관없이
하나로 쓸 수 있다.
"""

import cv2
import numpy as np
from PIL import Image

from image_pipeline.config import loadPipelineConfig

# 투명도가 이 값 이상이면 대상으로 본다 (정리된 그림은 0 아니면 255라 가운데 값을 쓴다)
SUBJECT_ALPHA = 128


def toWorkImage(cleanImage: Image.Image) -> Image.Image:
    """정리된 그림을 작업 크기(line_work_px) 정사각형으로 맞춘다. 대상은 불투명, 나머지는 투명."""
    workPx = loadPipelineConfig()["line_work_px"]
    resized = cleanImage.convert("RGBA").resize((workPx, workPx), Image.Resampling.LANCZOS)
    pixels = np.asarray(resized).copy()
    # 크기를 바꾸면 가장자리 투명도가 섞이므로 다시 0/255로 나눈다
    pixels[..., 3] = np.where(pixels[..., 3] >= SUBJECT_ALPHA, 255, 0)
    return Image.fromarray(pixels, "RGBA")


def subjectMask(workImage: Image.Image) -> np.ndarray:
    """대상 부분만 1인 마스크."""
    return (np.asarray(workImage.getchannel("A")) >= SUBJECT_ALPHA).astype(np.uint8)


def findOutline(workImage: Image.Image) -> list[np.ndarray]:
    """대상의 바깥 윤곽선과 안쪽 구멍의 윤곽선 목록. 대상이 없으면 빈 목록."""
    contours, _ = cv2.findContours(subjectMask(workImage), cv2.RETR_CCOMP, cv2.CHAIN_APPROX_NONE)
    return list(contours)


def detectEdges(workImage: Image.Image) -> np.ndarray:
    """대상 안쪽의 선(밝기가 크게 바뀌는 곳)을 찾아 0/255 그림으로 돌려준다.

    Canny의 위아래 기준은 대상 밝기의 가운데 값에서 edge_sigma만큼 벌려 사진마다 자동으로 정한다.
    바깥 윤곽 바로 안쪽(edge_inset_px)은 비워서 윤곽선이 두 겹으로 생기지 않게 한다.
    배경(투명한 곳)에는 선이 생기지 않는다.
    """
    config = loadPipelineConfig()
    pixels = np.asarray(workImage.convert("RGBA"))
    mask = subjectMask(workImage)
    if not mask.any():
        return np.zeros(mask.shape, np.uint8)
    gray = cv2.cvtColor(np.ascontiguousarray(pixels[..., :3]), cv2.COLOR_RGB2GRAY)
    gray = cv2.GaussianBlur(gray, (0, 0), config["edge_blur_px"])
    lowerThreshold, upperThreshold = _autoThresholds(gray[mask == 1], config["edge_sigma"])
    edgeImage = cv2.Canny(gray, lowerThreshold, upperThreshold)
    insetPx = config["edge_inset_px"]
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * insetPx + 1, 2 * insetPx + 1))
    inside = cv2.erode(mask, kernel)
    edgeImage[inside == 0] = 0
    return edgeImage


def _autoThresholds(subjectGray: np.ndarray, sigma: float) -> tuple[int, int]:
    """대상 밝기의 가운데 값 ± sigma로 Canny 기준을 정한다.

    주의: 아주 어두운 대상은 가운데 값이 0 근처라 기준도 0이 되어 잡티가 모두 선이 된다.
    그래서 아래 기준에 최소값(edge_min_threshold)을 둔다.
    """
    minThreshold = loadPipelineConfig()["edge_min_threshold"]
    median = float(np.median(subjectGray))
    lowerThreshold = max(minThreshold, int((1 - sigma) * median))
    upperThreshold = max(lowerThreshold + 1, min(255, int((1 + sigma) * median)))
    return lowerThreshold, upperThreshold


def findLines(edgeImage: np.ndarray) -> list[np.ndarray]:
    """안쪽 선 그림을 이어진 선 하나하나로 나누고, 짧은 선(잡티)은 버린다.

    선 하나는 그 선을 둘러싼 윤곽선(점 목록)이다. 길이는 선을 이루는 픽셀 수로 잰다
    (선 두께가 1px이라 픽셀 수가 곧 길이). min_contour_length_px보다 짧으면 버린다.
    바깥 윤곽선(findOutline)은 따로 다루므로 여기서 지워지지 않는다.
    """
    minLengthPx = loadPipelineConfig()["min_contour_length_px"]
    count, labels, stats, _ = cv2.connectedComponentsWithStats(
        (edgeImage > 0).astype(np.uint8), connectivity=8
    )
    lines: list[np.ndarray] = []
    for label in range(1, count):
        left, top, width, height, lengthPx = stats[label]
        if lengthPx < minLengthPx:
            continue
        piece = (labels[top : top + height, left : left + width] == label).astype(np.uint8)
        contours, _ = cv2.findContours(
            piece, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE, offset=(int(left), int(top))
        )
        lines.extend(contours)
    return lines


def drawLines(
    workImage: Image.Image, outline: list[np.ndarray], lines: list[np.ndarray]
) -> Image.Image:
    """확인용 그림: 흰 바탕에 바깥 윤곽선(검정)과 안쪽 선(파랑)."""
    size = workImage.size
    canvas = np.full((size[1], size[0], 3), 255, np.uint8)
    cv2.drawContours(canvas, lines, -1, (40, 90, 200), 1)
    cv2.drawContours(canvas, outline, -1, (0, 0, 0), 1)
    return Image.fromarray(canvas, "RGB")


def simplifyContours(edgeImage: np.ndarray, minLengthPx: int) -> list[np.ndarray]:
    """짧은 선을 버리고 남은 윤곽선의 점 개수를 줄인다."""
    raise NotImplementedError  # TODO(#40): P5-3
