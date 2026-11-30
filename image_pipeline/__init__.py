"""C 이미지 자동화: 기사 사진 → 플립북 프레임.

image_pipeline 밖에서는 generate 하나만 씁니다.

    from image_pipeline import generate
"""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from shared.schemas import FrameMeta, PipelineInput

__all__ = ["generate"]


def generate(pipelineInput: "PipelineInput", **kwargs) -> "FrameMeta":
    """image_pipeline.generator.generate를 부른다.

    주의: 여기서 generator를 미리 import하면 `python -m image_pipeline.generator` 실행 때
    RuntimeWarning이 나서, 부를 때 import한다.
    """
    from image_pipeline import generator

    return generator.generate(pipelineInput, **kwargs)
