"""④⑤ 엣지·윤곽선(edges.py). 진짜 모델 테스트는 이 PC에 모델 파일이 있을 때만 돈다."""

import cv2
import numpy as np
import pytest
from PIL import Image, ImageDraw

from image_pipeline import generate, generator
from image_pipeline.config import loadStyle
from image_pipeline.processors import cutout, edges, fetch, svg
from shared.schemas import FRAME_SIZE_PX, PipelineInput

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

    mask = edges.makeSubjectMask(workImage)
    assert not edgeImage[mask == 0].any()


def test_no_double_line_right_inside_outline():
    workImage, edgeImage = edgesOf(makeClean())

    insetPx = edges.loadPipelineConfig()["edge_inset_px"]
    mask = edges.makeSubjectMask(workImage)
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


def test_generate_person_edges_come_after_silhouette(tmp_path, monkeypatch):
    turnedOn = {**generator.loadPipelineConfig(), "person_silhouette": True}
    monkeypatch.setattr(generator, "loadPipelineConfig", lambda: turnedOn)

    meta = generate(PERSON_INPUT, framesDir=tmp_path / "frames", debugDir=tmp_path / "debug")

    names = sorted(path.name for path in (tmp_path / "debug" / meta.id).glob("*.png"))
    edgeIndex = names.index("05_edges.png")
    assert names[edgeIndex - 1] == "04_silhouette.png"  # 실루엣 바로 다음에 엣지


# ── 진짜 모델


def test_real_sample_has_outline(samplePhotoName, realRembg):
    photo = fetch.preparePhoto(fetch.fetchPhoto(f"shared/mock/photos/{samplePhotoName}.jpg", 5))
    cleanImage = cutout.cleanCutout(cutout.removeBackground(photo))
    if samplePhotoName == "person_speech":
        cleanImage = cutout.makeSilhouette(cleanImage)

    workImage, edgeImage = edgesOf(cleanImage)

    assert len(edges.findOutline(workImage)) >= 1
    if samplePhotoName == "person_speech":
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


def drawnPixels(lines: list[np.ndarray], tolerancePx: int = 0) -> np.ndarray:
    """선(닫힌 윤곽선) 목록을 1px로 그린 그림. tolerancePx만큼 굵혀서 그 근처가 그려졌는지 본다."""
    canvas = np.zeros((WORK_PX, WORK_PX), np.uint8)
    for line in lines:
        points = np.round(np.asarray(line).reshape(-1, 1, 2)).astype(np.int32)
        cv2.polylines(canvas, [points], True, 255, 1)
    if tolerancePx:
        size = 2 * tolerancePx + 1
        canvas = cv2.dilate(canvas, np.ones((size, size), np.uint8))
    return canvas > 0


def innerLineHalfWidthPx() -> int:
    """SVG 안쪽 선 굵기의 절반(작업 크기 px). 이 거리 안이면 선이 그려진 것으로 본다."""
    outlineWidthPx = loadStyle()["line_width_px"] * WORK_PX / FRAME_SIZE_PX
    return round(outlineWidthPx * svg.INNER_LINE_WIDTH_RATIO / 2)


def test_find_lines_keeps_line_joined_inside_closed_curve():
    """닫힌 선 안쪽에 이어진 선(원 안의 지름)도 남긴다. 바깥 테두리만 보면 지름이 빠진다."""
    edgeImage = np.zeros((WORK_PX, WORK_PX), np.uint8)
    cv2.circle(edgeImage, (256, 256), 100, 255, 1)
    edgeImage[256, 156:357] = 255  # 원 양쪽 끝에 이어진 지름

    lines = edges.findLines(edgeImage)

    assert drawnPixels(lines)[256, 170:343].all()  # 지름이 그려짐
    assert len(lines) == 2  # 원, 그리고 지름을 더하는 안쪽 윤곽 하나 (반원 둘 중 하나만)


