"""판정 세트로 품질 검사를 확인하는 명령(check_quality) 시험. 사진은 목업, 배경 제거는 conftest의 가짜."""

import json

import pytest
from PIL import Image

from image_pipeline import check_quality
from image_pipeline.config import loadPipelineConfig
from image_pipeline.context import StageError
from image_pipeline.processors import cutout

SNOWMAN = "shared/mock/photos/snowman.jpg"


def writeSet(tmp_path, rows):
    setPath = tmp_path / "set.json"
    fullRows = [{"category": "life", "url": "", "note": "", **row} for row in rows]
    setPath.write_text(json.dumps(fullRows, ensure_ascii=False), encoding="utf-8")
    return setPath


def maskRembg(box):
    """box 자리만 대상으로 남기는 가짜 배경 제거. box는 사진 크기에 대한 비율(왼, 위, 오른, 아래)."""

    def fakeRembg(photo, session):
        mask = Image.new("L", photo.size, 0)
        width, height = photo.size
        left, top, right, bottom = box
        mask.paste(
            255, (int(width * left), int(height * top), int(width * right), int(height * bottom))
        )
        return mask

    return fakeRembg


def test_counts_good_pass_and_bad_fail_as_agreed(tmp_path, capsys):
    # 가짜 배경 제거는 가운데 타원이라 눈사람은 통과한다
    setPath = writeSet(
        tmp_path,
        [
            {"image_url": SNOWMAN, "label": "good"},
            {"image_url": SNOWMAN, "label": "bad"},
            {"image_url": SNOWMAN, "label": "meh"},
        ],
    )

    counted, agreed, unchecked = check_quality.checkSet(setPath)

    assert (counted, agreed, unchecked) == (3, 1, 0)  # 애매는 틀린 것으로 센다
    assert "3장 중 1장 일치" in capsys.readouterr().out


def test_bad_photo_below_min_quality_is_agreed(tmp_path, monkeypatch):
    monkeypatch.setattr(cutout, "_runRembg", maskRembg((0.05, 0.45, 0.95, 0.6)))  # 넓은 띠
    setPath = writeSet(tmp_path, [{"image_url": SNOWMAN, "label": "bad"}])

    assert check_quality.checkSet(setPath) == (1, 1, 0)


def test_background_not_removed_counts_as_below_min_quality(tmp_path, monkeypatch, capsys):
    # 정리 단계의 low_quality(배경을 거의 못 지움)는 generate()처럼 미달로 센다
    monkeypatch.setattr(cutout, "_runRembg", maskRembg((0, 0, 1, 1)))
    setPath = writeSet(tmp_path, [{"image_url": SNOWMAN, "label": "bad"}])

    assert check_quality.checkSet(setPath) == (1, 1, 0)
    assert "배경을 거의 못 지움" in capsys.readouterr().out


def test_background_not_removed_is_below_even_when_min_quality_is_zero(
    tmp_path, monkeypatch, capsys
):
    # PR 리뷰에서 재현: 점수를 매기기 전에 미달로 끝난 사진을 0점으로 바꿔 비교해서, 기준값이 0이면 통과로 셌다.
    # generate()는 기준값과 상관없이 low_quality로 넘긴다.
    monkeypatch.setattr(cutout, "_runRembg", maskRembg((0, 0, 1, 1)))
    zeroConfig = {**loadPipelineConfig(), "min_quality": 0}
    monkeypatch.setattr(check_quality, "loadPipelineConfig", lambda: zeroConfig)
    setPath = writeSet(
        tmp_path,
        [{"image_url": SNOWMAN, "label": "bad"}, {"image_url": SNOWMAN, "label": "good"}],
    )

    assert check_quality.checkSet(setPath) == (2, 1, 0)  # 나쁨만 맞고, 좋음은 통과로 세지 않는다
    output = capsys.readouterr().out
    assert output.count("미달") == 2
    assert "통과" not in output


def test_skips_photo_without_label_and_missing_photo(tmp_path, capsys):
    setPath = writeSet(
        tmp_path,
        [
            {"image_url": SNOWMAN, "label": None},  # 품질 검사 전에 기본 그림이 되는 사진
            {"image_url": "shared/mock/photos/없는사진.jpg", "label": "good"},
            {"image_url": SNOWMAN, "label": "good"},
        ],
    )

    assert check_quality.checkSet(setPath) == (1, 1, 1)
    output = capsys.readouterr().out
    assert "확인 못 함" in output
    assert "확인 못 한 사진 1장" in output


def test_problem_on_this_pc_stops_instead_of_skipping(tmp_path, monkeypatch):
    # 모델이 없거나 배경 제거가 고장 나면 모든 사진이 빠져 "0장 중 0장"이 되므로 바로 멈춘다
    def brokenRembg(photo, session):
        raise RuntimeError("모델 고장")

    monkeypatch.setattr(cutout, "_runRembg", brokenRembg)
    setPath = writeSet(tmp_path, [{"image_url": SNOWMAN, "label": "good"}])

    with pytest.raises(StageError) as errorInfo:
        check_quality.checkSet(setPath)

    assert errorInfo.value.reason == "internal"


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (
            [{"category": "life", "url": "", "note": "", "image_url": SNOWMAN, "label": "godo"}],
            "godo",
        ),
        ([{"category": "life", "url": "", "image_url": SNOWMAN, "label": "good"}], "note"),
        ({"image_url": SNOWMAN, "label": "good"}, "목록"),
    ],
)
def test_wrong_set_shape_stops_before_running(tmp_path, content, message):
    setPath = tmp_path / "set.json"
    setPath.write_text(json.dumps(content, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(ValueError, match=message):
        check_quality.checkSet(setPath)


def test_repo_sets_have_valid_rows():
    # 저장소의 판정 세트는 사진 주소와 판정이 다 있다(사진 자체는 넣지 않는다)
    setPaths = sorted(check_quality.SETS_DIR.glob("*.json"))
    assert setPaths
    for setPath in setPaths:
        rows = json.loads(setPath.read_text(encoding="utf-8"))
        check_quality._checkRows(setPath.name, rows)
        assert len([row for row in rows if row["label"] is not None]) >= 30
        assert all(row["image_url"].startswith("https://") for row in rows)
