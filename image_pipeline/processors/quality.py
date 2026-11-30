"""⑩ 품질 점수, 기준 미달이면 대체."""

from PIL import Image


def scoreFrames(frames: list[Image.Image]) -> float:
    """0~1 점수. pipeline.json의 min_quality 미만이면 low_quality로 대체."""
    raise NotImplementedError
