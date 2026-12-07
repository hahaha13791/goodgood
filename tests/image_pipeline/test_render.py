"""⑨ SVG → 투명 PNG(render.py)."""

import base64
import json
import math
import subprocess
import sys
import textwrap
from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image

from image_pipeline import config, generate
from image_pipeline.config import EDGE_BLEED_PX, loadPipelineConfig, loadStyle
from image_pipeline.processors import edges, render
from shared.config import ROOT
from shared.mock import MOCK_DIR
from shared.schemas import FRAME_COUNT, FRAME_SIZE_PX, PipelineInput

# 프레임에서 선 굵기의 절반 + 흰 테두리 + 크기를 바꿀 때 번지는 몇 px + 살랑임으로 밀리는 양.
# 대상에서 이보다 먼 곳은 투명해야 한다.
OUTSIDE_MARGIN_PX = (
    loadStyle()["line_width_px"] // 2
    + loadStyle()["border_width_px"]
    + EDGE_BLEED_PX
    + math.ceil(loadPipelineConfig()["sway_px"])
)
# 대상 안에서 면·선으로 덮여야 하는 비율. 가장자리 몇 px는 부드럽게 그려져 반투명일 수 있다.
MIN_FILLED_RATIO = 0.95
# 선 그림 SVG처럼 512 좌표를 256px로 보여 주는 노란 면과 짙은 바깥 선.
# 면을 흰색이 아닌 색으로 둔 것은 SVG에 적은 색이 그대로 나오는지 보려는 것.
SQUARE_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="256" height="256" viewBox="0 0 512 512">'
    '<path d="M100,100 L412,100 L412,412 L100,412 Z" fill="#e0b030" '
    'stroke="#222222" stroke-width="12"/></svg>'
)
# 글자가 든 SVG. Qt 앱이 없으면 그리다가 프로세스가 죽는다.
TEXT_SQUARE_SVG = SQUARE_SVG.replace("</svg>", '<text x="10" y="40">A</text></svg>')
# 글자를 넣거나 숨기는 여러 방법. 모두 그리기 전에 거절해야 한다.
TEXT_SVGS = {
    "text": TEXT_SQUARE_SVG,
    "prefixed-text": (
        '<svg:svg xmlns:svg="http://www.w3.org/2000/svg" width="256" height="256">'
        '<svg:text x="10" y="40">가</svg:text></svg:svg>'
    ),
    "tspan": SQUARE_SVG.replace("</svg>", "<tspan>가</tspan></svg>"),
    "entity": (
        "<!DOCTYPE svg [<!ENTITY t \"&#60;text x='10' y='40'&#62;가&#60;/text&#62;\">]>"
        + SQUARE_SVG.replace("</svg>", "&t;</svg>")
    ),
    # <image> 안에 글자가 든 SVG를 data 주소로 넣음
    "image-data": SQUARE_SVG.replace(
        "</svg>",
        '<image width="100" height="100" href="data:image/svg+xml;base64,'
        + base64.b64encode(TEXT_SQUARE_SVG.encode("utf-8")).decode("ascii")
        + '"/></svg>',
    ),
    # 글자마다 \x00을 끼우면 Qt는 UTF-16으로 읽지만 문자열 검사에는 태그가 안 보인다
    "utf16-like": "".join(char + "\x00" for char in TEXT_SQUARE_SVG),
}
# 다른 프로세스를 띄우는 테스트의 시간 제한(초)
SUBPROCESS_TIMEOUT_SEC = 60


def test_render_is_transparent_outside_shape():
    image = render.renderSvg(SQUARE_SVG)

    assert image.mode == "RGBA"
    assert image.size == (FRAME_SIZE_PX, FRAME_SIZE_PX)
    for corner in [(0, 0), (255, 0), (0, 255), (255, 255)]:
        assert image.getpixel(corner)[3] == 0
    assert image.getpixel((128, 128)) == (0xE0, 0xB0, 0x30, 255)  # 가운데는 면 색 그대로
    assert image.getpixel((50, 128))[:3] == (0x22, 0x22, 0x22)  # 바깥 선(512 좌표 100 → 50)


