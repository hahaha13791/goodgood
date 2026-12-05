"""② 배경 제거(cutout.py). 진짜 모델 테스트는 이 PC에 모델 파일이 있을 때만 돈다."""

import json
import time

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
    assert readRecord(tmp_path / "debug", meta)["source"] == "photo"  # 프레임까지 사진으로 만듦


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


# ── 마스크 정리와 크롭 (cleanCutout)


def makeCutout(rects, size=(400, 300)) -> Image.Image:
    """투명한 바탕에 사각형을 그린 가짜 배경 제거 결과. rects: (왼, 위, 오른, 아래, 알파)."""
    pixels = np.zeros((size[1], size[0], 4), np.uint8)
    pixels[..., :3] = (200, 60, 40)
    for left, top, right, bottom, alpha in rects:
        pixels[top:bottom, left:right, 3] = alpha
    return Image.fromarray(pixels, "RGBA")


def opaqueMask(image: Image.Image) -> np.ndarray:
    return np.asarray(image.getchannel("A")) == 255


def test_clean_keeps_only_largest_blob():
    cleaned = cutout.cleanCutout(makeCutout([(50, 50, 250, 250, 255), (300, 20, 320, 40, 255)]))

    assert opaqueMask(cleaned).sum() == 200 * 200  # 작은 덩어리(20x20)는 사라짐


def test_clean_fills_small_hole_but_keeps_big_one():
    pixels = np.asarray(makeCutout([(50, 50, 250, 250, 255)])).copy()
    pixels[60:70, 60:70, 3] = 0  # 작은 구멍: 대상 넓이의 0.25%
    pixels[120:220, 120:220, 3] = 0  # 큰 구멍: 25%

    cleaned = opaqueMask(cutout.cleanCutout(Image.fromarray(pixels, "RGBA")))

    assert cleaned.sum() == 200 * 200 - 100 * 100  # 작은 구멍만 메워짐


def test_clean_centers_subject_in_square_with_margin():
    cleaned = cutout.cleanCutout(makeCutout([(100, 100, 200, 150, 255)]))  # 100x50

    assert cleaned.size == (120, 120)  # 긴 변 100 + 여백 10%씩
    assert cleaned.getchannel("A").getbbox() == (10, 35, 110, 85)  # 가운데


def test_clean_margin_is_rounded_up():
    # 긴 변 65px의 10%는 6.5px. 반올림하면 6px이 되어 프레임에서 여백이 약 1.4px 모자라고,
    # config.maxBorderPx만큼 굵은 흰 테두리가 프레임 밖으로 잘릴 수 있다
    cleaned = cutout.cleanCutout(makeCutout([(100, 100, 165, 150, 255)]))  # 65x50

    assert cleaned.size == (79, 79)  # 긴 변 65 + 여백 7씩


def test_clean_counts_semi_transparent_part_as_subject():
    # 흰 눈사람 몸통처럼 반투명(알파 40)으로 남은 부분도 대상이고, 불투명으로 바뀐다
    cleaned = cutout.cleanCutout(makeCutout([(50, 50, 150, 150, 255), (50, 150, 150, 250, 40)]))

    assert opaqueMask(cleaned).sum() == 100 * 200


def test_clean_drops_faint_haze():
    # 배경에 남은 아주 옅은 안개(알파 10)는 대상이 아니다
    cleaned = cutout.cleanCutout(makeCutout([(0, 0, 400, 300, 10), (50, 50, 150, 150, 255)]))

    assert opaqueMask(cleaned).sum() == 100 * 100


@pytest.mark.parametrize(
    "rects", [[], [(0, 0, 400, 300, 5)], [(10, 10, 30, 30, 255)]], ids=["empty", "haze", "tiny"]
)
def test_clean_rejects_missing_or_tiny_subject(rects):
    with pytest.raises(StageError) as errorInfo:
        cutout.cleanCutout(makeCutout(rects))

    assert errorInfo.value.reason == "cutout_too_small"


