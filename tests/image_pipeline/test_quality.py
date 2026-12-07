"""배경 제거 결과 품질 점수(quality.measureCutout·scoreSignals·scoreCutout)와 generate()의 품질 검사 시험."""

import json
import threading
import time

import pytest
from PIL import Image, ImageDraw

from image_pipeline import generate, generator
from image_pipeline.config import loadPipelineConfig
from image_pipeline.context import StageError
from image_pipeline.processors import cutout, edges, fetch, quality
from image_pipeline.processors.quality import CutoutSignals
from shared.schemas import PipelineInput

CONFIG = loadPipelineConfig()
MIN_QUALITY = CONFIG["min_quality"]
SNOWMAN_INPUT = PipelineInput(
    id="06a87cd6e52b2d42", category="life", image_url="shared/mock/photos/snowman.jpg"
)


def makeCutout(shapes, size=(400, 300)) -> Image.Image:
    """투명한 바탕에 도형을 그린 가짜 배경 제거 결과. shapes: (모양, (왼, 위, 오른, 아래), 알파)."""
    alpha = Image.new("L", size, 0)
    draw = ImageDraw.Draw(alpha)
    for shape, box, value in shapes:
        if shape == "ellipse":
            draw.ellipse(box, fill=value)
        else:
            draw.rectangle(box, fill=value)
    image = Image.new("RGBA", size, (200, 60, 40, 0))
    image.putalpha(alpha)
    return image


# ── 알아보기 쉬운 대상은 통과


def test_single_object_in_middle_gets_full_score():
    score = quality.scoreCutout(makeCutout([("ellipse", (120, 70, 280, 230), 255)]))

    assert score == 1.0


def test_upper_body_cut_at_bottom_passes():
    # 상반신 사진: 머리는 위쪽 테두리에서 떨어져 있고 몸은 아래쪽에서 잘린다
    upperBody = makeCutout(
        [("ellipse", (160, 40, 240, 130), 255), ("rectangle", (110, 120, 290, 299), 255)]
    )

    signals = quality.measureCutout(upperBody)

    assert signals.topTouchRatio == 0
    assert quality.scoreSignals(signals) >= MIN_QUALITY


def test_tall_object_is_not_counted_as_wide():
    # 탑·서 있는 사람처럼 세로로 긴 대상은 괜찮다
    score = quality.scoreCutout(makeCutout([("rectangle", (180, 20, 240, 280), 255)]))

    assert score == 1.0


# ── 알아보기 어려운 대상은 미달


def test_wide_scene_is_below_min_quality():
    # 도시 전경·간판처럼 옆으로 넓은 대상
    signals = quality.measureCutout(makeCutout([("rectangle", (10, 120, 390, 180), 255)]))

    assert signals.wideRatio > CONFIG["quality_max_wide_ratio"]
    assert quality.scoreSignals(signals) < MIN_QUALITY


def test_crowd_in_many_pieces_is_below_min_quality():
    # 군중처럼 비슷한 크기의 조각 여러 개
    people = [("ellipse", (20 + 75 * i, 100, 80 + 75 * i, 220), 255) for i in range(5)]

    signals = quality.measureCutout(makeCutout(people))

    assert signals.mainPieceRatio < CONFIG["quality_min_main_piece_ratio"]
    assert quality.scoreSignals(signals) < MIN_QUALITY


def test_close_up_cut_at_top_is_below_min_quality():
    # 얼굴 클로즈업처럼 사진 위쪽 테두리에서 잘린 대상
    signals = quality.measureCutout(makeCutout([("ellipse", (100, -150, 300, 250), 255)]))

    assert signals.topTouchRatio > CONFIG["quality_max_top_touch_ratio"]
    assert quality.scoreSignals(signals) < MIN_QUALITY


def test_half_transparent_subject_is_below_min_quality():
    # 본회의장·전시장처럼 무엇이 대상인지 배경 제거가 확신하지 못하면 대상 대부분이 반투명하게 남는다
    unsure = makeCutout(
        [("ellipse", (120, 70, 280, 230), 255), ("ellipse", (130, 80, 270, 220), 120)]
    )

    signals = quality.measureCutout(unsure)

    assert signals.softRatio > CONFIG["quality_max_soft_ratio"]
    assert quality.scoreSignals(signals) < MIN_QUALITY


def test_soft_edge_of_clear_subject_passes():
    # 확신한 대상도 가장자리는 조금 반투명하다. 이 정도는 괜찮다
    clear = makeCutout(
        [("ellipse", (110, 60, 290, 240), 120), ("ellipse", (120, 70, 280, 230), 255)]
    )

    signals = quality.measureCutout(clear)

    assert 0 < signals.softRatio < CONFIG["quality_max_soft_ratio"]
    assert quality.scoreSignals(signals) >= MIN_QUALITY