def test_render_scales_view_box_to_size():
    image = render.renderSvg(SQUARE_SVG, sizePx=64)

    assert image.size == (64, 64)
    assert image.getpixel((32, 32))[3] == 255
    assert image.getpixel((2, 2))[3] == 0


@pytest.mark.parametrize("brokenSvg", ["<svg 깨진", "", "그림 아님"])
def test_broken_svg_raises_value_error(brokenSvg):
    with pytest.raises(ValueError):
        render.renderSvg(brokenSvg)


@pytest.mark.parametrize("textSvg", TEXT_SVGS.values(), ids=TEXT_SVGS.keys())
def test_svg_with_text_is_refused_before_drawing(textSvg):
    with pytest.raises(ValueError):
        render.renderSvg(textSvg)


def test_render_works_in_worker_thread_without_qt_app():
    """generate()의 작업 스레드처럼 Qt 앱 객체 없이, 메인이 아닌 스레드에서 그려도 프로세스가 죽지 않는다.

    이 pytest 프로세스에는 다른 테스트가 만든 Qt 앱이 있을 수 있어서 새 프로세스로 확인한다.
    """
    script = textwrap.dedent(
        f"""
        import threading
        from image_pipeline.processors import render
        result = {{}}
        def work():
            result["pixel"] = render.renderSvg({SQUARE_SVG!r}).getpixel((128, 128))
        worker = threading.Thread(target=work)
        worker.start()
        worker.join()
        print(result["pixel"])
        """
    )

    childResult = subprocess.run(
        [sys.executable, "-c", script],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=SUBPROCESS_TIMEOUT_SEC,
    )

    assert childResult.returncode == 0, childResult.stderr
    assert childResult.stdout.strip() == "(224, 176, 48, 255)"


# ── generate()에 연결


def loadMockInput(photoName: str) -> PipelineInput:
    """목업 기사 중 이 사진을 쓰는 첫 기사."""
    rows = json.loads((MOCK_DIR / "pipeline_inputs.json").read_text(encoding="utf-8"))
    row = next(row for row in rows if (row["image_url"] or "").endswith(f"/{photoName}.jpg"))
    return PipelineInput.model_validate(row)


def generateInto(tmp_path, pipelineInput: PipelineInput) -> tuple[Path, Path, dict]:
    """generate()를 돌리고 (프레임 폴더, 중간 결과 폴더, 내부 기록)을 돌려준다."""
    meta = generate(pipelineInput, framesDir=tmp_path / "frames", debugDir=tmp_path / "debug")
    folderName = meta.frame_dir.removeprefix("generated/frames/")
    debugDir = tmp_path / "debug" / folderName
    record = json.loads((debugDir / "result.json").read_text(encoding="utf-8"))
    return tmp_path / "frames" / folderName, debugDir, record


def readAlpha(imagePath: Path) -> np.ndarray:
    with Image.open(imagePath) as image:
        assert image.size == (FRAME_SIZE_PX, FRAME_SIZE_PX)
        assert image.mode == "RGBA"
        return np.asarray(image.getchannel("A"))


def loadSubjectMask(debugDir: Path) -> np.ndarray:
    """선을 찾은 그림(인물이면 실루엣, 아니면 정리된 그림)의 대상 자리를 프레임 크기 참/거짓으로."""
    sourcePaths = list(debugDir.glob("*_silhouette.png")) or list(debugDir.glob("*_clean.png"))
    assert len(sourcePaths) == 1
    with Image.open(sourcePaths[0]) as sourceImage:
        workImage = edges.toWorkImage(sourceImage)
    alpha = workImage.getchannel("A").resize(
        (FRAME_SIZE_PX, FRAME_SIZE_PX), Image.Resampling.NEAREST
    )
    return np.asarray(alpha) > 0


