"""generate()가 FrameMeta 세 칸을 돌려주고 프레임 6장을 만드는지 확인한다."""

import json
import threading
import time
from pathlib import Path

import pytest
from PIL import Image

from image_pipeline import generate, generator
from shared.mock import MOCK_DIR
from shared.schemas import FRAME_SIZE_PX, FrameMeta, PipelineInput


@pytest.fixture(autouse=True)
def waitForWorker():
    """앞 테스트가 시간 초과로 남긴 작업이 끝난 뒤에 시작한다. 작업 스레드는 하나뿐이다."""
    generator._WORKER.submit(lambda: None).result(timeout=10)


def setShortDeadline(monkeypatch, seconds: float) -> None:
    """사진·AI 경로에 주는 시간을 seconds로 줄인다."""
    monkeypatch.setattr(generator, "GENERATE_TIMEOUT_SEC", seconds + 0.2)
    monkeypatch.setattr(generator, "SAVE_RESERVE_SEC", 0.2)


def readRecord(debugDir, meta) -> dict:
    folderName = meta.frame_dir.removeprefix("generated/frames/")
    return json.loads((debugDir / folderName / "result.json").read_text(encoding="utf-8"))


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


# ── 시간 초과 뒤에 남은 작업 ──


def test_timed_out_work_stops_at_next_checkpoint(tmp_path, monkeypatch):
    workEnded = threading.Event()
    reached = []

    def slowPhoto(context):
        try:
            time.sleep(0.8)  # 시간 예산(0.3초)을 넘긴다
            context.saveDebug("late", Image.new("RGB", (8, 8)))
            reached.append("next stage")
        finally:
            workEnded.set()

    setShortDeadline(monkeypatch, 0.3)
    monkeypatch.setattr(generator, "_makeFromPhoto", slowPhoto)

    meta = generate(
        loadPipelineInputs()[0], framesDir=tmp_path / "frames", debugDir=tmp_path / "debug"
    )

    assert workEnded.wait(timeout=5)
    assert reached == []  # 남은 작업은 다음 단계로 가지 않고 멈췄다
    assert not list((tmp_path / "debug" / meta.id).glob("*_late.png"))
    assert readRecord(tmp_path / "debug", meta)["photo_error"] == "timeout"


def test_next_article_does_not_overlap_leftover_work(tmp_path, monkeypatch):
    lock = threading.Lock()
    active = 0
    maxActive = 0
    sleepSecs = [0.8, 0.1]  # 첫 기사는 시간 초과, 둘째 기사는 바로 끝남

    def countingPhoto(context):
        nonlocal active, maxActive
        with lock:
            active += 1
            maxActive = max(maxActive, active)
            sleepSec = sleepSecs.pop(0)
        try:
            time.sleep(sleepSec)
            raise generator.StageError("bad_image", "테스트용 실패")
        finally:
            with lock:
                active -= 1

    monkeypatch.setattr(generator, "_makeFromPhoto", countingPhoto)
    first, second = loadPipelineInputs()[:2]

    setShortDeadline(monkeypatch, 0.3)
    firstMeta = generate(first, framesDir=tmp_path / "frames", debugDir=tmp_path / "debug")
    setShortDeadline(monkeypatch, 5)
    secondMeta = generate(second, framesDir=tmp_path / "frames", debugDir=tmp_path / "debug")

    assert maxActive == 1  # 첫 기사의 남은 작업과 둘째 기사가 동시에 돌지 않았다
    assert readRecord(tmp_path / "debug", firstMeta)["photo_error"] == "timeout"
    assert readRecord(tmp_path / "debug", secondMeta)["photo_error"] == "bad_image"


def test_work_that_never_started_is_cancelled(tmp_path, monkeypatch):
    started = []
    release = threading.Event()
    generator._WORKER.submit(release.wait, 5)  # 작업 스레드를 잠깐 붙잡아 둔다

    def photo(context):
        started.append(context.pipelineInput.id)
        raise generator.StageError("bad_image")

    setShortDeadline(monkeypatch, 0.2)
    monkeypatch.setattr(generator, "_makeFromPhoto", photo)
    meta = generate(
        loadPipelineInputs()[0], framesDir=tmp_path / "frames", debugDir=tmp_path / "debug"
    )
    release.set()
    generator._WORKER.submit(lambda: None).result(timeout=5)

    assert started == []  # 줄만 서다 시간이 넘은 작업은 나중에도 돌지 않는다
    assert readRecord(tmp_path / "debug", meta)["photo_error"] == "timeout"


# ── 저장 실패 ──


def countFrames(framesDir, meta) -> int:
    frameDir = framesDir / meta.frame_dir.removeprefix("generated/frames/")
    return len(list(frameDir.glob("frame_*.png")))


