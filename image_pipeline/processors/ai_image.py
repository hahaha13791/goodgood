"""사진 실패 시 object_en으로 이미지 생성 AI 호출, 같은 사물은 재사용.

어떤 API를 쓸지는 아직 정하지 않았다. 정하기 전까지는 None을 돌려줘서
generator가 바로 카테고리 기본 그림으로 넘어가게 한다.
API 키는 .env에만 두고 os.getenv로 읽는다.
"""

import logging

from PIL import Image

logger = logging.getLogger(__name__)


def generateImage(objectName: str) -> Image.Image | None:
    """objectName(영어 소문자 명사)을 흰 배경 위 사물 하나로 그린 그림. 못 그리면 None."""
    logger.debug("이미지 생성 AI 미설정: %s", objectName)
    return None
