"""여러 건 처리 명령(run_batch.py) 시험: 한 건의 오류가 나머지를 멈추지 않는지, 리포트 숫자가 맞는지."""

import json
import logging
import os
import sys

import pytest
from PIL import Image

from image_pipeline import generator, run_batch
from image_pipeline.context import StageError
from image_pipeline.processors import ai_image, cutout
from image_pipeline.record import Record
from image_pipeline.run_batch import BatchResult, makeReport, runBatch
from shared.config import ROOT
from shared.schemas import FrameMeta

MOCK_PATH = ROOT / "shared" / "mock" / "pipeline_inputs.json"
SNOWMAN = {
    "id": "06a87cd6e52b2d42",
    "category": "life",
    "object_en": "snowman",
    "image_url": "shared/mock/photos/snowman.jpg",
}
NO_PHOTO = {"id": "9ccf09229f5bec78", "category": "disaster", "object_en": "seismograph"}


@pytest.fixture(autouse=True)
def batchDir(monkeypatch, tmp_path):
    """결과를 저장소의 generated/가 아니라 임시 폴더에 쓰고, main()이 더한 로그 설정을 되돌린다."""
    monkeypatch.setattr(run_batch, "BATCH_DIR", tmp_path / "batch")
    rootLogger = logging.getLogger()
    handlers, level = rootLogger.handlers[:], rootLogger.level
    yield tmp_path / "batch"
    for handler in set(rootLogger.handlers) - set(handlers):
        handler.close()
    rootLogger.handlers, rootLogger.level = handlers, level


def runMain(monkeypatch, *args) -> int:
    """main()을 명령줄처럼 돌리고 종료 코드를 돌려준다."""
    monkeypatch.setattr(sys, "argv", ["run_batch", *map(str, args)])
    try:
        run_batch.main()
    except SystemExit as error:
        return error.code
    return 0


def writeRows(tmp_path, rows):
    path = tmp_path / "rows.json"
    path.write_text(json.dumps(rows), encoding="utf-8")
    return path


# ── 여러 건 돌리기 ──


def test_mock_articles_run_without_errors(tmp_path):
    rows = json.loads(MOCK_PATH.read_text(encoding="utf-8"))

    results = runBatch(rows, tmp_path)

    assert [result.error for result in results] == [None] * len(rows)
    assert [result.record.id for result in results] == [row["id"] for row in rows]
    # 깨진 사진, 너무 작은 사진, 없는 주소, 사진 없음
    assert [result.record.source for result in results].count("default") == 4
    assert all(result.hasFrames for result in results)


def test_wrong_row_does_not_stop_the_rest(tmp_path):
    rows = ["기사가 아님", {**SNOWMAN, "object_en": "Snow-Man"}, SNOWMAN]

    results = runBatch(rows, tmp_path)

    assert results[0].error.startswith("입력 오류")
    assert results[1].error == "입력 오류: object_en"
    assert results[2].error is None
    assert results[2].record.source == "photo"


def test_exception_does_not_stop_the_rest(monkeypatch, tmp_path):
    """generate()는 예외를 내지 않기로 했지만, 어긴 것도 오류로 세야 '오류 0건'을 믿을 수 있다."""
    realGenerate = run_batch.generate

    def failOnce(pipelineInput, **kwargs):
        if pipelineInput.id == NO_PHOTO["id"]:
            raise RuntimeError("boom")
        return realGenerate(pipelineInput, **kwargs)

    monkeypatch.setattr(run_batch, "generate", failOnce)

    results = runBatch([NO_PHOTO, SNOWMAN], tmp_path)

    assert results[0].error == "예외: RuntimeError"
    assert results[1].error is None


@pytest.mark.parametrize("damage", ["missing", "truncated", "wrong_size", "no_alpha"])
def test_unplayable_frames_are_an_error(monkeypatch, tmp_path, damage):
    realGenerate = run_batch.generate

    def generateThenDamage(pipelineInput, framesDir, debugDir):
        meta = realGenerate(pipelineInput, framesDir=framesDir, debugDir=debugDir)
        framePath = framesDir / SNOWMAN["id"] / "frame_03.png"
        if damage == "missing":
            framePath.unlink()
        elif damage == "truncated":
            framePath.write_bytes(framePath.read_bytes()[:-20])
        elif damage == "wrong_size":
            Image.new("RGBA", (128, 128)).save(framePath)
        else:
            Image.new("RGB", (256, 256)).save(framePath)
        return meta

    monkeypatch.setattr(run_batch, "generate", generateThenDamage)

    (result,) = runBatch([SNOWMAN], tmp_path)

    assert result.error == "프레임을 쓸 수 없음: frame_03.png"
    assert not result.hasFrames


@pytest.mark.parametrize(
    ("row", "module", "name"),
    [(SNOWMAN, cutout, "removeBackground"), (NO_PHOTO, ai_image, "drawObject")],
)
def test_internal_failure_is_an_error(monkeypatch, tmp_path, row, module, name):
    """그림은 기본 그림으로 나와도 internal은 코드나 이 PC의 문제라 오류로 센다."""

    def broken(*args):
        raise RuntimeError("boom")

    monkeypatch.setattr(module, name, broken)

    (result,) = runBatch([row], tmp_path)

    assert result.record.source == "default"
    assert result.error == "internal"


