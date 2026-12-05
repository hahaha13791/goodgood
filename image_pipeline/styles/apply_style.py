"""⑦ SVG에 스타일 입히기: 카테고리 색 면과 흰 테두리.

svg.contoursToSvg가 만든 선 그림(바깥 윤곽 path.outline, 안쪽 선 g.lines)을 받아
바깥 윤곽 안을 카테고리 색으로 칠하고, 바깥 윤곽을 따라 흰 테두리를 둘러 스티커처럼 보이게 한다.
어떤 사진에서 나온 그림이든 색만 카테고리마다 다르고 모양새는 같다. 선 굵기·색은 svg.py가 이미 입힌다.
"""

import xml.etree.ElementTree as ElementTree

from image_pipeline.config import loadStyle

SVG_NAMESPACE = "http://www.w3.org/2000/svg"
SVG_PATH_TAG = f"{{{SVG_NAMESPACE}}}path"


def applyStyle(svgText: str, category: str) -> str:
    """선 그림 SVG에 category 색 면과 흰 테두리를 입힌 SVG 문자열. 우리 선 그림 모양이 아니면 ValueError.

    흰 테두리는 바깥 윤곽과 같은 경로를 흰색으로 더 굵게 그린 것이다. 바깥 윤곽 뒤에 깔아서 짙은 바깥 선
    밖으로 border_width_px만큼 보인다. 흰 테두리가 프레임 밖으로 잘리지 않을 만큼 대상 둘레에 여백이
    있어야 한다(cutout.cleanCutout의 cutout_margin_ratio). 그래서 굵기는 config.readStyle이
    config.maxBorderPx 안으로 줄여 둔다.
    """
    try:
        root = ElementTree.fromstring(svgText)
    except ElementTree.ParseError as error:
        raise ValueError(f"SVG를 읽을 수 없음: {error}") from error
    outline = root.find(f"{SVG_PATH_TAG}[@class='outline']")
    if outline is None:
        raise ValueError("선 그림의 바깥 윤곽(path.outline)이 없음")
    style = loadStyle()
    categoryColors = style["category_colors"]
    outline.set("fill", categoryColors.get(category, categoryColors["etc"]))
    if style["border_width_px"] > 0:
        lineWidth = float(outline.get("stroke-width", 0))
        # 굵기 설정은 프레임 기준 px이라 SVG 좌표 단위로 바꾼다
        borderWidth = lineWidth + 2 * style["border_width_px"] * _unitsPerPx(root)
        border = ElementTree.Element(
            SVG_PATH_TAG,
            {
                "class": "border",
                "d": outline.get("d", ""),
                "fill": style["border_color"],
                "fill-rule": "evenodd",
                "stroke": style["border_color"],
                "stroke-width": f"{borderWidth:.1f}",
                "stroke-linejoin": "round",
            },
        )
        root.insert(list(root).index(outline), border)
    return _toSvgText(root)


def _unitsPerPx(root: ElementTree.Element) -> float:
    """프레임 1px이 SVG 좌표로 얼마인지. viewBox 너비 ÷ width (작업 크기 512 ÷ 프레임 256 = 2)."""
    try:
        viewBoxWidth = float(root.get("viewBox", "").split()[2])
        return viewBoxWidth / float(root.get("width", ""))
    except (IndexError, ValueError, ZeroDivisionError) as error:
        raise ValueError("SVG의 viewBox·width로 크기를 알 수 없음") from error


def _toSvgText(root: ElementTree.Element) -> str:
    """접두사 없이 SVG 문자열로 되돌린다."""
    # 주의: ElementTree는 그냥 저장하면 태그에 ns0: 접두사를 붙이는데, 그러면 render.renderSvg가
    # 모르는 태그로 보고 거절한다. register_namespace는 프로세스 전체 설정을 바꾸므로 쓰지 않고,
    # tostring의 default_namespace는 접두사 없는 속성(d, fill 등)이 있으면 오류라 쓸 수 없다.
    for element in root.iter():
        element.tag = element.tag.removeprefix(f"{{{SVG_NAMESPACE}}}")
    root.set("xmlns", SVG_NAMESPACE)
    return ElementTree.tostring(root, encoding="unicode")