def test_clean_picks_opaque_subject_over_wide_faint_haze():
    # 알파 30(기준 20 이상)인 옅은 안개가 대상보다 넓어도, 불투명한 대상이 남는다
    cleaned = cutout.cleanCutout(makeCutout([(220, 50, 370, 200, 30), (50, 100, 130, 180, 255)]))

    assert cleaned.size == (96, 96)  # 대상 80x80 + 여백 8px씩


def test_clean_rejects_small_subject_in_small_photo():
    # 200x200 사진의 30x30 대상: 넓이로는 2%를 넘지만 프레임으로 키우면 뭉개진다
    with pytest.raises(StageError) as errorInfo:
        cutout.cleanCutout(makeCutout([(85, 85, 115, 115, 255)], size=(200, 200)))

    assert errorInfo.value.reason == "cutout_too_small"


def test_clean_is_fast_with_many_holes():
    # 그물처럼 작은 구멍이 많은 대상 (구멍 약 1만 개)
    pixels = np.asarray(makeCutout([(50, 50, 950, 950, 255)], size=(1000, 1000))).copy()
    pixels[52:948:9, 52:948:9, 3] = 0
    startTime = time.monotonic()

    cleaned = cutout.cleanCutout(Image.fromarray(pixels, "RGBA"))

    assert time.monotonic() - startTime < 3
    assert opaqueMask(cleaned).sum() == 900 * 900  # 작은 구멍은 모두 메워짐


def test_clean_rejects_when_background_was_not_removed():
    with pytest.raises(StageError) as errorInfo:
        cutout.cleanCutout(makeCutout([(0, 0, 400, 300, 255)]))

    assert errorInfo.value.reason == "low_quality"


def test_real_cutout_of_every_sample_passes(samplePhotoName, realRembg):
    cleaned = cutout.cleanCutout(cutout.removeBackground(loadPhoto(samplePhotoName)))

    alpha = np.asarray(cleaned.getchannel("A"))
    assert cleaned.width == cleaned.height
    assert set(np.unique(alpha)) <= {0, 255}  # 대상은 불투명, 나머지는 완전 투명
    assert alpha[0, 0] == 0 and alpha[-1, -1] == 0  # 여백이 있음


def test_generate_saves_raw_and_cleaned_cutout(tmp_path):
    meta = generate(SNOWMAN_INPUT, framesDir=tmp_path / "frames", debugDir=tmp_path / "debug")

    debugDir = tmp_path / "debug" / meta.id
    with Image.open(debugDir / "02_cutout.png") as cutImage:
        assert cutImage.size == (640, 480)  # rembg가 남긴 그대로
    with Image.open(debugDir / "03_clean.png") as cleanImage:
        assert cleanImage.width == cleanImage.height  # 정리한 정사각형
        assert cleanImage.getchannel("A").getpixel((0, 0)) == 0


def test_generate_records_cutout_too_small(tmp_path, monkeypatch):
    def tinyRembg(photo, session):
        mask = Image.new("L", photo.size, 0)
        mask.paste(255, (300, 220, 310, 230))  # 10x10, 사진의 0.03%
        return mask

    monkeypatch.setattr(cutout, "_runRembg", tinyRembg)

    meta = generate(SNOWMAN_INPUT, framesDir=tmp_path / "frames", debugDir=tmp_path / "debug")

    record = readRecord(tmp_path / "debug", meta)
    assert record["photo_error"] == "cutout_too_small"
    debugDir = tmp_path / "debug" / meta.id
    assert (debugDir / "02_cutout.png").is_file()  # 걸려도 rembg 결과는 남아서 원인을 볼 수 있다
    assert not (debugDir / "03_clean.png").exists()
    frameDir = tmp_path / "frames" / meta.frame_dir.removeprefix("generated/frames/")
    assert len(list(frameDir.glob("frame_*.png"))) == 6
