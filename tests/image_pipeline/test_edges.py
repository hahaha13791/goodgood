"""④⑤ 엣지·윤곽선(edges.py). 진짜 모델 테스트는 이 PC에 모델 파일이 있을 때만 돈다."""

import numpy as np
import pytest
from PIL import Image, ImageDraw

from image_pipeline import generate
from image_pipeline.processors import cutout, edges, fetch
from shared.schemas import PipelineInput

WORK_PX = edges.loadPipelineConfig()["line_work_px"]
SNOWMAN_INPUT = PipelineInput(
    id="06a87cd6e52b2d42", category="life", image_url="shared/mock/photos/snowman.jpg"
)
PERSON_INPUT = PipelineInput(
    id="26ceebc646eede96",
    category="politics",
    object_type="person",
    image_url="shared/mock/photos/person_speech.jpg",
)
SAMPLE_PHOTOS = ["snowman", "person_speech", "tower", "soccer_ball", "smartphone", "bar_chart"]


def makeClean(sizePx: int = 400, background=(0, 0, 0, 0)) -> Image.Image:
    """정리 단계 결과처럼: 투명한 바탕 가운데에 위아래 두 색으로 나뉜 정사각형 대상."""
    image = Image.new("RGBA", (sizePx, sizePx), background)
    draw = ImageDraw.Draw(image)
    unit = sizePx / 100
    draw.rectangle((20 * unit, 20 * unit, 80 * unit, 50 * unit), fill=(230, 200, 60, 255))
    draw.rectangle((20 * unit, 50 * unit, 80 * unit, 80 * unit), fill=(40, 70, 160, 255))
    return image


def edgesOf(cleanImage: Image.Image) -> tuple[Image.Image, np.ndarray]:
    workImage = edges.toWorkImage(cleanImage)
    return workImage, edges.detectEdges(workImage)


# ── 작업 크기 맞추기


@pytest.mark.parametrize("sizePx", [76, 400, 1228])
def test_work_image_has_fixed_size_and_hard_alpha(sizePx):
    workImage = edges.toWorkImage(makeClean(sizePx))

    assert workImage.size == (WORK_PX, WORK_PX)
    assert set(np.unique(np.asarray(workImage.getchannel("A")))) <= {0, 255}


# ── 바깥 윤곽선


def test_outline_of_square_subject():
    outline = edges.findOutline(edges.toWorkImage(makeClean()))

    assert len(outline) == 1


def test_outline_includes_hole_of_ring():
    ring = Image.new("RGBA", (400, 400), (0, 0, 0, 0))
    draw = ImageDraw.Draw(ring)
    draw.ellipse((50, 50, 350, 350), fill=(200, 60, 40, 255))
    draw.ellipse((150, 150, 250, 250), fill=(0, 0, 0, 0))

    outline = edges.findOutline(edges.toWorkImage(ring))

    assert len(outline) == 2  # 바깥 원과 안쪽 구멍


def test_outline_of_empty_image_is_empty():
    assert edges.findOutline(edges.toWorkImage(Image.new("RGBA", (300, 300)))) == []


# ── 안쪽 선


