"""⑨ SVG → 투명 PNG(render.py)."""

import base64
import subprocess
import sys
import textwrap

import pytest

from image_pipeline.processors import render
from shared.config import ROOT
from shared.schemas import FRAME_SIZE_PX

# 선 그림 SVG처럼 512 좌표를 256px로 보여 주는 노란 면과 짙은 테두리.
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
    assert image.getpixel((50, 128))[:3] == (0x22, 0x22, 0x22)  # 테두리(512 좌표 100 → 50)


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
