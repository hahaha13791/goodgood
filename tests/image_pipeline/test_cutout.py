"""② 배경 제거(cutout.py). 진짜 모델 테스트는 이 PC에 모델 파일이 있을 때만 돈다."""

import json

import numpy as np
import pytest
import rembg
from PIL import Image

from image_pipeline import generate
from image_pipeline.context import StageError
from image_pipeline.processors import cutout
from shared.mock import MOCK_DIR
from shared.schemas import PipelineInput

PHOTOS_DIR = MOCK_DIR / "photos"
SNOWMAN_INPUT = PipelineInput(
    id="06a87cd6e52b2d42", category="life", image_url="shared/mock/photos/snowman.jpg"
)

# conftest가 가짜로 바꿔 끼우기 전의 진짜 세션 함수 (모델 파일 없음 시험용)
REAL_GET_SESSION = cutout.getSession


def loadPhoto(name: str) -> Image.Image:
    return Image.open(PHOTOS_DIR / f"{name}.jpg").convert("RGB")


def readRecord(debugDir, meta) -> dict:
    return json.loads((debugDir / meta.id / "result.json").read_text(encoding="utf-8"))


@pytest.fixture
def noModel(monkeypatch):
    """모델 파일이 없는 PC처럼 만든다. 내려받으려 하면 테스트를 실패시킨다."""
    monkeypatch.setattr(cutout, "getSession", REAL_GET_SESSION)
    monkeypatch.setattr(cutout, "_session", None)
    monkeypatch.setattr(cutout, "findModelFile", lambda: None)

    def noDownload(*args, **kwargs):
        pytest.fail("모델 파일이 없는데 rembg 세션을 만들려 함 (내려받기 시작)")

    monkeypatch.setattr(rembg, "new_session", noDownload)


# ── 진짜 모델


def test_real_rembg_removes_background(realRembg):
    cutImage = cutout.removeBackground(loadPhoto("snowman"))

    alpha = np.asarray(cutImage.getchannel("A"))
    assert cutImage.mode == "RGBA"
    assert cutImage.size == (640, 480)
    assert alpha[0, 0] < 10 and alpha[-1, -1] < 10  # 모서리 배경은 거의 투명 (1~2가 남기도 함)
    assert alpha[240, 300] > 128  # 눈사람 머리는 남음


def test_real_cutout_keeps_original_colors(realRembg):
    photo = loadPhoto("snowman")

    cutImage = cutout.removeBackground(photo)

    # 반투명으로 남는 눈사람 몸통도 원래 색(흰색) 그대로다
    assert cutImage.getpixel((320, 330))[:3] == photo.getpixel((320, 330))


def test_real_session_is_made_once(realRembg, monkeypatch):
    monkeypatch.setattr(cutout, "_session", None)
    madeFor = []
    realNewSession = rembg.new_session

    def countingNewSession(modelName, *args, **kwargs):
        madeFor.append(modelName)
        return realNewSession(modelName, *args, **kwargs)

    monkeypatch.setattr(rembg, "new_session", countingNewSession)

    cutout.removeBackground(loadPhoto("snowman"))
    cutout.removeBackground(loadPhoto("tower"))

    assert madeFor == [cutout.loadPipelineConfig()["rembg_model"]]  # 두 번째 사진은 다시 읽지 않음


def test_generate_saves_real_cutout(realRembg, tmp_path):
    meta = generate(SNOWMAN_INPUT, framesDir=tmp_path / "frames", debugDir=tmp_path / "debug")

    with Image.open(tmp_path / "debug" / meta.id / "02_cutout.png") as cutImage:
        assert cutImage.mode == "RGBA"
        assert cutImage.getchannel("A").getextrema()[0] == 0  # 투명한 배경이 있음
    assert readRecord(tmp_path / "debug", meta)["photo_error"] == "internal"  # 뒷단계가 아직 없음


# ── 모델 파일이 없거나 rembg가 실패할 때


def test_missing_model_is_internal_without_download(noModel):
    with pytest.raises(StageError) as errorInfo:
        cutout.removeBackground(loadPhoto("snowman"))

    assert errorInfo.value.reason == "internal"
    assert "download_models" in str(errorInfo.value)


def test_find_model_file_without_downloading(tmp_path, monkeypatch):
    """진짜 findModelFile: 모델 폴더가 비어 있으면 None, 파일을 두면 그 경로. 내려받지 않는다."""
    monkeypatch.setenv("U2NET_HOME", str(tmp_path))  # rembg 모델 폴더를 빈 임시 폴더로
    modelName = cutout.loadPipelineConfig()["rembg_model"]

    assert cutout.findModelFile() is None

    modelDir = tmp_path / "models" / modelName
    modelDir.mkdir(parents=True)
    (modelDir / f"{modelName}.onnx").write_bytes(b"fake")
    assert cutout.findModelFile() is not None