@pytest.mark.parametrize(
    ("key", "row", "error"),
    [
        ("test-key", NO_PHOTO, "Claude 그림을 못 받음"),
        (
            "test-key",
            {**NO_PHOTO, "object_en": "", "object_candidates": ["house"]},
            "Claude 그림을 못 받음",
        ),
        ("test-key", {**NO_PHOTO, "object_en": ""}, None),  # 그릴 사물이 없어 부르지 않은 것
        ("", NO_PHOTO, None),  # 새로 부르지 않기로 한 실행
    ],
)
def test_failed_claude_call_is_an_error(monkeypatch, tmp_path, key, row, error):
    """키가 틀렸거나 충전한 돈을 다 쓰면 모두 기본 그림이 된다. 그 숫자가 정상 결과처럼 남지 않게 한다."""

    def refuse(*args):
        raise StageError("no_image", "Claude 그림 HTTP 401")

    monkeypatch.setenv(ai_image.KEY_NAME, key)
    monkeypatch.setattr(ai_image, "drawObject", refuse)

    (result,) = runBatch([row], tmp_path)

    assert result.record.ai_error == "no_image"
    assert result.error == error


@pytest.mark.parametrize("text", [None, '{"id": "06a8'])
def test_missing_or_broken_record_is_an_error(monkeypatch, tmp_path, text):
    def writeBroken(record, folderName, debugDir):
        if text is None:
            raise OSError("disk full")
        (debugDir / folderName / "result.json").write_text(text, encoding="utf-8")

    monkeypatch.setattr(generator, "writeRecord", writeBroken)

    (result,) = runBatch([SNOWMAN], tmp_path)

    assert result.record is None
    assert result.error == "기록 없음"


def test_too_slow_article_is_an_error(monkeypatch, tmp_path):
    monkeypatch.setattr(run_batch, "GENERATE_TIMEOUT_SEC", 0)

    (result,) = runBatch([SNOWMAN], tmp_path)

    assert result.error == "0초를 넘김"


def test_same_article_twice_keeps_both_records(tmp_path):
    first, second = runBatch([SNOWMAN, {**SNOWMAN, "image_url": None}], tmp_path)

    assert first.record.source == "photo"
    assert second.record.source == "default"


# ── 리포트 ──


def makeResult(source, elapsedSec=1.0, **recordValues) -> BatchResult:
    record = Record(id="0" * 16, source=source, **recordValues)
    return BatchResult(
        record.id, "life", "cat", record=record, hasFrames=True, elapsedSec=elapsedSec
    )


def test_report_counts_ratio_time_and_reasons():
    results = [
        makeResult("photo", 1.0, quality=0.9),
        makeResult("photo", 2.0, quality=0.8),
        makeResult("ai", 6.0, photo_error="low_quality", quality=0.2),
        makeResult("default", 3.0, photo_error="no_image", ai_error="no_image"),
    ]

    report = makeReport(results)

    assert "기사 4건 중 4건에 그림이 나옴, 오류 0건" in report
    assert "| 기사 사진 | 2 | 50.0% | 60% 이상 |" in report
    assert "| Claude 그림 | 1 | 25.0% | |" in report
    assert "| 기본 그림 | 1 | 25.0% | 10% 이하 |" in report
    assert "한 건에 평균 3.0초, 가장 오래 걸린 기사는 6.0초" in report
    assert "| low_quality | 1 | 0 |" in report
    assert "| no_image | 1 | 1 |" in report
    assert "timeout" not in report
    assert f"| 3 | {'0' * 16} | life | cat | ai | low_quality |  | 0.2 | 6.0 |  |" in report


def test_report_ratio_leaves_out_rows_without_a_picture():
    noFrames = makeResult("photo", 5.0)
    noFrames.hasFrames, noFrames.error = False, "프레임을 쓸 수 없음: frame_03.png"
    results = [makeResult("photo", 1.0), noFrames, BatchResult(error="입력 오류: id")]

    report = makeReport(results)

    assert "기사 3건 중 1건에 그림이 나옴, 오류 2건" in report
    assert "| 기사 사진 | 1 | 100.0% | 60% 이상 |" in report
    assert "한 건에 평균 3.0초" in report  # 돌리지 못한 기사는 시간에서 뺀다
    assert "| 3 | - | - |  |  |  |  |  |  | 입력 오류: id |" in report


def test_report_works_when_nothing_was_drawn():
    report = makeReport([BatchResult(error="입력 오류: id")])

    assert "| 기사 사진 | 0 | - | 60% 이상 |" in report


# ── 명령줄 ──


