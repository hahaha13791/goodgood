"""② rembg 배경 제거·마스크 정리, ③ 인물 실루엣."""

from PIL import Image


def removeBackground(image: Image.Image, session) -> Image.Image:
    """배경을 지운 투명 PNG. 대상이 너무 작으면 cutout_too_small."""
    raise NotImplementedError


def makeSilhouette(cutImage: Image.Image) -> Image.Image:
    """인물(object_type=person)은 마스크 안을 단색으로 채워 얼굴 세부를 지운다."""
    raise NotImplementedError
