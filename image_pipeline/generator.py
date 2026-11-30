"""generate(입력) → FrameMeta. 파이프라인 단계를 차례로 실행한다.

대체 순서: 기사 사진 → (사진 실패 시) 이미지 생성 AI 사진 → 카테고리 기본 그림.
어떤 입력이 와도 예외를 밖으로 내지 않고, frame_dir에 frame_00.png~frame_05.png를 둔다.

실행: python -m image_pipeline.generator --input shared/mock/pipeline_inputs.json
"""

from shared.schemas import FrameMeta, PipelineInput


def generate(pipelineInput: PipelineInput) -> FrameMeta:
    """기사 한 건의 플립북 프레임을 만들고 결과를 돌려준다."""
    raise NotImplementedError  # TODO(#17): 대체 순서와 FrameMeta 반환
