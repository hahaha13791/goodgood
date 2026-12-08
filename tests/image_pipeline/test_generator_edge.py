"""초기 목업 + 엣지 키트(shared/mock/edge/)로 generate()가 확정 규칙을 지키는지 확인한다.

엣지 키트의 C 쪽 integration 케이스:
- category_changed_by_c  → category는 받은 값 그대로
- id_changed_by_c        → id도 받은 값 그대로
- frames_missing_one     → frame_dir에 늘 6장
- regenerated_overwrites → 같은 id를 다시 만들어도 있던 폴더는 그대로. 사진 그림은 새 폴더
  (test_generator.py), 기본 그림과 AI 그림은 같은 공용 폴더 (test_reuse.py)
"""

import json

import pytest
from PIL import Image

from image_pipeline import generate
from shared.mock import MOCK_DIR
from shared.schemas import FRAME_COUNT, FRAME_SIZE_PX, FrameMeta, PipelineInput
from shared.schemas.frames import FRAMES_PREFIX

EDGE_DIR = MOCK_DIR / "edge"


def loadEdgeInputs() -> list[tuple[str, PipelineInput]]:
    """정상 경계값(valid_edge)과, 스키마는 통과하지만 C가 막아야 하는 값(schema_gap)."""
    cases = []
    for fileName in ("valid_edge_cases.json", "schema_gap_cases.json"):
        for row in json.loads((EDGE_DIR / fileName).read_text(encoding="utf-8")):
            if row["model"] == "PipelineInput":
                cases.append((row["case"], PipelineInput.model_validate(row["payload"])))
    return cases


def loadMockInputs() -> list[tuple[str, PipelineInput]]:
    rows = json.loads((MOCK_DIR / "pipeline_inputs.json").read_text(encoding="utf-8"))
    return [(row["id"], PipelineInput.model_validate(row)) for row in rows]


ALL_INPUTS = loadMockInputs() + loadEdgeInputs()


@pytest.mark.parametrize(("caseName", "pipelineInput"), ALL_INPUTS, ids=[c for c, _ in ALL_INPUTS])
def test_generate_keeps_contract(caseName, pipelineInput, tmp_path):
    framesDir = tmp_path / "frames"
    meta = generate(pipelineInput, framesDir=framesDir, debugDir=tmp_path / "debug")

    assert FrameMeta.model_validate(meta.model_dump()) == meta
    assert meta.id == pipelineInput.id
    assert meta.category == pipelineInput.category
    assert meta.frame_dir.startswith(FRAMES_PREFIX)

    frameDir = framesDir / meta.frame_dir.removeprefix(FRAMES_PREFIX)
    pngNames = sorted(path.name for path in frameDir.glob("*.png"))
    assert pngNames == meta.frameNames()
    assert len(pngNames) == FRAME_COUNT
    for fileName in pngNames:
        with Image.open(frameDir / fileName) as image:
            assert image.size == (FRAME_SIZE_PX, FRAME_SIZE_PX)
            assert image.mode == "RGBA"


def test_edge_kit_has_c_cases():
    """엣지 키트가 바뀌어 C 케이스가 빠지면 알 수 있게."""
    caseNames = {caseName for caseName, _ in loadEdgeInputs()}
    assert {"pipeline_minimal", "image_url_traversal", "image_url_empty"} <= caseNames