def test_small_extra_piece_does_not_lower_score():
    # 배경 제거가 남긴 작은 티끌은 cleanCutout이 버리므로 점수도 거의 그대로다
    score = quality.scoreCutout(
        makeCutout([("ellipse", (120, 70, 280, 230), 255), ("rectangle", (10, 10, 14, 14), 255)])
    )

    assert score > 0.95


# ── 점수 바꾸는 법


def test_signal_at_limit_scores_half():
    atLimit = [
        CutoutSignals(CONFIG["quality_max_wide_ratio"], 1.0, 0.0, 0.0),
        CutoutSignals(1.0, CONFIG["quality_min_main_piece_ratio"], 0.0, 0.0),
        CutoutSignals(1.0, 1.0, CONFIG["quality_max_top_touch_ratio"], 0.0),
        CutoutSignals(1.0, 1.0, 0.0, CONFIG["quality_max_soft_ratio"]),
    ]

    assert [quality.scoreSignals(signals) for signals in atLimit] == pytest.approx([0.5] * 4)


def test_worst_signal_decides_score():
    good = CutoutSignals(wideRatio=1.0, mainPieceRatio=1.0, topTouchRatio=0.0, softRatio=0.0)
    oneBad = CutoutSignals(wideRatio=1.0, mainPieceRatio=0.3, topTouchRatio=0.0, softRatio=0.0)

    assert quality.scoreSignals(good) == 1.0
    assert quality.scoreSignals(oneBad) < MIN_QUALITY


def test_score_stays_between_zero_and_one():
    extreme = CutoutSignals(wideRatio=50.0, mainPieceRatio=0.0, topTouchRatio=1.0, softRatio=1.0)

    assert quality.scoreSignals(extreme) == 0.0


def test_limits_come_from_pipeline_json(monkeypatch):
    signals = CutoutSignals(wideRatio=2.0, mainPieceRatio=1.0, topTouchRatio=0.0, softRatio=0.0)
    assert quality.scoreSignals(signals) < MIN_QUALITY

    monkeypatch.setattr(
        quality, "loadPipelineConfig", lambda: {**CONFIG, "quality_max_wide_ratio": 2.5}
    )

    assert quality.scoreSignals(signals) >= MIN_QUALITY


def test_score_just_past_limit_rounds_to_half():
    # 가로 632 ÷ 세로 351 = 1.8006: 기준(1.8)을 아주 조금 넘어 0.49987이지만 셋째 자리까지 쓰면 0.5(통과)
    barely = makeCutout([("rectangle", (30, 20, 661, 370), 255)], size=(700, 400))

    assert quality.scoreCutout(barely) == MIN_QUALITY


@pytest.mark.parametrize(
    ("key", "value"), [("quality_max_wide_ratio", 5.0), ("quality_max_top_touch_ratio", 0.0)]
)
def test_limit_outside_best_and_worst_is_error(monkeypatch, key, value):
    # 기준값을 끝값 밖에 적으면 꺾은선이 뒤집혀 나쁠수록 점수가 오른다. 조용히 틀리지 않고 멈춘다
    monkeypatch.setattr(quality, "loadPipelineConfig", lambda: {**CONFIG, key: value})

    with pytest.raises(ValueError, match="기준값"):
        quality.scoreCutout(makeCutout([("ellipse", (120, 70, 280, 230), 255)]))


# ── cleanCutout과 같은 대상을 본다


def test_measures_same_piece_as_clean_cutout():
    # 넓게 퍼진 옅은 안개(넓이는 더 큼)보다 불투명한 대상을 남기는 cleanCutout과 같은 덩어리를 잰다
    haze = ("rectangle", (0, 250, 399, 299), 30)
    cutImage = makeCutout([haze, ("rectangle", (150, 60, 250, 160), 255)])
    left, top, right, bottom = cutout.cleanCutout(cutImage).getchannel("A").getbbox()

    signals = quality.measureCutout(cutImage)

    assert signals.wideRatio == pytest.approx((right - left) / (bottom - top))
    assert signals.wideRatio == pytest.approx(1.0)
    # 옅은 안개는 그리지 않으므로 여러 조각으로 치지 않는다
    assert quality.scoreSignals(signals) >= MIN_QUALITY


def test_empty_cutout_is_too_small():
    with pytest.raises(StageError) as errorInfo:
        quality.measureCutout(makeCutout([]))

    assert errorInfo.value.reason == "cutout_too_small"


# ── 진짜 모델


