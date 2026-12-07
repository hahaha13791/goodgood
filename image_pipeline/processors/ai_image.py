"""기사 사진을 못 쓸 때 대표 사물을 Claude에게 그리게 한다.

Claude는 사진을 만들지 못하고 글만 쓴다. 그래서 사물을 색칠한 도형(SVG 경로와 색) 목록으로 받아 투명
배경에 그린다. 결과는 어차피 선 그림이라 사진이 아니어도 되고, 배경을 지울 필요도 없다.
한 번 그린 사물은 generated/ai_drawings/{이름}.svg에 두고 다시 쓴다. 마음에 들지 않으면 그 파일만 지운다.
키는 .env의 ANTHROPIC_API_KEY에만 두고 os.getenv로 읽는다. 키가 없으면 부르지 않는다.
모델·시간 제한 등은 pipeline.json의 ai_*, 고른 이유는 docs/ai_image.md.
"""

import asyncio
import contextlib
import logging
import os
import re
from pathlib import Path

from PIL import Image
from pydantic import BaseModel, Field, ValidationError

from image_pipeline.config import loadPipelineConfig
from image_pipeline.context import Deadline, StageError
from image_pipeline.processors import cutout, render
from shared.config import ROOT

logger = logging.getLogger(__name__)

SAVE_DIR = ROOT / "generated" / "ai_drawings"
KEY_NAME = "ANTHROPIC_API_KEY"
# 키에 쓸 수 있는 글자: 빈칸과 줄바꿈을 뺀 영어·숫자·기호
KEY_PATTERN = re.compile(r"[!-~]+")
# Claude에게 알려 주는 그림판 크기(PROMPT의 512와 같게 둔다)와, 그것을 그릴 이미지 크기
CANVAS_UNITS = 512
DRAWING_PX = 1024
# 한 번 더 그리면 나아질 수 있는 실패: 약속과 다른 모양, 너무 작음, 배경까지 칠함
REDRAW_REASONS = {"bad_image", "cutout_too_small", "low_quality"}
# 약속과 다른 값을 로그에 남길 때 앞에서부터 적는 글자 수
WRONG_VALUE_CHARS = 80
# 우리 파이프라인이 무엇을 남기고 무엇을 버리는지 알려 준다: 바깥 윤곽과 밝기가 갈리는 선만 남고 색은 바뀐다.
# 사물 이름은 공통 스키마가 영어 소문자 두 단어까지로 막아서 다른 지시문이 끼어들 수 없다.
PROMPT = """Draw one {objectName} as flat filled shapes on a 512 x 512 canvas.

The drawing becomes a 256 px sticker for a news app: a dark outline around the whole silhouette, \
plus a thin line wherever a light shape meets a dark one. All colors are then replaced by one \
color. So the object must be recognizable from its silhouette and a few inner lines alone.

- Show the whole object in its most typical view, centered, with about 40 units of empty margin \
on every side.
- Overlap neighboring shapes a little so there are no gaps between parts that belong together.
- List shapes from back to front, usually 8 to 25 of them.
- Give neighboring shapes clearly different brightness. Skip details smaller than 12 units and \
strips thinner than 8 units.
- No background, ground, shadow, text, letters or logos.
- If it is a person, draw a generic figure with a neutral expression, not anyone real.

For each shape, d is SVG path data and fill is a #rrggbb color."""


# Claude가 지켜서 답할 모양. 글자 규칙(pattern)은 API가 받지 않아 받은 뒤에 Drawing으로 확인한다.
OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "shapes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"d": {"type": "string"}, "fill": {"type": "string"}},
                "required": ["d", "fill"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["shapes"],
    "additionalProperties": False,
}


class Shape(BaseModel):
    """색칠한 도형 하나. 경로 글자와 색만 받아서 다른 태그나 속성이 끼어들 수 없다."""

    d: str = Field(pattern=r"^\s*[Mm][MmLlHhVvCcSsQqTtAaZz0-9eE+\-.,\s]*$")
    fill: str = Field(pattern=r"^#[0-9a-fA-F]{6}$")


class Drawing(BaseModel):
    """Claude가 돌려주는 그림. 뒤에 있는 도형부터 차례로."""

    shapes: list[Shape] = Field(min_length=1)


