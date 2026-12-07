"""② rembg 배경 제거·마스크 정리, ③ 인물 실루엣.

순서: removeBackground → cleanCutout → (인물이고 pipeline.json의 person_silhouette가 켜져 있으면) makeSilhouette
"""

import logging
import math
import threading

import cv2
import numpy as np
from PIL import Image, ImageColor

from image_pipeline.config import loadPipelineConfig, loadStyle
from image_pipeline.context import StageError
from shared.schemas import FRAME_SIZE_PX

logger = logging.getLogger(__name__)

_sessionLock = threading.Lock()
_session = None
_hasLoggedMissingModel = False
# 메운 구멍을 둘레 색으로 칠할 때 둘레를 보는 거리
HOLE_INPAINT_RADIUS_PX = 3

# 다듬기로 떼어 낸 부분 중 넓이가 다듬는 틀(원) 넓이의 이 배수 이하이고 몸통 한 곳에만 붙은 것을
# 잔털로 보고 버린다. 그보다 크면 가는 팔처럼 길게 뻗은 부위라서 지킨다.
SPUR_MAX_AREA_IN_KERNELS = 4
# 다듬은 뒤 넓이가 이 비율보다 많이 줄면 다듬기 전 모양을 쓴다 (마지막 안전장치).
MAX_SMOOTH_AREA_LOSS = 0.1


def findModelFile() -> str | None:
    """pipeline.json의 rembg 모델 파일이 이 PC에 있으면 그 경로, 없으면 None. 내려받지 않는다."""
    from rembg import sessions  # 주의: rembg는 import만으로 1~2초 걸려서 처음 쓸 때 부른다

    modelName = loadPipelineConfig()["rembg_model"]
    try:
        sessionClass = next((c for c in sessions.sessions_class if c.name() == modelName), None)
        if sessionClass is None:
            raise StageError("internal", f"rembg에 없는 모델 이름: {modelName}")
        return sessionClass.resolve_existing(f"{modelName}.onnx")
    except AttributeError as error:
        # 주의: sessions_class·resolve_existing은 rembg 2.0.88 기준이다. 버전이 다르면 이름이 없을 수 있다.
        raise StageError("internal", f"rembg 버전이 달라 모델 위치를 못 찾음: {error}") from error


def getSession():
    """rembg 세션(모델을 메모리에 올린 것)을 한 번만 만들어 다시 쓴다. 실패하면 StageError(internal).

    주의: rembg는 모델 파일이 없으면 그 자리에서 약 170MB를 내려받는다. 60초 안에 끝나지 않고
    인터넷이 없으면 멈추므로, 파일이 없으면 받지 않고 끝낸다.
    """
    global _session
    with _sessionLock:
        if _session is None:
            from rembg import new_session

            modelName = loadPipelineConfig()["rembg_model"]
            if findModelFile() is None:
                _logMissingModel(modelName)
                raise StageError(
                    "internal",
                    f"rembg 모델 파일 없음: {modelName} (python -m image_pipeline.download_models)",
                )
            logger.info("rembg 모델 읽기: %s", modelName)
            try:
                _session = new_session(modelName)
            except Exception as error:
                # 받다 만 파일처럼 모델 파일이 깨진 경우
                logger.error("rembg 모델을 읽지 못함: %s (%s)", modelName, error)
                raise StageError("internal", f"rembg 모델을 읽지 못함: {modelName}") from error
        return _session


def _logMissingModel(modelName: str) -> None:
    """모델 파일이 없다는 것을 처음 한 번은 크게 알린다. 이대로면 모든 기사가 기본 그림이 된다."""
    global _hasLoggedMissingModel
    if not _hasLoggedMissingModel:
        logger.error(
            "rembg 모델 파일 없음: %s. 사진이 모두 기본 그림으로 나간다. "
            "python -m image_pipeline.download_models 로 받아 둘 것",
            modelName,
        )
        _hasLoggedMissingModel = True