def subjectWithPattern(drawPattern) -> Image.Image:
    """정리 단계 결과처럼: 투명한 바탕 가운데 회색 정사각형 대상 안에 무늬를 그린다."""
    image = Image.new("RGBA", (400, 400), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rectangle((20, 20, 380, 380), fill=(200, 200, 200, 255))
    drawPattern(draw)
    return image


def drawHalfToneCircle(draw: ImageDraw.ImageDraw) -> None:
    """위아래 색이 다른 원: 원 테두리 선에 가로 지름 선이 이어진다."""
    draw.pieslice((100, 100, 300, 300), 180, 360, fill=(60, 60, 60, 255))
    draw.pieslice((100, 100, 300, 300), 0, 180, fill=(130, 130, 130, 255))


def drawThinGrid(draw: ImageDraw.ImageDraw) -> None:
    """칸막이 선이 서로 만나는 얇은 격자 (창문 같은 무늬)."""
    for step in range(80, 330, 50):
        draw.line((step, 80, step, 320), fill=(60, 60, 60, 255), width=1)
        draw.line((80, step, 320, step), fill=(60, 60, 60, 255), width=1)


def drawChecker(draw: ImageDraw.ImageDraw) -> None:
    """2×2 체크: 네모 테두리 선 안에 십자 선이 이어진다."""
    for left, top, gray in [(100, 100, 60), (200, 200, 60), (200, 100, 150), (100, 200, 150)]:
        draw.rectangle((left, top, left + 100, top + 100), fill=(gray, gray, gray, 255))


@pytest.mark.parametrize(
    "drawPattern",
    [drawHalfToneCircle, drawThinGrid, drawChecker],
    ids=["circle-with-diameter", "thin-grid", "checker"],
)
def test_joined_inner_lines_end_up_in_lines(drawPattern):
    """선끼리 이어진 무늬도 찾은 안쪽 선이 거의 다 SVG에 들어갈 선으로 남는다."""
    _, edgeImage = edgesOf(subjectWithPattern(drawPattern))
    maxLines = edges.loadPipelineConfig()["max_lines"]

    lines = edges.simplifyLines(edges.findLines(edgeImage, maxLines))

    found = edgeImage > 0
    assert drawnPixels(lines, innerLineHalfWidthPx())[found].mean() > 0.95


@pytest.mark.parametrize("widthPx", [1, 2, 3])
def test_thin_dark_ring_in_photo_stays_one_line(widthPx):
    """사진 속 가는 검은 원은 양쪽에 엣지가 두 줄 생겨 띠가 되지만, 선은 하나로 센다."""

    def drawRing(draw: ImageDraw.ImageDraw) -> None:
        draw.ellipse((100, 100, 300, 300), outline=(20, 20, 20, 255), width=widthPx)

    _, edgeImage = edgesOf(subjectWithPattern(drawRing))

    assert len(edges.findLines(edgeImage)) == 1


def test_line_limit_keeps_separate_lines_before_grid_cells():
    """칸이 많은 격자가 개수 제한을 다 채워도, 따로 떨어진 짧은 선은 남는다."""
    edgeImage = np.zeros((WORK_PX, WORK_PX), np.uint8)
    for step in range(20, 321, 30):  # 10×10칸 격자 (칸 윤곽이 길어 짧은 선보다 앞에 섬)
        edgeImage[20:321, step] = 255
        edgeImage[step, 20:321] = 255
    stickRows = range(380, 500, 20)
    for row in stickRows:
        edgeImage[row, 100:130] = 255  # 격자와 떨어진 30px 선 6개
    maxCount = 10

    lines = edges.findLines(edgeImage, maxCount)

    assert len(lines) == maxCount
    sticks = [line for line in lines if line[:, 0, 1].min() >= min(stickRows) - 1]
    assert len(sticks) == len(stickRows)


# ── 점 줄이기와 모서리 다듬기 (simplifyLines)


def circleContour(radiusPx: int = 150) -> np.ndarray:
    mask = np.zeros((WORK_PX, WORK_PX), np.uint8)
    cv2.circle(mask, (256, 256), radiusPx, 1, -1)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    return contours[0]


def filledArea(points: np.ndarray) -> np.ndarray:
    mask = np.zeros((WORK_PX, WORK_PX), np.uint8)
    cv2.fillPoly(mask, [np.round(points.reshape(-1, 2)).astype(np.int32)], 1)
    return mask.astype(bool)


def test_simplify_cuts_points_but_keeps_shape():
    contour = circleContour()

    [simplified] = edges.simplifyLines([contour])

    assert len(simplified) < len(contour) * 0.2  # 점이 80% 넘게 줄어듦
    before, after = filledArea(contour), filledArea(simplified)
    overlap = (before & after).sum() / (before | after).sum()
    assert overlap > 0.97  # 모양은 그대로


def test_simplify_keeps_longest_lines_up_to_limit():
    contours = [circleContour(radiusPx) for radiusPx in range(20, 220, 4)]  # 50개

    simplified = edges.simplifyLines(contours, maxCount=40)

    assert len(simplified) == 40
    radii = sorted(np.ptp(points[:, 0]) / 2 for points in simplified)
    assert radii[0] > 50  # 짧은(작은) 원부터 빠짐


@pytest.mark.parametrize("iterations", [0, 1, 2])
def test_corner_smoothing_comes_from_settings(iterations, monkeypatch):
    config = {**edges.loadPipelineConfig(), "line_smooth_iterations": iterations}
    monkeypatch.setattr(edges, "loadPipelineConfig", lambda: config)
    square = np.array([[[100, 100]], [[300, 100]], [[300, 300]], [[100, 300]]], np.int32)

    [simplified] = edges.simplifyLines([square])

    assert len(simplified) == 4 * 2**iterations  # 한 번 다듬을 때마다 점이 두 배


def test_simplify_drops_single_point():
    dot = np.array([[[100, 100]]], np.int32)

    assert edges.simplifyLines([dot]) == []


def test_simplify_keeps_straight_line():
    # 1px 곧은 선의 윤곽선은 점을 줄이면 양 끝점 2개만 남는다
    edgeImage = np.zeros((WORK_PX, WORK_PX), np.uint8)
    edgeImage[50:300, 200] = 255

    simplified = edges.simplifyLines(edges.findLines(edgeImage))

    assert len(simplified) == 1
    assert np.ptp(simplified[0][:, 1]) > 200  # 세로로 길게 남음


def test_real_samples_stay_light(realRembg):
    photo = fetch.preparePhoto(fetch.fetchPhoto("shared/mock/photos/bar_chart.jpg", 5))
    workImage = edges.toWorkImage(cutout.cleanCutout(cutout.removeBackground(photo)))
    maxLines = edges.loadPipelineConfig()["max_lines"]

    outline = edges.simplifyLines(edges.findOutline(workImage))
    lines = edges.simplifyLines(edges.findLines(edges.detectEdges(workImage), maxLines))

    assert len(lines) <= maxLines
    assert sum(len(points) for points in outline + lines) < 1000  # 줄이기 전에는 4천 개 넘음


def test_square_keeps_its_corners():
    """점을 줄인 뒤 모서리를 다듬어도 각진 대상이 팔각형이 되지 않는다."""
    mask = np.zeros((WORK_PX, WORK_PX), np.uint8)
    mask[100:400, 100:400] = 1
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)

    [simplified] = edges.simplifyLines(contours)

    after = filledArea(simplified)
    assert (mask.astype(bool) & after).sum() / (mask.astype(bool) | after).sum() > 0.97


