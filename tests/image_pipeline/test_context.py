"""단계들이 같이 쓰는 StageContext의 중간 결과 저장(saveDebug, saveDebugText)을 확인한다."""

import json

from PIL import Image

from image_pipeline.context import Deadline, StageContext
from shared.mock import MOCK_DIR
from shared.schemas import PipelineInput

# 시간 초과가 끼어들지 않을 만큼 넉넉한 시간 예산(초)
ENOUGH_TIME_SEC = 60


def makeContext(debugDir) -> StageContext:
    rows = json.loads((MOCK_DIR / "pipeline_inputs.json").read_text(encoding="utf-8"))
    return StageContext(PipelineInput.model_validate(rows[0]), Deadline(ENOUGH_TIME_SEC), debugDir)


def test_debug_image_and_text_share_step_numbers(tmp_path):
    context = makeContext(tmp_path / "debug")

    firstImage = context.saveDebug("input", Image.new("RGB", (8, 8)))
    text = context.saveDebugText("line", "<svg/>", ".svg")
    secondImage = context.saveDebug("edges", Image.new("RGB", (8, 8)))

    names = (firstImage.name, text.name, secondImage.name)
    assert names == ("01_input.png", "02_line.svg", "03_edges.png")
    assert firstImage.is_file() and secondImage.is_file()
    assert text.read_text(encoding="utf-8") == "<svg/>"


def test_debug_write_failure_does_not_stop_stage(tmp_path):
    blocked = tmp_path / "debug"
    blocked.write_text("")  # 폴더 자리에 파일이 있어 폴더를 만들 수 없음
    context = makeContext(blocked)

    text = context.saveDebugText("line", "<svg/>", ".svg")  # 오류 없이 넘어감
    image = context.saveDebug("edges", Image.new("RGB", (8, 8)))

    assert (text.name, image.name) == ("01_line.svg", "02_edges.png")
    assert not text.exists() and not image.exists()
    assert blocked.is_file()