def test_finds_line_between_two_colors_inside_subject():
    _, edgeImage = edgesOf(makeClean())

    middleRow = WORK_PX // 2  # 두 색이 만나는 줄
    assert edgeImage[middleRow - 3 : middleRow + 3, WORK_PX // 2].any()


def test_no_lines_on_transparent_background_even_if_it_has_colors():
    # 정리 단계 결과는 투명한 곳에도 원래 사진 색이 남아 있을 수 있다
    noisy = Image.effect_noise((400, 400), 80).convert("RGB").convert("RGBA")
    noisy.putalpha(0)
    noisy.alpha_composite(makeClean())

    workImage, edgeImage = edgesOf(noisy)

    mask = edges.subjectMask(workImage)
    assert not edgeImage[mask == 0].any()


def test_no_double_line_right_inside_outline():
    workImage, edgeImage = edgesOf(makeClean())

    insetPx = edges.loadPipelineConfig()["edge_inset_px"]
    mask = edges.subjectMask(workImage)
    rows, cols = np.nonzero(mask)
    top, left = rows.min(), cols.min()
    assert not edgeImage[top : top + insetPx, :].any()  # 윗변 바로 안쪽
    assert not edgeImage[:, left : left + insetPx].any()  # 왼쪽 변 바로 안쪽


def test_single_color_silhouette_has_no_inner_lines():
    silhouette = cutout.makeSilhouette(makeClean())

    _, edgeImage = edgesOf(silhouette)

    assert not edgeImage.any()


def test_empty_subject_has_no_lines():
    _, edgeImage = edgesOf(Image.new("RGBA", (300, 300)))

    assert edgeImage.shape == (WORK_PX, WORK_PX)
    assert not edgeImage.any()


def test_dark_subject_does_not_turn_noise_into_lines():
    # 아주 어두운 대상: 밝기 가운데 값이 0 근처라도 아래 기준에 최소값이 있다
    dark = Image.effect_noise((400, 400), 4).convert("RGB")
    dark = Image.eval(dark, lambda value: value // 32).convert(
        "RGBA"
    )  # 0~8 정도의 아주 어두운 잡티
    alpha = Image.new("L", (400, 400), 0)
    ImageDraw.Draw(alpha).rectangle((80, 80, 320, 320), fill=255)
    dark.putalpha(alpha)

    _, edgeImage = edgesOf(dark)

    assert not edgeImage.any()


def cupWithStripedHole() -> Image.Image:
    """단색 컵(배경 제거 결과처럼): 손잡이 구멍은 투명하고 구멍 너머에는 줄무늬 배경이 보인다."""
    photo = Image.new("RGB", (400, 400), (230, 230, 230))
    draw = ImageDraw.Draw(photo)
    for x in range(0, 400, 8):
        draw.rectangle((x, 0, x + 3, 400), fill=(30, 30, 30))  # 줄무늬 배경
    alpha = Image.new("L", (400, 400), 0)
    alphaDraw = ImageDraw.Draw(alpha)
    alphaDraw.rectangle((100, 100, 260, 320), fill=255)  # 컵 몸통
    alphaDraw.rectangle((260, 150, 320, 270), fill=255)  # 손잡이
    alphaDraw.rectangle((275, 185, 295, 235), fill=0)  # 손잡이 구멍: 대상의 약 2.5%라 메워짐
    cup = photo.copy()
    ImageDraw.Draw(cup).rectangle((100, 100, 320, 320), fill=(200, 80, 60))
    cup.paste(photo.crop((275, 185, 295, 235)), (275, 185))  # 구멍 자리에는 배경이 보인다
    cup = cup.convert("RGBA")
    cup.putalpha(alpha)
    return cup


def test_filled_hole_background_does_not_become_lines():
    """정리 단계가 작은 구멍을 메울 때 구멍 너머 배경 무늬까지 대상으로 가져오지 않는다."""
    cleaned = cutout.cleanCutout(cupWithStripedHole())

    _, edgeImage = edgesOf(cleaned)

    assert not edgeImage.any()  # 단색 컵이라 안쪽 선이 없어야 함


# ── generate()에 연결


def test_generate_saves_edges_image(tmp_path):
    meta = generate(SNOWMAN_INPUT, framesDir=tmp_path / "frames", debugDir=tmp_path / "debug")

    edgeFiles = list((tmp_path / "debug" / meta.id).glob("*_edges.png"))
    assert len(edgeFiles) == 1
    with Image.open(edgeFiles[0]) as edgeImage:
        assert edgeImage.size == (WORK_PX, WORK_PX)


def test_generate_person_edges_come_after_silhouette(tmp_path):
    meta = generate(PERSON_INPUT, framesDir=tmp_path / "frames", debugDir=tmp_path / "debug")

    names = sorted(path.name for path in (tmp_path / "debug" / meta.id).glob("*.png"))
    assert names[-2:] == ["04_silhouette.png", "05_edges.png"]


# ── 진짜 모델


@pytest.mark.parametrize("photoName", SAMPLE_PHOTOS)
def test_real_sample_has_one_outline(photoName, realRembg):
    photo = fetch.preparePhoto(fetch.fetchPhoto(f"shared/mock/photos/{photoName}.jpg", 5))
    cleanImage = cutout.cleanCutout(cutout.removeBackground(photo))
    if photoName == "person_speech":
        cleanImage = cutout.makeSilhouette(cleanImage)

    workImage, edgeImage = edgesOf(cleanImage)

    assert len(edges.findOutline(workImage)) >= 1
    if photoName == "person_speech":
        assert not edgeImage.any()  # 실루엣은 바깥 윤곽선만


# ── 선 나누기와 잡티 지우기 (findLines)


def makeEdgeImage() -> np.ndarray:
    """긴 선 하나, 원 하나, 짧은 잡티 여러 개가 있는 안쪽 선 그림."""
    edgeImage = np.zeros((WORK_PX, WORK_PX), np.uint8)
    edgeImage[100, 50:250] = 255  # 200px 직선
    yy, xx = np.ogrid[:WORK_PX, :WORK_PX]
    ring = np.abs(np.hypot(yy - 350, xx - 350) - 40) < 0.5
    edgeImage[ring] = 255  # 둘레 약 250px 원
    for offset in range(0, 200, 40):
        edgeImage[300 + offset // 4, 60 + offset : 65 + offset] = 255  # 5px 잡티 5개
    return edgeImage


def test_find_lines_splits_and_drops_short_specks():
    lines = edges.findLines(makeEdgeImage())

    assert len(lines) == 2  # 직선과 원만 남음
    assert all(line.ndim == 3 and line.shape[1:] == (1, 2) for line in lines)


def test_find_lines_keeps_closed_curve_as_one_line():
    edgeImage = np.zeros((WORK_PX, WORK_PX), np.uint8)
    yy, xx = np.ogrid[:WORK_PX, :WORK_PX]
    edgeImage[np.abs(np.hypot(yy - 256, xx - 256) - 60) < 0.5] = 255

    assert len(edges.findLines(edgeImage)) == 1


def test_min_line_length_comes_from_settings(monkeypatch):
    config = {**edges.loadPipelineConfig(), "min_contour_length_px": 300}
    monkeypatch.setattr(edges, "loadPipelineConfig", lambda: config)

    assert edges.findLines(makeEdgeImage()) == []  # 200px 직선과 원도 짧다고 봄


def test_outline_is_not_filtered_by_line_length(monkeypatch):
    config = {**edges.loadPipelineConfig(), "min_contour_length_px": 100000}
    monkeypatch.setattr(edges, "loadPipelineConfig", lambda: config)
    workImage = edges.toWorkImage(makeClean())

    assert edges.findLines(edges.detectEdges(workImage)) == []
    assert len(edges.findOutline(workImage)) == 1  # 바깥 윤곽선은 그대로


def test_find_lines_on_empty_image():
    assert edges.findLines(np.zeros((WORK_PX, WORK_PX), np.uint8)) == []