def removeBackground(photo: Image.Image) -> Image.Image:
    """사진의 배경을 지운 RGBA 이미지를 돌려준다. 실패하면 StageError(internal).

    rembg에서는 마스크(대상일수록 흰 흑백 그림)만 받아 원래 사진에 투명도로 붙인다.
    rembg가 돌려주는 색 있는 결과는 반투명 부분의 색이 검은색 쪽으로 섞여 있어서 쓰지 않는다.
    """
    rgbPhoto = photo.convert("RGB")
    session = getSession()
    try:
        mask = _runRembg(rgbPhoto, session)
    except Exception as error:
        raise StageError("internal", f"배경 제거 실패: {type(error).__name__}") from error
    if not isinstance(mask, Image.Image) or mask.size != rgbPhoto.size:
        raise StageError("internal", "배경 제거 결과가 사진과 맞지 않음")
    result = rgbPhoto.copy()
    result.putalpha(mask.convert("L"))
    return result


def cleanCutout(cutImage: Image.Image) -> Image.Image:
    """배경 제거 결과를 정리한다: 가장 큰 덩어리만 남기고 작은 구멍을 메운 뒤, 대상 크기로 잘라
    여백을 둔 정사각형 가운데에 놓는다. 대상은 불투명, 나머지는 완전히 투명하게 만든다.

    대상이 사진 넓이의 min_cutout_ratio보다 작거나 긴 변이 min_cutout_side_px보다 짧으면
    cutout_too_small, 사진 넓이의 max_cutout_ratio보다 크면(배경을 거의 못 지움) low_quality.
    """
    config = loadPipelineConfig()
    pixels = np.asarray(cutImage.convert("RGBA"))
    alpha = pixels[..., 3]
    # 주의: 모델에 따라 대상 일부(흰 눈사람 몸통, 연한 막대 등)를 반투명으로 남긴다. 불투명만
    # 세면 대상이 반쯤 사라져서, 꽤 투명한 부분까지 대상으로 본다. 근거는 docs/rembg_model_comparison.md
    mask = (alpha >= config["cutout_alpha_threshold"]).astype(np.uint8)
    count, labels, _, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    if count <= 1:
        raise StageError("cutout_too_small", "배경 제거 뒤 남은 대상이 없음")
    # 덩어리는 픽셀 수가 아니라 투명도의 합으로 고른다. 넓게 퍼진 옅은 안개보다
    # 불투명한 대상이 남게 하려는 것.
    # 주의: 막대그래프·군중처럼 떨어진 조각이 여러 개인 대상은 한 조각만 남는다. 남긴 조각의 비율이
    # 작으면 quality.measureCutout의 mainPieceRatio로 품질 점수를 깎는다.
    alphaSums = np.bincount(labels.ravel(), weights=alpha.ravel(), minlength=count)
    largest = 1 + int(np.argmax(alphaSums[1:]))
    largestMask = labels == largest
    mask = _fillSmallHoles(largestMask.astype(np.uint8), config["max_hole_fill_ratio"])

    areaRatio = float(mask.mean())
    if areaRatio < config["min_cutout_ratio"]:
        raise StageError("cutout_too_small", f"대상이 너무 작음: 사진의 {areaRatio:.1%}")
    if areaRatio > config["max_cutout_ratio"]:
        raise StageError("low_quality", f"배경을 거의 못 지움: 사진의 {areaRatio:.1%}")
    _, _, width, height = cv2.boundingRect(mask)
    if max(width, height) < config["min_cutout_side_px"]:
        # 작은 사진 속 작은 대상은 프레임(256px)으로 키우면 뭉개진다
        raise StageError("cutout_too_small", f"대상이 너무 작음: {width}x{height}px")

    cleaned = pixels.copy()
    filledHoles = (mask == 1) & ~largestMask
    if filledHoles.any():
        # 주의: 메운 구멍 안의 색은 구멍 너머 사진 배경이다(예: 컵 손잡이 너머 줄무늬).
        # 그대로 두면 선 찾기 단계가 배경 무늬를 대상의 선으로 그린다. 둘레 대상 색으로 칠한다.
        cleaned[..., :3] = cv2.inpaint(
            np.ascontiguousarray(pixels[..., :3]),
            filledHoles.astype(np.uint8),
            HOLE_INPAINT_RADIUS_PX,
            cv2.INPAINT_TELEA,
        )
    return _centerSubject(cleaned, mask)


def checkDrawing(drawing: Image.Image) -> None:
    """AI가 투명 배경에 그린 그림을 쓸 수 있는지 cleanCutout과 같은 넓이 기준으로 본다.

    그린 것이 min_cutout_ratio보다 작으면 cutout_too_small, max_cutout_ratio보다 크면(배경까지 칠함)
    low_quality.
    """
    config = loadPipelineConfig()
    areaRatio = float(_drawnMask(drawing).mean())
    if areaRatio < config["min_cutout_ratio"]:
        raise StageError("cutout_too_small", f"그린 것이 너무 작음: 그림의 {areaRatio:.1%}")
    if areaRatio > config["max_cutout_ratio"]:
        raise StageError("low_quality", f"배경까지 칠함: 그림의 {areaRatio:.1%}")


