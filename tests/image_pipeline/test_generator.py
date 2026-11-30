"""generate()가 FrameMeta 세 칸을 돌려주고 프레임 6장을 만드는지 확인한다."""

import json
import time

import pytest
from PIL import Image

from image_pipeline import generate, generator
from shared.mock import MOCK_DIR
from shared.schemas import FRAME_SIZE_PX, FrameMeta, PipelineInput


def loadPipelineInputs() -> list[PipelineInput]:
    rows = json.loads((MOCK_DIR / "pipeline_inputs.json").read_text(encoding="utf-8"))
    return [PipelineInput.model_validate(row) for row in rows]


@pytest.mark.parametrize("pipelineInput", loadPipelineInputs(), ids=lambda item: item.id)
def test_generate_returns_frame_meta(pipelineInput, tmp_path):
    meta = generate(pipelineInput, framesDir=tmp_path / "frames", debugDir=tmp_path / "debug")

    assert isinstance(meta, FrameMeta)
    assert set(meta.model_dump()) == {"id", "category", "frame_dir"}
    assert meta.id == pipelineInput.id
    assert meta.category == pipelineInput.category
    frameDir = tmp_path / "frames" / meta.frame_dir.removeprefix("generated/frames/")
    for fileName in meta.frameNames():
        with Image.open(frameDir / fileName) as image:
            assert image.size == (FRAME_SIZE_PX, FRAME_SIZE_PX)
            assert image.mode == "RGBA"


def test_missing_photo_is_recorded_inside_c(tmp_path):
    pipelineInput = PipelineInput(id="9ccf09229f5bec78", category="disaster", image_url=None)
    meta = generate(pipelineInput, framesDir=tmp_path / "frames", debugDir=tmp_path / "debug")

    record = json.loads((tmp_path / "debug" / meta.id / "result.json").read_text(encoding="utf-8"))
    assert record["source"] == "default"
    assert record["photo_error"] == "no_image"


def test_regenerate_makes_new_folder_and_keeps_old(tmp_path):
    pipelineInput = loadPipelineInputs()[0]
    framesDir = tmp_path / "frames"
    first = generate(pipelineInput, framesDir=framesDir, debugDir=tmp_path / "debug")
    firstFrame = framesDir / pipelineInput.id / "frame_00.png"
    before = (firstFrame.stat().st_mtime_ns, firstFrame.read_bytes())

    second = generate(pipelineInput, framesDir=framesDir, debugDir=tmp_path / "debug")

    assert first.frame_dir == f"generated/frames/{pipelineInput.id}"
    assert second.frame_dir == f"generated/frames/{pipelineInput.id}_2"
    assert (firstFrame.stat().st_mtime_ns, firstFrame.read_bytes()) == before


def test_slow_stage_falls_back_within_deadline(tmp_path, monkeypatch):
    def slowPhoto(context):
        time.sleep(3)
        raise generator.StageError("internal", "늦게 끝난 단계")

    monkeypatch.setattr(generator, "GENERATE_TIMEOUT_SEC", 1.5)
    monkeypatch.setattr(generator, "SAVE_RESERVE_SEC", 0.5)
    monkeypatch.setattr(generator, "_makeFromPhoto", slowPhoto)
    pipelineInput = loadPipelineInputs()[0]

    startTime = time.monotonic()
    meta = generate(pipelineInput, framesDir=tmp_path / "frames", debugDir=tmp_path / "debug")

    assert time.monotonic() - startTime < 1.5
    record = json.loads((tmp_path / "debug" / meta.id / "result.json").read_text(encoding="utf-8"))
    assert record["source"] == "default"
    assert record["photo_error"] == "timeout"


def test_stage_can_save_debug_images(tmp_path, monkeypatch):
    def photoWithDebug(context):
        context.saveDebug("input", Image.new("RGB", (8, 8)))
        raise generator.StageError("bad_image")

    monkeypatch.setattr(generator, "_makeFromPhoto", photoWithDebug)
    meta = generate(
        loadPipelineInputs()[0], framesDir=tmp_path / "frames", debugDir=tmp_path / "debug"
    )
    assert (tmp_path / "debug" / meta.id / "01_input.png").is_file()