def test_bent_line_keeps_its_length():
    edgeImage = np.zeros((WORK_PX, WORK_PX), np.uint8)
    edgeImage[100, 100:300] = 255  # 가로 200px
    edgeImage[100:300, 300] = 255  # 이어서 세로 200px (ㄱ자)

    [simplified] = edges.simplifyLines(edges.findLines(edgeImage))

    smoothPx = edges.loadPipelineConfig()["line_smooth_px"]
    assert simplified[:, 0].min() <= 100 + smoothPx  # 왼쪽 끝이 거의 그대로
    assert simplified[:, 1].max() >= 299 - smoothPx  # 아래쪽 끝도


def test_outline_pieces_are_limited():
    mask = np.zeros((WORK_PX, WORK_PX), np.uint8)
    mask[200:300, 200:300] = 1  # 몸통
    for index in range(60):  # 떨어진 잎 60개
        row, col = 20 + (index // 15) * 30, 20 + (index % 15) * 30
        mask[row : row + 12, col : col + 12] = 1
    contours, _ = cv2.findContours(mask, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_NONE)
    maxLines = edges.loadPipelineConfig()["max_lines"]

    simplified = edges.simplifyLines(contours, maxLines)

    assert len(simplified) == maxLines
    assert np.ptp(simplified[0][:, 0]) > 90  # 가장 긴 몸통 윤곽은 남음


def test_tiny_outline_pieces_are_dropped():
    tiny = np.array([[[100, 100]], [[103, 100]], [[103, 103]], [[100, 103]]], np.int32)  # 둘레 12px

    assert edges.simplifyLines([tiny]) == []


# ── 기준값 (목업으로 맞춘 것)


def test_white_subject_keeps_colored_detail():
    """흰 대상 안의 주황 무늬(눈사람 코)를 놓치지 않는다. 밝기 가운데 값 기준이면 놓쳤던 경우."""
    clean = Image.new("RGBA", (400, 400), (0, 0, 0, 0))
    draw = ImageDraw.Draw(clean)
    draw.ellipse((60, 60, 340, 340), fill=(250, 250, 250, 255))
    draw.polygon([(170, 190), (250, 200), (170, 210)], fill=(235, 130, 40, 255))

    _, edgeImage = edgesOf(clean)

    scale = WORK_PX / 400  # 400px 그림이 작업 크기로 커진 만큼 코 위치도 옮겨진다
    assert edgeImage[int(185 * scale) : int(215 * scale), int(165 * scale) : int(255 * scale)].any()


def gappedPentagon() -> Image.Image:
    """흰 대상 안에 모서리마다 2px씩 끊긴 검은 오각형 테두리."""
    clean = Image.new("RGBA", (400, 400), (0, 0, 0, 0))
    draw = ImageDraw.Draw(clean)
    draw.ellipse((40, 40, 360, 360), fill=(250, 250, 250, 255))
    corners = [(200, 110), (290, 175), (255, 280), (145, 280), (110, 175)]
    for start, end in zip(corners, corners[1:] + corners[:1], strict=True):
        dx, dy = end[0] - start[0], end[1] - start[1]
        length = (dx * dx + dy * dy) ** 0.5
        gap = 3 / length  # 양 끝을 조금씩 남겨 모서리에 틈을 만든다
        draw.line(
            (start[0] + dx * gap, start[1] + dy * gap, end[0] - dx * gap, end[1] - dy * gap),
            fill=(20, 20, 20, 255),
            width=3,
        )
    return clean


def test_gap_closing_joins_broken_corners(monkeypatch):
    lines = edges.findLines(edgesOf(gappedPentagon())[1])

    config = {**edges.loadPipelineConfig(), "edge_close_px": 0}
    monkeypatch.setattr(edges, "loadPipelineConfig", lambda: config)
    linesWithoutClosing = edges.findLines(edgesOf(gappedPentagon())[1])

    assert len(lines) < len(
        linesWithoutClosing
    )  # 설정값만 바꿔도 결과가 달라지고, 이으면 조각이 줄어듦


def stripedSubject(subjectGray: int, stripeGray: int) -> Image.Image:
    """원 모양 대상 안에 가로 띠 4줄."""
    image = Image.new("RGBA", (400, 400), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.ellipse((40, 40, 360, 360), fill=(subjectGray, subjectGray, subjectGray, 255))
    for top in range(120, 300, 45):
        draw.rectangle((80, top, 320, top + 20), fill=(stripeGray, stripeGray, stripeGray, 255))
    return image


@pytest.mark.parametrize("contrast", [30, 70])
def test_same_pattern_gives_same_lines_on_dark_and_bright_subject(contrast):
    """기준은 밝기 변화량으로 정해서, 대상이 밝든 어둡든 같은 무늬는 같은 선이 된다."""
    darkLines = edges.findLines(edgesOf(stripedSubject(40, 40 + contrast))[1])
    brightLines = edges.findLines(edgesOf(stripedSubject(240 - contrast, 240))[1])

    assert len(darkLines) > 0
    assert len(brightLines) == len(darkLines)


def test_blur_can_be_turned_off(monkeypatch):
    config = {**edges.loadPipelineConfig(), "edge_blur_px": 0}
    monkeypatch.setattr(edges, "loadPipelineConfig", lambda: config)

    _, edgeImage = edgesOf(makeClean())  # 오류 없이 선을 찾는다

    assert edgeImage.any()