def centerDrawing(drawing: Image.Image) -> Image.Image:
    """checkDrawing을 지난 그림을 cleanCutout 결과와 같은 모양(여백을 둔 정사각형 가운데)으로 맞춘다.

    주의: cleanCutout처럼 가장 큰 덩어리만 남기지 않는다. 그 규칙은 배경 제거가 남긴 잡티를 버리려는
    것인데, AI 그림은 도형 사이가 조금만 벌어져도 사람 머리나 자동차 지붕이 통째로 사라진다.
    """
    return _centerSubject(np.array(drawing.convert("RGBA")), _drawnMask(drawing))


def _drawnMask(drawing: Image.Image) -> np.ndarray:
    """그려진 곳은 1, 투명한 곳은 0."""
    alpha = np.asarray(drawing.convert("RGBA"))[..., 3]
    return (alpha >= loadPipelineConfig()["cutout_alpha_threshold"]).astype(np.uint8)


def _centerSubject(pixels: np.ndarray, mask: np.ndarray) -> Image.Image:
    """mask가 1인 대상만 불투명하게 남겨, 대상 크기로 잘라 여백을 둔 정사각형 가운데에 놓는다."""
    config = loadPipelineConfig()
    pixels[..., 3] = mask * 255
    left, top, width, height = cv2.boundingRect(mask)
    # 주의: 반올림하면 작은 대상에서 여백이 비율보다 모자라(긴 변 65px이면 프레임에서 약 1.4px)
    # config.maxBorderPx가 계산한 흰 테두리가 잘릴 수 있다. 올림해서 늘 비율 이상 둔다.
    marginPx = math.ceil(max(width, height) * config["cutout_margin_ratio"])
    sidePx = max(width, height) + 2 * marginPx
    canvas = Image.new("RGBA", (sidePx, sidePx), (0, 0, 0, 0))
    subject = Image.fromarray(pixels[top : top + height, left : left + width], "RGBA")
    canvas.paste(subject, ((sidePx - width) // 2, (sidePx - height) // 2))
    return canvas


def _fillSmallHoles(mask: np.ndarray, maxHoleRatio: float) -> np.ndarray:
    """대상 안쪽의 작은 구멍(바깥과 이어지지 않은 빈 곳)을 메운다.

    대상 넓이의 maxHoleRatio보다 큰 구멍은 진짜 빈 곳(고리 가운데, 막대 사이)일 수 있어서 둔다.
    """
    padded = np.pad(mask, 1)  # 테두리를 비워 바깥 배경이 한 덩어리로 이어지게 한다
    reached = padded.copy()
    floodMask = np.zeros((padded.shape[0] + 2, padded.shape[1] + 2), np.uint8)
    cv2.floodFill(reached, floodMask, (0, 0), 1)
    holes = (reached == 0).astype(np.uint8)
    _, labels, stats, _ = cv2.connectedComponentsWithStats(holes, connectivity=4)
    # 주의: 구멍마다 사진 전체를 훑으면 그물 같은 사진에서 수십 초가 걸린다. 크기 표로 한 번에 채운다.
    isSmallHole = stats[:, cv2.CC_STAT_AREA] <= mask.sum() * maxHoleRatio
    isSmallHole[0] = False  # 0번은 구멍이 아닌 곳
    padded[isSmallHole[labels]] = 1
    return padded[1:-1, 1:-1]


def _runRembg(photo: Image.Image, session) -> Image.Image:
    """rembg로 마스크를 만든다. 테스트에서 빠른 가짜로 바꿔 끼울 수 있게 따로 둔다."""
    from rembg import remove

    return remove(photo, session=session, only_mask=True)


def makeSilhouette(cleanImage: Image.Image) -> Image.Image:
    """인물(object_type=person)은 대상 안을 한 가지 색으로 채워 얼굴 세부를 지운다.

    pipeline.json의 person_silhouette가 켜져 있을 때만 generate()가 부른다(기본은 꺼서 인물도 선으로 그림).
    cleanCutout 결과(대상은 불투명, 나머지는 투명)를 받는다. 가장자리 잔털은 다듬는다.
    색은 style.json의 silhouette_color. 색 설정이 잘못되면 StageError(internal).
    결과의 투명한 곳은 cleanCutout처럼 (0, 0, 0, 0)이다.
    """
    colorText = loadStyle().get("silhouette_color", "")
    try:
        color = ImageColor.getrgb(colorText)[:3]
    except (ValueError, TypeError) as error:
        raise StageError("internal", f"실루엣 색 설정이 잘못됨: {colorText!r}") from error
    mask = (np.asarray(cleanImage.convert("RGBA").getchannel("A")) >= 128).astype(np.uint8)
    smoothPx = loadPipelineConfig()["silhouette_smooth_px"]
    if smoothPx > 0:
        # 설정값은 최종 프레임(256px) 기준이다. 그림 크기에 맞춰 바꿔야 작은 사진에서 팔이
        # 통째로 지워지거나, 큰 사진에서 다듬는 효과가 사라지지 않는다.
        radiusPx = max(1, round(smoothPx * max(cleanImage.size) / FRAME_SIZE_PX))
        mask = _smoothMask(mask, radiusPx)
    pixels = np.zeros((*mask.shape, 4), np.uint8)
    pixels[mask == 1] = (*color, 255)
    return Image.fromarray(pixels, "RGBA")


def _smoothMask(mask: np.ndarray, radiusPx: int) -> np.ndarray:
    """실루엣 가장자리를 다듬는다. 잔털과 떨어진 점은 지우고, 몸에 붙은 부위는 지킨다.

    1) 열기(깎았다 다시 불리기)로 다듬는 크기보다 가는 부분을 떼어 낸다.
    2) 남은 몸통은 살짝 흐렸다가 다시 잘라 윤곽을 매끈하게 한다.
    3) 떼어 낸 부분 중 몸통 두 곳을 잇는 것(가는 목·손목)과 길게 뻗은 것(가는 팔)은
       원래 모양 그대로 되돌린다. 짧은 돌기(잔털)와 떨어진 점만 버린다.
    다 끝나고도 넓이가 MAX_SMOOTH_AREA_LOSS보다 많이 줄면 원래 마스크를 쓴다.
    """
    kernelSize = 2 * radiusPx + 1
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (kernelSize, kernelSize))
    opened = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
    blurred = cv2.GaussianBlur(opened.astype(np.float32), (0, 0), sigmaX=radiusPx)
    smoothed = (blurred >= 0.5).astype(np.uint8)
    maxSpurArea = kernelSize * kernelSize * SPUR_MAX_AREA_IN_KERNELS
    smoothed |= _partsToKeep(mask, opened, maxSpurArea)
    if smoothed.sum() < mask.sum() * (1 - MAX_SMOOTH_AREA_LOSS):
        return mask
    return smoothed


def _partsToKeep(mask: np.ndarray, opened: np.ndarray, maxSpurArea: int) -> np.ndarray:
    """열기로 떼어 낸 부분 중 지킬 것만 돌려준다: 몸통 두 곳 이상에 닿거나, 잔털보다 큰 것.

    주의: 넓이만 보고 작은 조각을 버리면 가는 목이 끊겼을 때 작은 머리가 통째로 사라진다.
    그래서 떼어 낸 부분이 몸통의 어디에 붙어 있었는지를 본다.
    """
    removed = (mask & (1 - opened)).astype(np.uint8)
    _, pieceLabels = cv2.connectedComponents(opened, connectivity=8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(removed, connectivity=8)
    keep = np.zeros_like(mask)
    height, width = mask.shape
    for label in range(1, count):
        left, top, partWidth, partHeight, area = stats[label]
        # 주의: 조각마다 그림 전체를 훑으면 잔털이 많은 사진에서 느리다. 조각 둘레만 본다.
        x0, y0 = max(left - 1, 0), max(top - 1, 0)
        x1, y1 = min(left + partWidth + 1, width), min(top + partHeight + 1, height)
        part = (labels[y0:y1, x0:x1] == label).astype(np.uint8)
        around = cv2.dilate(part, np.ones((3, 3), np.uint8))
        touchedPieces = set(np.unique(pieceLabels[y0:y1, x0:x1][around == 1])) - {0}
        if len(touchedPieces) >= 2 or area > maxSpurArea:
            keep[y0:y1, x0:x1] |= part
    return keep