def assertDrawnOnlyOnSubject(frameDir: Path, debugDir: Path) -> None:
    """프레임 6장 모두 대상에서 먼 곳은 투명하고, 대상 자리는 거의 다 채워졌는지 본다."""
    subject = loadSubjectMask(debugDir)
    kernelSizePx = 2 * OUTSIDE_MARGIN_PX + 1
    nearSubject = cv2.dilate(
        subject.astype(np.uint8), np.ones((kernelSizePx, kernelSizePx), np.uint8)
    )
    framePaths = sorted(frameDir.glob("frame_*.png"))
    assert len(framePaths) == FRAME_COUNT
    for framePath in framePaths:
        alpha = readAlpha(framePath)
        assert not alpha[nearSubject == 0].any(), framePath.name  # 대상에서 먼 곳은 모두 투명
        # 대상 자리는 면으로 채워짐
        assert (alpha[subject] == 255).mean() > MIN_FILLED_RATIO, framePath.name


def assertFrameEdgesTransparent(frameDir: Path) -> None:
    """흰 테두리가 프레임 밖으로 잘리지 않음: 6장 모두 프레임 가장자리 한 줄이 투명."""
    for framePath in sorted(frameDir.glob("frame_*.png")):
        alpha = readAlpha(framePath)
        assert not alpha[[0, -1], :].any() and not alpha[:, [0, -1]].any(), framePath.name


def test_generate_photo_article_makes_six_swaying_frames(tmp_path):
    frameDir, debugDir, record = generateInto(tmp_path, loadMockInput("snowman"))

    assert record["source"] == "photo"
    framePaths = sorted(frameDir.glob("frame_*.png"))
    assert len(framePaths) == FRAME_COUNT
    # 살랑임 효과(#43)로 6장이 모두 다른 그림
    assert len({path.read_bytes() for path in framePaths}) == FRAME_COUNT
    alpha = readAlpha(framePaths[0])
    assert alpha.max() == 255  # 그림이 있음
    assert alpha.min() == 0  # 투명한 곳도 있음
    assert len(list(debugDir.glob("*_frame.png"))) == 1  # 중간 결과에도 그린 그림을 남김


def test_generate_frame_is_transparent_outside_subject(tmp_path):
    frameDir, debugDir, _ = generateInto(tmp_path, loadMockInput("snowman"))

    assertDrawnOnlyOnSubject(frameDir, debugDir)


def test_render_failure_falls_back_to_default(tmp_path, monkeypatch):
    calls = []

    def failRender(*args, **kwargs):
        calls.append(args)
        raise ValueError("그리기 실패")

    monkeypatch.setattr(render, "renderSvg", failRender)

    frameDir, _, record = generateInto(tmp_path, loadMockInput("snowman"))

    assert calls  # 그리기 단계까지 와서 실패한 것
    assert record["source"] == "default"
    assert record["photo_error"] == "internal"
    assert len(list(frameDir.glob("frame_*.png"))) == FRAME_COUNT


def test_real_photo_articles_end_as_photo_frames(samplePhotoName, realRembg, tmp_path):
    frameDir, debugDir, record = generateInto(tmp_path, loadMockInput(samplePhotoName))

    assert record["source"] == "photo", record
    assertDrawnOnlyOnSubject(frameDir, debugDir)
    assertFrameEdgesTransparent(frameDir)


def test_real_photo_frames_keep_too_thick_border_inside(
    samplePhotoName, realRembg, tmp_path, monkeypatch, freshLoadStyle
):
    # PR 리뷰에서 재현: style.json의 border_width_px를 24로 두면 탑은 위·아래, 축구공은 네 가장자리에서
    # 흰 테두리가 프레임 밖으로 잘렸다. 이제는 여백에 들어가는 가장 굵은 값으로 줄여 그린다.
    # 주의: loadStyle은 처음 읽은 값을 기억하므로, 경로를 바꾸기 전에는 부르지 않는다
    repoStyle = json.loads(config.STYLE_PATH.read_text(encoding="utf-8"))
    stylePath = tmp_path / "style.json"
    stylePath.write_text(json.dumps({**repoStyle, "border_width_px": 24}), encoding="utf-8")
    monkeypatch.setattr(config, "STYLE_PATH", stylePath)
    usedBorderPx = freshLoadStyle()["border_width_px"]
    assert usedBorderPx == config.maxBorderPx(repoStyle["line_width_px"]) < 24

    frameDir, _, record = generateInto(tmp_path, loadMockInput(samplePhotoName))

    assert record["source"] == "photo", record
    assertFrameEdgesTransparent(frameDir)