def test_session_is_made_once(monkeypatch):
    """모델 없이도 돈다: 가짜 세션으로 rembg 세션을 몇 번 만드는지 센다."""
    monkeypatch.setattr(cutout, "getSession", REAL_GET_SESSION)
    monkeypatch.setattr(cutout, "_session", None)
    monkeypatch.setattr(cutout, "findModelFile", lambda: "fake.onnx")
    madeFor = []
    monkeypatch.setattr(
        rembg, "new_session", lambda name, *a, **k: madeFor.append(name) or object()
    )

    cutout.removeBackground(loadPhoto("snowman"))
    cutout.removeBackground(loadPhoto("tower"))

    assert len(madeFor) == 1


def test_broken_model_file_is_internal(monkeypatch):
    monkeypatch.setattr(cutout, "getSession", REAL_GET_SESSION)
    monkeypatch.setattr(cutout, "_session", None)
    monkeypatch.setattr(cutout, "findModelFile", lambda: "broken.onnx")

    def brokenModel(*args, **kwargs):
        raise RuntimeError("InvalidProtobuf: 받다 만 파일")

    monkeypatch.setattr(rembg, "new_session", brokenModel)

    with pytest.raises(StageError) as errorInfo:
        cutout.removeBackground(loadPhoto("snowman"))

    assert errorInfo.value.reason == "internal"


def test_missing_model_is_logged_loudly_once(noModel, monkeypatch, caplog):
    monkeypatch.setattr(cutout, "_hasLoggedMissingModel", False)

    with caplog.at_level("ERROR", logger=cutout.logger.name):
        for _ in range(3):
            with pytest.raises(StageError):
                cutout.removeBackground(loadPhoto("snowman"))

    errors = [record for record in caplog.records if record.levelname == "ERROR"]
    assert len(errors) == 1
    assert "download_models" in errors[0].getMessage()


def test_unknown_model_name_is_internal(monkeypatch):
    config = {**cutout.loadPipelineConfig(), "rembg_model": "no-such-model"}
    monkeypatch.setattr(cutout, "loadPipelineConfig", lambda: config)

    with pytest.raises(StageError) as errorInfo:
        cutout.findModelFile()

    assert errorInfo.value.reason == "internal"


def test_rembg_error_is_internal(monkeypatch):
    def brokenRembg(photo, session):
        raise RuntimeError("onnxruntime 오류")

    monkeypatch.setattr(cutout, "_runRembg", brokenRembg)

    with pytest.raises(StageError) as errorInfo:
        cutout.removeBackground(loadPhoto("snowman"))

    assert errorInfo.value.reason == "internal"


def test_mask_is_put_on_original_photo(monkeypatch):
    monkeypatch.setattr(cutout, "_runRembg", lambda photo, session: Image.new("L", photo.size, 100))
    photo = loadPhoto("snowman")

    cutImage = cutout.removeBackground(photo)

    assert cutImage.getpixel((320, 330)) == (*photo.getpixel((320, 330)), 100)


def test_size_mismatch_is_internal(monkeypatch):
    monkeypatch.setattr(cutout, "_runRembg", lambda photo, session: Image.new("L", (10, 10)))

    with pytest.raises(StageError) as errorInfo:
        cutout.removeBackground(loadPhoto("snowman"))

    assert errorInfo.value.reason == "internal"


def test_non_image_result_is_internal(monkeypatch):
    monkeypatch.setattr(cutout, "_runRembg", lambda photo, session: b"not an image")

    with pytest.raises(StageError) as errorInfo:
        cutout.removeBackground(loadPhoto("snowman"))

    assert errorInfo.value.reason == "internal"


@pytest.mark.parametrize("mode", ["L", "RGBA", "P", "CMYK"])
def test_any_mode_gives_rgba(mode):
    cutImage = cutout.removeBackground(loadPhoto("snowman").convert(mode))

    assert cutImage.mode == "RGBA"


# ── generate()에 연결


def test_generate_saves_cutout_image(tmp_path):
    meta = generate(SNOWMAN_INPUT, framesDir=tmp_path / "frames", debugDir=tmp_path / "debug")

    debugDir = tmp_path / "debug" / meta.id
    assert (debugDir / "01_input.png").is_file()
    with Image.open(debugDir / "02_cutout.png") as cutImage:
        assert cutImage.mode == "RGBA"


def test_generate_without_model_falls_back_to_default(noModel, tmp_path):
    meta = generate(SNOWMAN_INPUT, framesDir=tmp_path / "frames", debugDir=tmp_path / "debug")

    debugDir = tmp_path / "debug" / meta.id
    assert (debugDir / "01_input.png").is_file()
    assert not (debugDir / "02_cutout.png").exists()
    assert readRecord(tmp_path / "debug", meta)["source"] == "default"
    frameDir = tmp_path / "frames" / meta.frame_dir.removeprefix("generated/frames/")
    assert len(list(frameDir.glob("frame_*.png"))) == 6
