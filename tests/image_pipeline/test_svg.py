"""⑥ 윤곽선 → SVG(svg.py). 만든 SVG는 Qt로 실제로 그려 보고 확인한다."""

import xml.etree.ElementTree as ElementTree

import numpy as np
import pytest
from PIL import Image, ImageDraw
from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication

from image_pipeline import generate
from image_pipeline.context import StageError
from image_pipeline.processors import cutout, edges, fetch, svg
from shared.schemas import FRAME_SIZE_PX, PipelineInput

WORK_PX = edges.loadPipelineConfig()["line_work_px"]
SVG_NS = "{http://www.w3.org/2000/svg}"
SNOWMAN_INPUT = PipelineInput(
    id="06a87cd6e52b2d42", category="life", image_url="shared/mock/photos/snowman.jpg"
)
SAMPLE_PHOTOS = ["snowman", "person_speech", "tower", "soccer_ball", "smartphone", "bar_chart"]


def renderSvg(svgText: str) -> np.ndarray:
    """SVG를 256px 투명 RGBA로 그린다. 브라우저 대신 Qt로 확인한다."""
    # 주의: A 파트 테스트와 같은 QApplication을 쓴다 (한 프로세스에 하나만 둘 수 있음)
    if QApplication.instance() is None:
        renderSvg.app = QApplication(["pytest", "-platform", "offscreen"])
    renderer = QSvgRenderer(QByteArray(svgText.encode("utf-8")))
    assert renderer.isValid()
    image = QImage(FRAME_SIZE_PX, FRAME_SIZE_PX, QImage.Format.Format_RGBA8888)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    renderer.render(painter)
    painter.end()
    rowBytes = image.bytesPerLine()
    pixels = np.frombuffer(bytes(image.constBits()), np.uint8).reshape(FRAME_SIZE_PX, rowBytes)
    return pixels[:, : FRAME_SIZE_PX * 4].reshape(FRAME_SIZE_PX, FRAME_SIZE_PX, 4)


def squareOutline(left=100, top=100, right=400, bottom=400) -> list[np.ndarray]:
    return [np.array([[left, top], [right, top], [right, bottom], [left, bottom]], np.float32)]


def svgFromClean(cleanImage: Image.Image) -> str:
    workImage = edges.toWorkImage(cleanImage)
    outline = edges.simplifyLines(edges.findOutline(workImage))
    lines = edges.simplifyLines(
        edges.findLines(edges.detectEdges(workImage)), edges.loadPipelineConfig()["max_lines"]
    )
    return svg.contoursToSvg(outline, lines, workImage.width)


# ── SVG 모양


def test_svg_is_frame_sized_with_work_coordinates():
    root = ElementTree.fromstring(svg.contoursToSvg(squareOutline(), [], WORK_PX))

    assert root.get("width") == str(FRAME_SIZE_PX)
    assert root.get("height") == str(FRAME_SIZE_PX)
    assert root.get("viewBox") == f"0 0 {WORK_PX} {WORK_PX}"


def test_outline_is_filled_shape_and_inner_lines_are_strokes():
    lines = [np.array([[150, 250], [350, 250]], np.float32)]

    root = ElementTree.fromstring(svg.contoursToSvg(squareOutline(), lines, WORK_PX))

    outline = root.find(f"{SVG_NS}path[@class='outline']")
    assert outline.get("fill") != "none"
    assert outline.get("fill-rule") == "evenodd"  # 고리 모양 대상의 구멍이 뚫려 보이게
    group = root.find(f"{SVG_NS}g[@class='lines']")
    assert group.get("fill") == "none"
    assert len(group.findall(f"{SVG_NS}path")) == 1


def test_line_width_comes_from_style_in_frame_pixels():
    root = ElementTree.fromstring(svg.contoursToSvg(squareOutline(), [], WORK_PX))

    framePx = svg.loadStyle()["line_width_px"]
    expected = framePx * WORK_PX / FRAME_SIZE_PX
    assert float(root.find(f"{SVG_NS}path[@class='outline']").get("stroke-width")) == expected


def test_no_outline_is_low_quality():
    with pytest.raises(StageError) as errorInfo:
        svg.contoursToSvg([], [], WORK_PX)

    assert errorInfo.value.reason == "low_quality"


# ── 실제로 그려 보기


def test_svg_draws_filled_shape_with_outline():
    pixels = renderSvg(svg.contoursToSvg(squareOutline(), [], WORK_PX))

    assert tuple(pixels[125, 125]) == (255, 255, 255, 255)  # 가운데는 흰 면
    assert pixels[20, 20, 3] == 0  # 밖은 투명
    assert pixels[50, 125, 3] > 0  # 윗변(512 좌표 100 → 256 좌표 50)에 테두리 선


def test_ring_svg_has_see_through_hole():
    ring = Image.new("RGBA", (400, 400), (0, 0, 0, 0))
    draw = ImageDraw.Draw(ring)
    draw.ellipse((40, 40, 360, 360), fill=(200, 60, 40, 255))
    draw.ellipse((140, 140, 260, 260), fill=(0, 0, 0, 0))

    pixels = renderSvg(svgFromClean(ring))

    assert pixels[128, 128, 3] == 0  # 가운데 구멍은 투명
    assert pixels[128, 40, 3] == 255  # 고리 부분은 채워짐


def test_generate_saves_svg_that_draws(tmp_path):
    meta = generate(SNOWMAN_INPUT, framesDir=tmp_path / "frames", debugDir=tmp_path / "debug")

    svgFiles = list((tmp_path / "debug" / meta.id).glob("*_line.svg"))
    assert len(svgFiles) == 1
    pixels = renderSvg(svgFiles[0].read_text(encoding="utf-8"))
    assert (pixels[..., 3] > 0).mean() > 0.05  # 그림이 보임


@pytest.mark.parametrize("photoName", SAMPLE_PHOTOS)
def test_real_samples_make_drawable_svg(photoName, realRembg):
    photo = fetch.preparePhoto(fetch.fetchPhoto(f"shared/mock/photos/{photoName}.jpg", 5))
    cleanImage = cutout.cleanCutout(cutout.removeBackground(photo))
    if photoName == "person_speech":
        cleanImage = cutout.makeSilhouette(cleanImage)

    svgText = svgFromClean(cleanImage)

    assert len(svgText.encode("utf-8")) < 30_000  # 프레임 6장을 만들 수 있을 만큼 가벼움
    assert (renderSvg(svgText)[..., 3] > 0).any()
