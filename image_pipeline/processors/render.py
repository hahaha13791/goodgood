"""⑨ SVG → 투명 PNG. PySide6의 QSvgRenderer로 그린다.

팀이 이미 PySide6를 쓰므로 따로 설치할 것이 없다. (Windows에서 CairoSVG는 DLL 문제로 쓰지 않는다)
"""

import re

from PIL import Image
from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

from shared.schemas import FRAME_SIZE_PX

# 우리 SVG(svg.contoursToSvg)가 쓰는 태그. 이 밖의 태그가 있으면 그리지 않는다 (renderSvg의 주의 참고)
ALLOWED_TAGS = {"svg", "g", "path"}
# 여는 태그의 이름. <?xml, <!DOCTYPE, <!--, svg:text 같은 것도 이름으로 잡혀서 거절된다
OPEN_TAG_PATTERN = re.compile(r"<([^/\s>][^\s/>]*)")


def renderSvg(svgText: str, sizePx: int = FRAME_SIZE_PX) -> Image.Image:
    """SVG 문자열을 sizePx 정사각형 투명 RGBA 이미지로 그린다. 그릴 수 없는 SVG면 ValueError.

    주의: Qt 앱 객체(QGuiApplication)를 만들지 않는다. 누가 generate()를 부르든 이 함수는 generate()의
    작업 스레드(_WORKER)에서 도는데, Qt 앱은 메인 스레드에서만 만들어야 한다. 앱이 없어도 도형은
    그려지지만, 글자는 글꼴을 찾다가 프로세스가 통째로 죽는다. 글자는 <text> 말고도 접두사(svg:text),
    DOCTYPE 엔티티, <image> 안에 넣은 SVG 등으로 숨길 수 있어서, 막을 것을 고르지 않고 우리 SVG가 쓰는
    태그(ALLOWED_TAGS)만 있을 때 그린다. 스타일(#42) 등으로 태그가 늘면 ALLOWED_TAGS에 더한다.
    """
    if not set(OPEN_TAG_PATTERN.findall(svgText)) <= ALLOWED_TAGS:
        raise ValueError("우리 SVG에 없는 태그가 있어서 그리지 않음")
    renderer = QSvgRenderer(QByteArray(svgText.encode("utf-8")))
    if not renderer.isValid():
        raise ValueError("SVG를 읽을 수 없음")
    canvas = QImage(sizePx, sizePx, QImage.Format.Format_RGBA8888)
    canvas.fill(Qt.GlobalColor.transparent)
    painter = QPainter(canvas)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter)
    painter.end()
    # RGBA8888은 한 줄이 늘 (너비 × 4)바이트라 줄 끝 여백 없이 그대로 읽는다
    return Image.frombytes("RGBA", (sizePx, sizePx), bytes(canvas.constBits()))