def test_record_write_failure_still_returns_frames(tmp_path, monkeypatch):
    def brokenWrite(record, folderName, debugDir):
        raise OSError("디스크에 쓸 수 없음")

    monkeypatch.setattr(generator, "writeRecord", brokenWrite)
    pipelineInput = loadPipelineInputs()[0]

    meta = generate(pipelineInput, framesDir=tmp_path / "frames", debugDir=tmp_path / "debug")

    assert meta.id == pipelineInput.id
    assert countFrames(tmp_path / "frames", meta) == 6


def test_unsavable_frames_fall_back_to_default(tmp_path, monkeypatch):
    def fiveFrames(context):
        return [Image.new("RGBA", (8, 8))] * 5  # 한 장 모자란 결과

    monkeypatch.setattr(generator, "_makeFromPhoto", fiveFrames)

    meta = generate(
        loadPipelineInputs()[0], framesDir=tmp_path / "frames", debugDir=tmp_path / "debug"
    )

    assert countFrames(tmp_path / "frames", meta) == 6
    record = readRecord(tmp_path / "debug", meta)
    assert record["source"] == "default"
    assert record["photo_error"] == "internal"


def failSaveInto(monkeypatch, shouldFail) -> None:
    """shouldFail(경로)가 참인 곳에 PNG를 쓰려 하면 OSError가 나게 한다 (디스크 쓰기 실패 흉내)."""
    realSave = Image.Image.save

    def save(self, target, *args, **kwargs):
        if shouldFail(Path(target)):
            raise OSError("디스크에 쓸 수 없음")
        return realSave(self, target, *args, **kwargs)

    monkeypatch.setattr(Image.Image, "save", save)


def test_folder_failure_returns_prepared_default_folder(tmp_path, monkeypatch):
    def brokenFolder(framesDir, articleId):
        raise OSError("폴더를 만들 수 없음")

    monkeypatch.setattr(generator, "_newFrameDir", brokenFolder)
    pipelineInput = loadPipelineInputs()[0]

    meta = generate(pipelineInput, framesDir=tmp_path / "frames", debugDir=tmp_path / "debug")

    assert isinstance(meta, FrameMeta)
    assert (meta.id, meta.category) == (pipelineInput.id, pipelineInput.category)
    assert meta.frame_dir == f"generated/frames/library/default_{pipelineInput.category}"
    assert countFrames(tmp_path / "frames", meta) == 6  # 돌려준 경로에 실제로 6장이 있다


def test_frame_write_failure_returns_prepared_default_folder(tmp_path, monkeypatch):
    pipelineInput = loadPipelineInputs()[0]
    # 기사 폴더에는 한 장도 쓸 수 없다 (공용 폴더는 쓸 수 있음)
    failSaveInto(monkeypatch, lambda target: target.parent.name.startswith(pipelineInput.id))

    meta = generate(pipelineInput, framesDir=tmp_path / "frames", debugDir=tmp_path / "debug")

    assert meta.frame_dir == f"generated/frames/library/default_{pipelineInput.category}"
    assert countFrames(tmp_path / "frames", meta) == 6


def test_default_folder_prepared_earlier_survives_full_write_failure(tmp_path, monkeypatch):
    first, second = [item for item in loadPipelineInputs() if item.category == "life"][:2]
    generate(first, framesDir=tmp_path / "frames", debugDir=tmp_path / "debug")
    libraryDir = tmp_path / "frames" / "library" / "default_life"
    before = sorted((path.name, path.read_bytes()) for path in libraryDir.iterdir())

    failSaveInto(monkeypatch, lambda target: True)  # 이제 어디에도 쓸 수 없다
    meta = generate(second, framesDir=tmp_path / "frames", debugDir=tmp_path / "debug")

    assert meta.frame_dir == "generated/frames/library/default_life"
    assert countFrames(tmp_path / "frames", meta) == 6
    assert sorted((path.name, path.read_bytes()) for path in libraryDir.iterdir()) == before


def test_generate_does_not_raise_when_nothing_can_be_written(tmp_path, monkeypatch):
    """공용 폴더도 준비된 적 없고 아무것도 쓸 수 없는 경우. 예외 없이 결과 모양만 돌려준다."""
    failSaveInto(monkeypatch, lambda target: True)
    pipelineInput = loadPipelineInputs()[0]

    meta = generate(pipelineInput, framesDir=tmp_path / "frames", debugDir=tmp_path / "debug")

    assert isinstance(meta, FrameMeta)
    assert (meta.id, meta.category) == (pipelineInput.id, pipelineInput.category)


def test_debug_image_write_failure_does_not_stop_photo_path(tmp_path, monkeypatch):
    def photoWithDebug(context):
        context.saveDebug("input", Image.new("RGB", (8, 8)))
        return [Image.new("RGBA", (8, 8))] * 6

    monkeypatch.setattr(generator, "_makeFromPhoto", photoWithDebug)
    failSaveInto(monkeypatch, lambda target: "debug" in target.parts)

    meta = generate(
        loadPipelineInputs()[0], framesDir=tmp_path / "frames", debugDir=tmp_path / "debug"
    )

    assert countFrames(tmp_path / "frames", meta) == 6
    assert readRecord(tmp_path / "debug", meta)["source"] == "photo"
