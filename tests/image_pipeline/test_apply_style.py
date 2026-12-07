"""⑦ SVG에 스타일 입히기(styles/apply_style.py). 입힌 SVG는 render.renderSvg로 실제로 그려 보고 확인한다."""

import json
import math
import xml.etree.ElementTree as ElementTree

import numpy as np
import pytest
from PIL import Image, ImageColor

from image_pipeline import config, generate
from image_pipeline.config import EDGE_BLEED_PX, MAX_STYLE_PX, loadPipelineConfig, loadStyle
from image_pipeline.processors import render, svg
from image_pipeline.styles import apply_style
from shared.schemas import CATEGORIES, FRAME_COUNT, FRAME_SIZE_PX, PipelineInput

WORK_PX = loadPipelineConfig()["line_work_px"]
# 작업 크기의 20%~80%를 차지하는 정사각형. 프레임에서는 왼쪽 변이 x = 프레임의 20% 자리에 있다
SQUARE_LOW_PX = FRAME_SIZE_PX * 0.2
SNOWMAN_INPUT = PipelineInput(
    id="06a87cd6e52b2d42", category="life", image_url="shared/mock/photos/snowman.jpg"
)


def squareSvg() -> str:
    """svg.contoursToSvg로 만든 정사각형 선 그림."""
    low, high = WORK_PX * 0.2, WORK_PX * 0.8
    outline = [np.array([[low, low], [high, low], [high, high], [low, high]], np.float32)]
    return svg.contoursToSvg(outline, [], WORK_PX)


def drawStyled(category: str) -> np.ndarray:
    return np.asarray(render.renderSvg(apply_style.applyStyle(squareSvg(), category)))


def rgba(colorHex: str) -> tuple[int, int, int, int]:
    return (*ImageColor.getrgb(colorHex), 255)


def test_each_category_fills_with_its_own_color():
    centerPx = FRAME_SIZE_PX // 2
    centerColors = {
        category: tuple(drawStyled(category)[centerPx, centerPx]) for category in CATEGORIES
    }

    for category, centerColor in centerColors.items():
        assert centerColor == rgba(loadStyle()["category_colors"][category]), category
    assert len(set(centerColors.values())) == len(CATEGORIES)  # 색으로 카테고리가 구분됨


def test_white_border_surrounds_outline():
    style = loadStyle()
    pixels = drawStyled("life")
    rowPx = FRAME_SIZE_PX // 2
    # 정사각형 왼쪽 변의 짙은 선 바깥 끝. 흰 테두리는 여기서 border_width_px만큼 바깥까지
    lineOuterPx = SQUARE_LOW_PX - style["line_width_px"] / 2
    borderOuterPx = lineOuterPx - style["border_width_px"]
    # 경계가 걸친 픽셀은 반투명이라, 경계 바로 안쪽·바깥쪽 픽셀을 본다
    borderInsidePx = math.floor(borderOuterPx) + 1
    borderOutsidePx = math.floor(borderOuterPx) - 1

    assert tuple(pixels[rowPx, borderInsidePx]) == rgba(style["border_color"])
    assert tuple(pixels[rowPx, math.floor(lineOuterPx) - 1]) == rgba(style["border_color"])
    assert pixels[rowPx, borderOutsidePx, 3] == 0  # 테두리 밖은 투명
    assert tuple(pixels[rowPx, round(SQUARE_LOW_PX)]) == rgba(style["line_color"])


