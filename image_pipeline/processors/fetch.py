"""① 사진 받기(URL·로컬 경로), 크기 맞추기, 밝기 보정.

image_url이 http로 시작하지 않으면 저장소 루트 기준 파일 경로로 읽는다 (목업용).
"""

from PIL import Image


def fetchPhoto(imageUrl: str, timeoutSec: float) -> Image.Image:
    """사진을 받아 RGB 이미지로 돌려준다. 실패하면 no_image / bad_image."""
    raise NotImplementedError