def drawObject(objectName: str, timeoutSec: float) -> Image.Image:
    """objectName(영어 소문자 명사)을 Claude가 그린 투명 배경 그림(DRAWING_PX 정사각형).

    전에 그린 사물이면 저장해 둔 그림을 쓰고 Claude를 부르지 않는다(키가 없어도 된다).
    받은 그림을 쓸 수 없으면 남은 시간 안에서 한 번만 더 그린다.
    키가 없거나 Claude가 그리지 못하면 StageError(no_image), timeoutSec 안에 못 받으면 timeout,
    받은 것을 그릴 수 없으면 bad_image, 그린 것이 너무 작거나 배경까지 칠했으면 cutout.checkDrawing의 이유,
    anthropic을 설치하지 않았으면 internal.
    """
    # 이름은 영어 소문자와 빈칸 하나뿐이라(공통 스키마) 파일 이름으로 써도 겹치거나 다른 폴더로 나가지 않는다
    savedPath = SAVE_DIR / f"{objectName.replace(' ', '_')}.svg"
    savedDrawing = _loadSaved(savedPath)
    if savedDrawing is not None:
        return savedDrawing
    key = os.getenv(KEY_NAME, "").strip()
    if not key:
        raise StageError("no_image", f"{KEY_NAME} 없음")
    if not KEY_PATTERN.fullmatch(key):
        # 주의: 이런 키로 부르면 SDK가 디버그 로그에 키를 그대로 적는다. 부르기 전에 멈춘다
        raise StageError("no_image", f"{KEY_NAME}에 쓸 수 없는 글자가 있음")
    deadline = Deadline(timeoutSec)
    try:
        svgText, drawing = _drawNew(objectName, key, deadline.remaining())
    except StageError as error:
        if error.reason not in REDRAW_REASONS or deadline.expired():
            raise
        # 같은 사물도 답이 매번 다르다. 실제로 10번에 1번꼴로 모양이 약속과 달랐다(docs/ai_image.md)
        logger.warning("%s 그림을 쓸 수 없어 한 번 더 그림: %s", objectName, error)
        svgText, drawing = _drawNew(objectName, key, deadline.remaining())
    # 주의: 쓸 수 있는 그림만 저장한다. 빈 그림을 저장하면 그 사물은 파일을 지울 때까지 기본 그림이 된다
    _save(savedPath, svgText)
    return drawing


def _drawNew(objectName: str, key: str, timeoutSec: float) -> tuple[str, Image.Image]:
    """Claude에게 새로 받은 그림의 (SVG, 그린 이미지)."""
    svgText = _toSvg(_requestDrawing(objectName, key, timeoutSec))
    return svgText, _render(svgText)


def _loadSaved(savedPath: Path) -> Image.Image | None:
    """저장해 둔 그림. 없거나 쓸 수 없으면 None(다시 그린다)."""
    if not savedPath.is_file():
        return None
    try:
        return _render(savedPath.read_text(encoding="utf-8"))
    except (StageError, OSError, ValueError):
        logger.warning("저장한 그림을 쓸 수 없어 다시 그림: %s", savedPath, exc_info=True)
        return None


def _save(savedPath: Path, svgText: str) -> None:
    """다음에 다시 쓰게 저장한다. 못 써도 이번 그림은 그대로 쓴다."""
    # 주의: 옆의 임시 파일에 다 쓴 뒤 옮긴다. 쓰다가 꺼져도 잘린 그림이 남지 않게 하려는 것.
    tempPath = savedPath.with_suffix(f".tmp{os.getpid()}")
    try:
        savedPath.parent.mkdir(parents=True, exist_ok=True)
        tempPath.write_text(svgText, encoding="utf-8")
        os.replace(tempPath, savedPath)
    except OSError:
        logger.warning("그림을 저장하지 못함: %s", savedPath, exc_info=True)
        with contextlib.suppress(OSError):
            tempPath.unlink(missing_ok=True)