def test_real_cutout_of_every_sample_passes_quality(samplePhotoName, realRembg):
    photo = fetch.preparePhoto(fetch.fetchPhoto(f"shared/mock/photos/{samplePhotoName}.jpg", 5))

    score = quality.scoreCutout(cutout.removeBackground(photo))

    assert score >= MIN_QUALITY


# ── generate()에서 품질 미달은 다음 대체로


def runGenerate(tmp_path):
    """눈사람 목업으로 generate()를 돌려 내부 기록, 중간 결과 폴더, 프레임 폴더를 돌려준다."""
    meta = generate(SNOWMAN_INPUT, framesDir=tmp_path / "frames", debugDir=tmp_path / "debug")
    debugDir = tmp_path / "debug" / meta.id
    record = json.loads((debugDir / "result.json").read_text(encoding="utf-8"))
    frameDir = tmp_path / "frames" / meta.frame_dir.removeprefix("generated/frames/")
    return record, debugDir, frameDir


def wideRembg(photo, session):
    """도시 전경처럼 옆으로 넓은 띠만 남기는 가짜 배경 제거."""
    mask = Image.new("L", photo.size, 0)
    width, height = photo.size
    mask.paste(255, (int(width * 0.05), int(height * 0.45), int(width * 0.95), int(height * 0.6)))
    return mask


def test_generate_records_quality_of_passing_photo(tmp_path):
    record, _, _ = runGenerate(tmp_path)

    assert record["source"] == "photo"
    assert record["quality"] >= MIN_QUALITY


def test_generate_sends_low_quality_photo_to_next_fallback(tmp_path, monkeypatch):
    monkeypatch.setattr(cutout, "_runRembg", wideRembg)

    record, debugDir, frameDir = runGenerate(tmp_path)

    assert record["photo_error"] == "low_quality"
    # 테스트에는 Claude 키가 없어서(conftest) 기본 그림으로 끝난다
    assert record["source"] == "default"
    assert record["quality"] < MIN_QUALITY
    assert not list(debugDir.glob("*_line.svg"))  # 선 그림을 그리지 않았다
    assert len(list(frameDir.glob("frame_*.png"))) == 6


def test_generate_survives_quality_check_error(tmp_path, monkeypatch):
    def brokenScore(cutImage):
        raise RuntimeError("품질 검사 고장")

    monkeypatch.setattr(quality, "scoreCutout", brokenScore)

    record, _, frameDir = runGenerate(tmp_path)

    assert record["photo_error"] == "internal"
    assert record["source"] == "default"
    assert record["quality"] is None
    assert len(list(frameDir.glob("frame_*.png"))) == 6


def test_generate_follows_min_quality(tmp_path, monkeypatch):
    # 기준을 1보다 높이면 아무리 좋은 사진도 미달이다. 기준은 pipeline.json에서 읽는다.
    realConfig = loadPipelineConfig()
    monkeypatch.setattr(
        "image_pipeline.generator.loadPipelineConfig", lambda: {**realConfig, "min_quality": 1.1}
    )

    record, _, _ = runGenerate(tmp_path)

    assert record["photo_error"] == "low_quality"
    assert record["quality"] == 1.0


def test_generate_judges_by_recorded_score(tmp_path, monkeypatch):
    # 가로 632 ÷ 세로 351 = 1.8006 띠: 점수 0.49987을 셋째 자리까지 쓰면 0.5라 기록대로 통과한다
    def barelyWideRembg(photo, session):
        mask = Image.new("L", photo.size, 0)
        mask.paste(255, (4, 60, 636, 411))
        return mask

    monkeypatch.setattr(cutout, "_runRembg", barelyWideRembg)

    record, _, _ = runGenerate(tmp_path)

    assert record["quality"] == MIN_QUALITY
    assert record["source"] == "photo"


def test_generate_keeps_quality_when_later_stage_times_out(tmp_path, monkeypatch):
    workEnded = threading.Event()
    realToWorkImage = edges.toWorkImage

    def slowToWorkImage(cleanImage):
        try:
            time.sleep(2.0)  # 품질 검사를 마친 뒤 선 찾기 단계에서 시간 예산을 넘긴다
            return realToWorkImage(cleanImage)
        finally:
            workEnded.set()

    monkeypatch.setattr(generator, "GENERATE_TIMEOUT_SEC", 1.7)
    monkeypatch.setattr(generator, "SAVE_RESERVE_SEC", 0.2)
    monkeypatch.setattr(edges, "toWorkImage", slowToWorkImage)

    record, _, frameDir = runGenerate(tmp_path)

    assert record["photo_error"] == "timeout"
    assert record["quality"] == 1.0  # 시간이 넘기 전에 매긴 점수는 남는다
    assert len(list(frameDir.glob("frame_*.png"))) == 6
    assert workEnded.wait(timeout=5)
