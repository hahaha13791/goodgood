"""② rembg 배경 제거·마스크 정리, ③ 인물 실루엣.

순서: removeBackground → (인물이면) makeSilhouette
"""

import logging
import threading

from PIL import Image

from image_pipeline.config import loadPipelineConfig
from image_pipeline.context import StageError

logger = logging.getLogger(__name__)

_sessionLock = threading.Lock()
_session = None
_hasLoggedMissingModel = False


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


def _runRembg(photo: Image.Image, session) -> Image.Image:
    """rembg로 마스크를 만든다. 테스트에서 빠른 가짜로 바꿔 끼울 수 있게 따로 둔다."""
    from rembg import remove

    return remove(photo, session=session, only_mask=True)


def makeSilhouette(cutImage: Image.Image) -> Image.Image:
    """인물(object_type=person)은 마스크 안을 단색으로 채워 얼굴 세부를 지운다."""
    raise NotImplementedError  # TODO(#39): 인물 실루엣