def _requestDrawing(objectName: str, key: str, timeoutSec: float) -> Drawing:
    """Claude를 한 번 불러 그림을 받는다."""
    deadline = Deadline(timeoutSec)
    try:
        # 키가 있을 때만 쓰므로 여기서 불러온다. 아직 설치하지 않은 PC도 서버는 켜진다
        import anthropic
    except ImportError:
        detail = "anthropic이 없음: pip install -r requirements.txt"
        logger.warning(detail)
        raise StageError("internal", detail) from None
    # 주의: 처음 불러올 때는 몇 초 걸린다. 그만큼 덜 기다려야 전체가 timeoutSec를 넘지 않는다
    if deadline.expired():
        raise StageError("timeout", "anthropic을 불러오다 시간을 다 씀")

    try:
        response = asyncio.run(_askClaude(objectName, key, deadline.remaining()))
    except (TimeoutError, anthropic.APITimeoutError):
        raise StageError("timeout", f"Claude 그림 시간 초과: {timeoutSec:.1f}초") from None
    except anthropic.APIStatusError as error:
        # 키가 틀렸거나 충전한 돈을 다 쓰면 모든 기사가 조용히 기본 그림이 되므로 경고로 남긴다
        detail = f"Claude 그림 HTTP {error.status_code} {error.type or ''}".rstrip()
        logger.warning(detail)
        raise StageError("no_image", detail) from None
    except anthropic.AnthropicError as error:
        raise StageError("no_image", f"Claude 그림 받기 실패: {type(error).__name__}") from error
    if response.stop_reason != "end_turn":
        # refusal(그리기를 거절), max_tokens(그리다 잘림). 다른 모델로 다시 부르지 않고 기본 그림으로 넘긴다
        raise StageError("no_image", f"Claude가 그림을 끝내지 못함: {response.stop_reason}")
    text = "".join(block.text for block in response.content if block.type == "text")
    try:
        return Drawing.model_validate_json(text)
    except ValidationError as error:
        # 첫 번째로 다른 곳과 그 값을 남긴다. 개수만 적으면 지시문과 규칙 중 무엇을 고칠지 알 수 없다
        first = error.errors()[0]
        place = ".".join(str(part) for part in first["loc"]) or "전체"
        value = repr(first["input"])[:WRONG_VALUE_CHARS]
        raise StageError(
            "bad_image", f"그림 모양이 약속과 다름: {error.error_count()}곳, {place} = {value}"
        ) from error


async def _askClaude(objectName: str, key: str, timeoutSec: float):
    """사물 하나를 그려 달라고 보내고 응답을 그대로 돌려준다."""
    import anthropic

    config = loadPipelineConfig()
    outputFormat = {"type": "json_schema", "schema": OUTPUT_SCHEMA}
    # 주의: SDK의 timeout은 한 번 읽을 때마다의 제한이고, 실패하면 SDK가 스스로 다시 부른다. 다시 부르는
    # 것까지 합쳐 timeoutSec를 넘지 않게 전체를 감싼다.
    async with asyncio.timeout(timeoutSec):
        async with anthropic.AsyncAnthropic(api_key=key, timeout=timeoutSec) as client:
            return await client.messages.create(
                model=config["ai_model"],
                max_tokens=config["ai_max_tokens"],
                output_config={"effort": config["ai_effort"], "format": outputFormat},
                messages=[{"role": "user", "content": PROMPT.format(objectName=objectName)}],
            )


def _toSvg(drawing: Drawing) -> str:
    """도형 목록을 SVG 문자열로."""
    paths = "".join(f'<path d="{shape.d}" fill="{shape.fill}"/>' for shape in drawing.shapes)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{CANVAS_UNITS}" height="{CANVAS_UNITS}" '
        f'viewBox="0 0 {CANVAS_UNITS} {CANVAS_UNITS}">{paths}</svg>'
    )


def _render(svgText: str) -> Image.Image:
    """SVG를 투명 배경 그림으로. 그릴 수 없으면 bad_image, 쓸 수 없는 크기면 checkDrawing의 이유."""
    try:
        drawing = render.renderSvg(svgText, DRAWING_PX)
    except ValueError as error:
        raise StageError("bad_image", f"그릴 수 없는 그림: {error}") from error
    # Qt는 좌표가 빠졌거나 그림판 밖인 도형을 오류 없이 빈 그림으로 그려서 여기서 거른다
    cutout.checkDrawing(drawing)
    return drawing
