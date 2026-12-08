"""임시 그림: 카테고리 색 동그라미가 위아래로 흔들리는 프레임.

기본 그림 폴더(assets/defaults)가 비었거나 깨졌을 때도 앱이 재생할 것이 있게 하는 안전장치다.
"""

import math

from PIL import Image, ImageDraw

from image_pipeline.config import loadStyle
from shared.schemas import FRAME_SIZE_PX

WOBBLE_PX = 6  # 위아래로 흔들리는 폭


def drawFrames(category: str, frameCount: int) -> list[Image.Image]:
    """category 색 동그라미 frameCount장."""
    style = loadStyle()
    sizePx = FRAME_SIZE_PX
    colorHex = style["category_colors"].get(category, style["category_colors"]["etc"])
    marginPx = style["padding_px"] * 2
    frameList = []
    for index in range(frameCount):
        image = Image.new("RGBA", (sizePx, sizePx), (0, 0, 0, 0))  # 투명 배경
        offsetPx = round(WOBBLE_PX * math.sin(index / frameCount * 2 * math.pi))
        box = (marginPx, marginPx + offsetPx, sizePx - marginPx, sizePx - marginPx + offsetPx)
        ImageDraw.Draw(image).ellipse(
            box, fill=colorHex, outline=style["border_color"], width=style["border_width_px"]
        )
        frameList.append(image)
    return frameList