def test_zero_border_width_draws_no_border(monkeypatch):
    noBorderStyle = {**loadStyle(), "border_width_px": 0}
    monkeypatch.setattr(apply_style, "loadStyle", lambda: noBorderStyle)
    lineOuterPx = SQUARE_LOW_PX - noBorderStyle["line_width_px"] / 2

    styledSvg = apply_style.applyStyle(squareSvg(), "life")

    assert 'class="border"' not in styledSvg
    pixels = np.asarray(render.renderSvg(styledSvg))
    assert pixels[FRAME_SIZE_PX // 2, round(lineOuterPx) - 2, 3] == 0


def test_styled_svg_keeps_only_allowed_tags():
    styledSvg = apply_style.applyStyle(squareSvg(), "life")

    # ElementTree가 붙이는 ns0: 같은 접두사가 없어야 그리기 단계가 거절하지 않는다
    assert set(render.OPEN_TAG_PATTERN.findall(styledSvg)) <= render.ALLOWED_TAGS
    root = ElementTree.fromstring(styledSvg)
    assert root.get("viewBox") == f"0 0 {WORK_PX} {WORK_PX}"  # 크기 정보는 그대로


def test_unknown_category_uses_etc_color():
    centerPx = FRAME_SIZE_PX // 2

    centerColor = tuple(drawStyled("없는 카테고리")[centerPx, centerPx])

    assert centerColor == rgba(loadStyle()["category_colors"]["etc"])


@pytest.mark.parametrize(
    "badSvg",
    [
        "<svg 깨진",
        '<svg xmlns="http://www.w3.org/2000/svg" width="256" viewBox="0 0 512 512"/>',
        squareSvg().replace('viewBox="0 0 512 512"', 'viewBox="0 0"'),
    ],
    ids=["broken", "no-outline", "bad-view-box"],
)
def test_not_line_drawing_svg_raises_value_error(badSvg):
    with pytest.raises(ValueError):
        apply_style.applyStyle(badSvg, "life")


@pytest.mark.parametrize("lineWidthPx", range(MAX_STYLE_PX + 1))
def test_max_border_is_widest_that_fits_in_cutout_margin(lineWidthPx):
    # cleanCutout은 대상의 긴 변 × cutout_margin_ratio만큼 사방에 여백을 둔다. 프레임에서는
    # 프레임 × 비율 ÷ (1 + 2 × 비율). 선 절반 + 흰 테두리가 이보다 넓으면 프레임 밖으로 잘린다.
    # 번지는 몫(EDGE_BLEED_PX)까지 더해야 한다. 흰 테두리 18px은 이 몫 없이는 들어가지만
    # 진짜 목업 사진에서 프레임 끝이 잘렸다. 살랑임(sway_px)만큼 선이 바깥으로 밀리는 것도 더한다.
    pipelineConfig = loadPipelineConfig()
    ratio = pipelineConfig["cutout_margin_ratio"]
    marginPx = FRAME_SIZE_PX * ratio / (1 + 2 * ratio)

    def fits(borderPx: int) -> bool:
        usedPx = lineWidthPx / 2 + borderPx + EDGE_BLEED_PX + pipelineConfig["sway_px"]
        return usedPx < marginPx

    limitPx = config.maxBorderPx(lineWidthPx)
    assert fits(limitPx) or limitPx == 0
    assert not fits(limitPx + 1)  # 들어가는 것 중 가장 굵은 값


def test_max_border_is_zero_without_margin(monkeypatch):
    noMarginConfig = {**loadPipelineConfig(), "cutout_margin_ratio": 0}
    monkeypatch.setattr(config, "loadPipelineConfig", lambda: noMarginConfig)

    assert config.maxBorderPx(loadStyle()["line_width_px"]) == 0


# ── generate()에 연결


def generateFrame(tmp_path, pipelineInput: PipelineInput) -> tuple[np.ndarray, list[str]]:
    """generate()를 돌리고 (첫 프레임 픽셀, 중간 결과 파일 이름 목록)을 돌려준다."""
    meta = generate(pipelineInput, framesDir=tmp_path / "frames", debugDir=tmp_path / "debug")
    folderName = meta.frame_dir.removeprefix("generated/frames/")
    debugDir = tmp_path / "debug" / folderName
    record = json.loads((debugDir / "result.json").read_text(encoding="utf-8"))
    assert record["source"] == "photo", record
    with Image.open(tmp_path / "frames" / folderName / "frame_00.png") as frame:
        pixels = np.asarray(frame.convert("RGBA"))
    return pixels, sorted(path.name for path in debugDir.iterdir())


def mostCommonOpaqueColor(pixels: np.ndarray) -> tuple[int, int, int, int]:
    opaque = pixels[pixels[..., 3] == 255]
    colors, counts = np.unique(opaque, axis=0, return_counts=True)
    return tuple(int(value) for value in colors[counts.argmax()])


@pytest.mark.parametrize("category", ["life", "tech"])
def test_generate_photo_frame_has_category_color_and_border(tmp_path, category):
    style = loadStyle()

    pixels, debugNames = generateFrame(
        tmp_path, SNOWMAN_INPUT.model_copy(update={"category": category})
    )

    # 대상 안은 대부분 카테고리 색 면
    assert mostCommonOpaqueColor(pixels) == rgba(style["category_colors"][category])
    assert (pixels == rgba(style["border_color"])).all(axis=-1).any()  # 흰 테두리가 있음
    assert any(name.endswith("_style.svg") for name in debugNames)  # 스타일 입힌 SVG도 남김


def test_style_failure_falls_back_to_default(tmp_path, monkeypatch):
    calls = []

    def failStyle(*args, **kwargs):
        calls.append(args)
        raise ValueError("스타일 실패")

    monkeypatch.setattr(apply_style, "applyStyle", failStyle)

    meta = generate(SNOWMAN_INPUT, framesDir=tmp_path / "frames", debugDir=tmp_path / "debug")

    folderName = meta.frame_dir.removeprefix("generated/frames/")
    record = json.loads(
        (tmp_path / "debug" / folderName / "result.json").read_text(encoding="utf-8")
    )
    assert calls  # 스타일 단계까지 와서 실패한 것
    assert record["source"] == "default"
    assert record["photo_error"] == "internal"
    assert len(list((tmp_path / "frames" / folderName).glob("frame_*.png"))) == FRAME_COUNT