def test_main_writes_report_and_log_in_new_folder(monkeypatch, tmp_path, batchDir, capsys):
    path = writeRows(tmp_path, [SNOWMAN, NO_PHOTO])

    assert runMain(monkeypatch, path) == 0

    (runDir,) = batchDir.iterdir()
    report = (runDir / "report.md").read_text(encoding="utf-8")
    assert "rows.json" in report
    assert "기사 2건 중 2건에 그림이 나옴, 오류 0건" in report
    log = (runDir / "run.log").read_text(encoding="utf-8")
    assert "[2/2]" in log
    assert "image_url 없음" in log  # 단계가 남긴 실패 이유까지 로그 파일에 있다
    assert (runDir / "frames" / SNOWMAN["id"] / "frame_05.png").is_file()
    assert str(runDir / "report.md") in capsys.readouterr().out


def test_main_joins_files_and_takes_single_article(monkeypatch, tmp_path, batchDir):
    path = writeRows(tmp_path, SNOWMAN)

    assert runMain(monkeypatch, path, path) == 0

    (runDir,) = batchDir.iterdir()
    assert "기사 2건 중 2건에 그림이 나옴, 오류 0건" in (runDir / "report.md").read_text(
        encoding="utf-8"
    )


def test_main_exits_1_when_any_article_fails(monkeypatch, tmp_path):
    path = writeRows(tmp_path, [SNOWMAN, {"id": "x"}])

    assert runMain(monkeypatch, path) == 1


@pytest.mark.parametrize("text", [None, "{", "[]"])
def test_main_stops_before_running_when_input_is_unusable(monkeypatch, tmp_path, batchDir, text):
    path = tmp_path / "rows.json"
    if text is not None:
        path.write_text(text, encoding="utf-8")

    assert runMain(monkeypatch, path) == 1

    assert not batchDir.exists()


@pytest.fixture
def seenKeys(monkeypatch):
    """기사를 돌릴 때 보인 Claude 키 목록. .env는 가짜로 바꿔 이 PC의 진짜 키를 읽지 않는다."""
    keys = []
    realGenerate = run_batch.generate

    def spy(pipelineInput, **kwargs) -> FrameMeta:
        keys.append(os.environ.pop(ai_image.KEY_NAME, None))  # 본 뒤 치워서 진짜로 부르지 않게
        return realGenerate(pipelineInput, **kwargs)

    monkeypatch.setattr(run_batch, "generate", spy)
    monkeypatch.setattr(
        run_batch, "load_dotenv", lambda: monkeypatch.setenv(ai_image.KEY_NAME, "from-env-file")
    )
    return keys


def test_claude_is_not_called_unless_asked(monkeypatch, tmp_path, seenKeys):
    """여러 건을 돌리면 요금이 쌓이므로, 환경 변수에 키가 있어도 --call-ai 없이는 쓰지 않는다."""
    monkeypatch.setenv(ai_image.KEY_NAME, "from-shell")

    runMain(monkeypatch, writeRows(tmp_path, [NO_PHOTO]))

    assert seenKeys == [None]


def test_call_ai_uses_key_and_counts_new_drawings(monkeypatch, tmp_path, batchDir, seenKeys):
    """저장해 둔 그림만 쓴 실행은 훨씬 빠르다. 평균 시간을 비교할 수 있게 새로 그린 수를 남긴다."""
    ai_image.SAVE_DIR.mkdir()
    (ai_image.SAVE_DIR / "old.svg").touch()

    def drawAndSave(objectName, timeoutSec):
        (ai_image.SAVE_DIR / f"{objectName}.svg").touch()
        return Image.new("RGBA", (64, 64), "black")

    monkeypatch.setattr(ai_image, "drawObject", drawAndSave)

    runMain(monkeypatch, writeRows(tmp_path, [NO_PHOTO, NO_PHOTO]), "--call-ai")

    assert seenKeys[0] == "from-env-file"
    (runDir,) = batchDir.iterdir()
    assert "Claude: 새로 그린 사물 1가지" in (runDir / "report.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("key", [None, "   ", "키를 여기에"])
def test_call_ai_without_usable_key_stops_before_running(
    monkeypatch, tmp_path, batchDir, capsys, key
):
    """키 없이 돌리면 Claude 그림이 모두 실패한 숫자가 리포트에 남는다."""
    if key is not None:
        monkeypatch.setenv(ai_image.KEY_NAME, key)
    monkeypatch.setattr(run_batch, "load_dotenv", lambda: None)

    assert runMain(monkeypatch, writeRows(tmp_path, [NO_PHOTO]), "--call-ai") == 1

    assert not batchDir.exists()
    assert "키를 여기에" not in capsys.readouterr().err


def test_main_stops_before_running_without_rembg_model(monkeypatch, tmp_path, batchDir, capsys):
    """모델이 없으면 사진이 모두 실패해 Claude로 넘어간다. 쓸모없는 실행에 요금을 쓰지 않게 한다."""

    def noModel():
        raise StageError("internal", "rembg 모델 파일 없음")

    monkeypatch.setattr(cutout, "getSession", noModel)

    assert runMain(monkeypatch, writeRows(tmp_path, [SNOWMAN])) == 1

    assert not batchDir.exists()
    assert "rembg 모델 파일 없음" in capsys.readouterr().err
