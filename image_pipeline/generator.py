"""generate(입력) → FrameMeta. 파이프라인 단계를 차례로 실행한다.

대체 순서: 기사 사진 → (사진 실패 시) Claude가 그린 그림 → 카테고리 기본 그림.
어떤 입력이 와도 예외를 밖으로 내지 않고, frame_dir에 frame_00.png~frame_05.png를 둔다.
사진 그림은 기사 폴더 generated/frames/{id}에, 여러 기사가 같이 쓰는 AI 그림과 기본 그림은
generated/frames/library/ 아래 공용 폴더에 둔다(docs/default_frames.md).
어느 경로로 나왔는지·실패 이유는 FrameMeta가 아니라 C 내부 기록(record.py)에만 남긴다.

실행: python -m image_pipeline.generator --input shared/mock/pipeline_inputs.json
"""

import argparse
import json
import logging
import shutil
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from pathlib import Path

from PIL import Image

from image_pipeline.config import ASSETS_DIR, loadPipelineConfig
from image_pipeline.context import Deadline, StageContext, StageError
from image_pipeline.processors import (
    ai_image,
    cutout,
    edges,
    fetch,
    placeholder,
    quality,
    render,
    svg,
)
from image_pipeline.processors.frames import swayFrames
from image_pipeline.record import DEBUG_DIR, FailReason, Record, Source, writeRecord
from image_pipeline.styles import apply_style
from shared.config import FRAMES_DIR
from shared.schemas import (
    FRAME_COUNT,
    FRAME_SIZE_PX,
    GENERATE_TIMEOUT_SEC,
    FrameMeta,
    PipelineInput,
)
from shared.schemas.frames import FRAMES_PREFIX

logger = logging.getLogger(__name__)

# 프레임(또는 기본 그림)과 기록을 저장하는 데 남겨 두는 시간. 사진·AI 경로는 나머지 시간 안에 끝나야 한다.
SAVE_RESERVE_SEC = 5


# 주의: 작업 스레드는 하나만 둔다. 시간 초과로 버린 작업이 아직 돌고 있으면 다음 기사는
# 그 뒤에 줄을 서므로, 무거운 단계 두 개가 동시에 돌지 않는다.
_WORKER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="image-pipeline")

# 여러 기사가 같이 가리키는 공용 폴더가 모이는 곳: generated/frames/library/default_life, …/robot_tech
LIBRARY_FOLDER = "library"
FRAME_NAMES = tuple(f"frame_{index:02d}.png" for index in range(FRAME_COUNT))
# 같은 이름 뒤에 붙이는 번호의 끝. 여기까지 다 찼으면 어딘가 잘못된 것이라 멈춘다
MAX_FOLDER_NUMBER = 999


def generate(
    pipelineInput: PipelineInput, framesDir: Path = FRAMES_DIR, debugDir: Path = DEBUG_DIR
) -> FrameMeta:
    """기사 한 건의 플립북 프레임을 만들고 결과를 돌려준다. 예외를 내지 않는다."""
    try:
        return _generate(pipelineInput, framesDir, debugDir)
    except Exception:
        logger.exception("%s 처리 중 예외, 기본 그림으로", pipelineInput.id)
    return _makeMeta(pipelineInput, _shareDefaultFrames(framesDir, pipelineInput))


def _generate(pipelineInput: PipelineInput, framesDir: Path, debugDir: Path) -> FrameMeta:
    """generate()의 본체. 프레임 저장과 내부 기록 저장의 실패를 따로 다룬다."""
    startTime = time.monotonic()
    record = Record(id=pipelineInput.id, source="default")
    # 저장이 될 때 공용 기본 그림 폴더를 미리 만들어 둔다. 나중에 저장이 막혀도 돌려줄 곳이 생긴다.
    _shareDefaultFrames(framesDir, pipelineInput)
    articleFolder = _newArticleFolder(framesDir, debugDir, pipelineInput.id)
    context = StageContext(
        pipelineInput=pipelineInput,
        deadline=Deadline(GENERATE_TIMEOUT_SEC - SAVE_RESERVE_SEC),
        debugDir=debugDir / articleFolder,
    )

    folderName = None
    frames = _runWithDeadline(context, record)
    if frames is not None:
        try:
            folderName = _storeFrames(
                framesDir, pipelineInput, record.source, articleFolder, frames
            )
        except Exception:
            logger.exception("%s 프레임 저장 실패, 기본 그림으로", pipelineInput.id)
            _markSaveFailed(record)
    if folderName is None:
        # 주의: 위에서 미리 만든 이름을 그대로 쓰지 않는다. 그때 저장이 잠깐 막혔으면 빈 경로가 나간다
        folderName = _shareDefaultFrames(framesDir, pipelineInput)

    meta = _makeMeta(pipelineInput, folderName)
    record.frame_dir = meta.frame_dir
    record.elapsed_sec = round(time.monotonic() - startTime, 2)
    try:
        writeRecord(record, articleFolder, debugDir)
    except Exception:
        # 주의: 내부 기록은 C만 보는 확인용이다. 못 써도 만든 프레임은 그대로 돌려준다.
        logger.exception("%s 내부 기록 저장 실패", pipelineInput.id)
    return meta


def _runWithDeadline(context: StageContext, record: Record) -> list[Image.Image] | None:
    """사진 → AI 경로를 시간 예산 안에서 돌린다. 시간이 넘으면 기다리지 않고 None."""

    # 주의: 작업 스레드는 자기 기록(attemptRecord)과 context.quality에만 쓰고, 여기서 한 번만
    # record로 옮긴다. 시간이 넘은 뒤에 스레드가 끝나도
    # 이미 저장한 기록·프레임을 건드리지 않게 하려는 것.
    attemptRecord = Record(id=record.id, source="default")

    def attempt() -> list[Image.Image] | None:
        frames = _tryPath("photo", _makeFromPhoto, context, attemptRecord)
        if frames is None and not context.deadline.expired():
            frames = _tryPath("ai", _makeFromAi, context, attemptRecord)
        return frames

    future = _WORKER.submit(attempt)
    try:
        frames = future.result(timeout=max(context.deadline.remaining(), 0))
    except FutureTimeout:
        # 아직 시작하지 못한 작업이면 취소되고, 돌고 있으면 다음 확인 지점(checkTime)에서 멈춘다.
        future.cancel()
        logger.warning("%s 시간 초과, 기본 그림으로", context.pipelineInput.id)
        record.photo_error = attemptRecord.photo_error or "timeout"
        record.ai_error = attemptRecord.ai_error or (
            "timeout" if attemptRecord.photo_error else None
        )
        record.quality = context.quality
        return None
    record.source = attemptRecord.source
    record.photo_error = attemptRecord.photo_error
    record.ai_error = attemptRecord.ai_error
    record.quality = context.quality
    return frames


def _tryPath(source: Source, makeFrames, context: StageContext, record: Record):
    """사진·AI 경로 하나를 시도한다. 실패하면 이유를 기록하고 None."""
    pipelineInput = context.pipelineInput
    try:
        context.checkTime()
        frames = makeFrames(context)
    except StageError as error:
        reason: FailReason = error.reason
        logger.info("%s %s 실패: %s", pipelineInput.id, source, error)
    except Exception:
        reason = "internal"
        logger.exception("%s %s 단계 예외", pipelineInput.id, source)
    else:
        record.source = source
        return frames
    if source == "photo":
        record.photo_error = reason
    else:
        record.ai_error = reason
    return None


def _makeFromPhoto(context: StageContext) -> list[Image.Image]:
    """기사 사진 → 배경 제거 → 품질 검사 → 프레임 6장.

    품질 점수가 pipeline.json의 min_quality 미만이면 StageError(low_quality)로 다음 대체로 넘긴다.
    """
    pipelineInput = context.pipelineInput
    if not pipelineInput.image_url:
        raise StageError("no_image", "image_url 없음")
    config = loadPipelineConfig()
    timeoutSec = min(config["photo_timeout_sec"], context.deadline.remaining())
    photo = fetch.fetchPhoto(pipelineInput.image_url, timeoutSec)
    context.checkTime()  # 내려받는 동안 시간을 다 썼으면 보정 전에 멈춘다
    fetch.checkPhoto(photo)
    photo = fetch.preparePhoto(photo)
    context.saveDebug("input", photo)
    cutImage = cutout.removeBackground(photo)
    # 정리 단계에서 걸려도 rembg가 남긴 것을 볼 수 있게 먼저 저장한다
    context.saveDebug("cutout", cutImage)
    cleanImage = cutout.cleanCutout(cutImage)
    context.saveDebug("clean", cleanImage)
    # 점수는 셋째 자리까지라(quality.SCORE_DECIMALS) 기록에 남는 값으로 그대로 판단한다
    context.quality = quality.scoreCutout(cutImage)
    if context.quality < config["min_quality"]:
        # 넓은 장면·군중·클로즈업처럼 그려도 무엇인지 알아보기 어려운 대상은 다음 대체로 넘긴다
        raise StageError("low_quality", f"알아보기 어려운 대상: 품질 점수 {context.quality:.3f}")
    return _drawFrames(context, cleanImage)


def _makeFromAi(context: StageContext) -> list[Image.Image]:
    """대표 사물 이름(없으면 첫 후보)으로 Claude가 그린 그림 → 프레임 6장.

    배경이 처음부터 투명해서 배경 제거는 건너뛰고, 선 찾기부터는 기사 사진과 같은 단계를 쓴다.
    품질 점수도 매기지 않는다. 기사 사진에 섞인 넓은 장면·군중을 거르는 기준이라, 기차처럼
    옆으로 긴 물건 하나만 그린 그림까지 떨어뜨린다.
    """
    objectName = _objectName(context.pipelineInput)
    if not objectName:
        raise StageError("no_image", "그릴 사물 이름 없음")
    timeoutSec = min(loadPipelineConfig()["ai_timeout_sec"], context.deadline.remaining())
    drawing = ai_image.drawObject(objectName, timeoutSec)
    context.saveDebug("ai_drawing", drawing)
    cleanImage = cutout.centerDrawing(drawing)
    context.saveDebug("clean", cleanImage)
    return _drawFrames(context, cleanImage)


def _objectName(pipelineInput: PipelineInput) -> str:
    """AI에게 그리게 할 사물 이름: 대표 사물, 비었으면 첫 후보. 모두 비었으면 빈 문자열."""
    names = [pipelineInput.object_en, *pipelineInput.object_candidates]
    return next((name for name in names if name), "")


def _drawFrames(context: StageContext, cleanImage: Image.Image) -> list[Image.Image]:
    """배경을 지운 대상 → 선 → 살랑임 6장 → SVG → 스타일 → PNG."""
    pipelineInput = context.pipelineInput
    config = loadPipelineConfig()
    if pipelineInput.object_type == "person" and config["person_silhouette"]:
        # 실루엣은 얼굴 세부와 함께 무슨 장면인지(옷·연단·마이크)도 지워서 기본은 끄고
        # 인물도 선으로 그린다. 얼굴을 그리지 않아야 할 때 켠다.
        cleanImage = cutout.makeSilhouette(cleanImage)
        context.saveDebug("silhouette", cleanImage)
    workImage = edges.toWorkImage(cleanImage)
    outline = edges.simplifyLines(edges.findOutline(workImage), config["max_lines"])
    # 안쪽 선 개수는 findLines가 덩어리마다 가장 긴 선을 먼저 남기는 순서로 자른다
    lines = edges.simplifyLines(edges.findLines(edges.detectEdges(workImage), config["max_lines"]))
    context.saveDebug("edges", edges.drawLines(workImage, outline, lines))
    # 기울이기 전 그림도 중간 결과로 남겨, 효과 때문에 망가졌는지 선 그림부터 망가졌는지 가를 수 있게 한다
    svgText = svg.contoursToSvg(outline, lines, workImage.width)
    context.saveDebugText("line", svgText, ".svg")
    styledSvg = apply_style.applyStyle(svgText, pipelineInput.category)
    context.saveDebugText("style", styledSvg, ".svg")
    context.saveDebug("frame", render.renderSvg(styledSvg))
    frameImages = []
    for frameOutline, frameLines in swayFrames(outline, lines, workImage.width):
        context.checkTime()  # 시간이 넘었으면 남은 장을 그리지 않고 멈춘다
        frameSvg = svg.contoursToSvg(frameOutline, frameLines, workImage.width)
        frameImages.append(
            render.renderSvg(apply_style.applyStyle(frameSvg, pipelineInput.category))
        )
    return frameImages


def _loadDefaultFrames(pipelineInput: PipelineInput) -> list[Image.Image]:
    """assets/defaults/{category}/frame_NN.png. 비었거나 깨지면 임시 그림."""
    categoryDir = ASSETS_DIR / "defaults" / pipelineInput.category
    try:
        framePaths = sorted(categoryDir.glob("frame_*.png"))
        if len(framePaths) != FRAME_COUNT:
            raise FileNotFoundError(f"기본 그림 {len(framePaths)}장: {categoryDir}")
        return [Image.open(path).convert("RGBA") for path in framePaths]
    except Exception:
        # 주의: 기본 그림 폴더가 비었거나 깨져도 앱이 재생할 수 있게 임시 그림을 그린다.
        logger.exception("%s 기본 그림 읽기 실패, 임시 그림 사용", pipelineInput.id)
        return placeholder.drawFrames(pipelineInput.category, FRAME_COUNT)


def _storeFrames(
    framesDir: Path,
    pipelineInput: PipelineInput,
    source: Source,
    articleFolder: str,
    frames: list[Image.Image],
) -> str:
    """사진·AI 경로가 만든 프레임을 저장하고 폴더 이름을 돌려준다."""
    if source == "ai":
        # 같은 사물은 저장해 둔 그림을 다시 쓰므로(ai_image.py) 카테고리 색까지 같으면 프레임도 같다
        sharedName = "_".join([*_objectName(pipelineInput).split(), pipelineInput.category])
        return _shareFrames(framesDir, f"{LIBRARY_FOLDER}/{sharedName}", frames)
    # 사진은 사물이 같아도 기사마다 달라서 같이 쓰지 않는다
    frameDir = framesDir / articleFolder
    _saveNewFolder(frameDir, [_toFrameFormat(frame) for frame in frames])
    metaText = _makeMeta(pipelineInput, articleFolder).model_dump_json(indent=2) + "\n"
    try:
        (frameDir / "meta.json").write_text(metaText, encoding="utf-8")
    except OSError:
        # 사람이 폴더를 열어 볼 때 쓰는 파일이다. 못 써도 다 그린 프레임은 그대로 쓴다
        logger.warning("meta.json 저장 실패: %s", frameDir, exc_info=True)
    return articleFolder


def _shareDefaultFrames(framesDir: Path, pipelineInput: PipelineInput) -> str:
    """카테고리 기본 그림이 든 공용 폴더 이름. 예: library/default_life. 예외를 내지 않는다."""
    baseName = f"{LIBRARY_FOLDER}/default_{pipelineInput.category}"
    try:
        return _shareFrames(framesDir, baseName, _loadDefaultFrames(pipelineInput))
    except Exception:
        # 주의: 디스크에 쓸 수 없는 경우다. 처음 만든 폴더(번호 없음)가 온전하면 예전 기본 그림이라도 나가고,
        # 아니면 이 경로에 프레임 6장이 없다. C가 더 할 수 있는 일이 없어서 경로만 돌려준다.
        logger.exception("%s 공용 기본 그림 폴더 준비 실패: %s", pipelineInput.id, baseName)
        return baseName


def _shareFrames(framesDir: Path, baseName: str, frames: list[Image.Image]) -> str:
    """frames와 같은 그림이 든 공용 폴더 이름. 없으면 새로 만든다: {baseName}, 그다음 {baseName}_2 …

    주의: 그림이 바뀌어도 있던 폴더는 고치지 않는다. 다른 기사가 가리키고 있고, 앱도 받은 그림을 폴더
    이름으로 저장해 두어서 이름이 같으면 예전 그림이 계속 나온다.
    """
    frames = [_toFrameFormat(frame) for frame in frames]
    for folderName in _numberedNames(baseName):
        folderDir = framesDir / folderName
        if _hasSameFrames(folderDir, frames):
            return folderName
        if not folderDir.exists():
            _saveNewFolder(folderDir, frames)
            return folderName
    raise RuntimeError(f"새 공용 폴더를 만들 수 없음: {baseName}")


def _hasSameFrames(folderDir: Path, frames: list[Image.Image]) -> bool:
    """folderDir의 6장이 frames와 픽셀까지 같은지. 빠졌거나 깨진 장이 있으면 False."""
    try:
        for fileName, frame in zip(FRAME_NAMES, frames, strict=True):
            # 주의: 끝이 조금 잘린 PNG도 픽셀은 다 읽힌다. 서버와 앱은 거절하므로 파일이 온전한지 먼저 본다
            with Image.open(folderDir / fileName) as saved:
                saved.verify()
            with Image.open(folderDir / fileName) as saved:
                if saved.mode != frame.mode or saved.tobytes() != frame.tobytes():
                    return False
    except Exception:
        # Pillow는 깨진 파일 종류에 따라 OSError 말고도 여러 예외를 낸다. 어느 쪽이든 다시 쓸 수 없다
        return False
    return True


def _saveNewFolder(folderDir: Path, frames: list[Image.Image]) -> None:
    """새 폴더를 만들어 규격에 맞춘 frames를 frame_00.png … 로 쓴다. 이미 있는 폴더이거나 장수가 다르면 예외."""
    folderDir.mkdir(parents=True)
    try:
        for fileName, frame in zip(FRAME_NAMES, frames, strict=True):
            frame.save(folderDir / fileName)
    except Exception:
        # 방금 만들어서 아직 아무도 가리키지 않는 폴더라 지워도 된다
        shutil.rmtree(folderDir, ignore_errors=True)
        raise


def _toFrameFormat(frame: Image.Image) -> Image.Image:
    """프레임 규격(256px RGBA)으로 맞춘다."""
    return frame.convert("RGBA").resize((FRAME_SIZE_PX, FRAME_SIZE_PX))


def _makeMeta(pipelineInput: PipelineInput, folderName: str) -> FrameMeta:
    """돌려줄 결과. category는 받은 값 그대로 둔다."""
    return FrameMeta(
        id=pipelineInput.id,
        category=pipelineInput.category,
        frame_dir=FRAMES_PREFIX + folderName,
    )


def _markSaveFailed(record: Record) -> None:
    """사진·AI로 만든 프레임을 저장하지 못했을 때 기록을 기본 그림으로 고친다."""
    if record.source == "photo":
        record.photo_error = "internal"
    elif record.source == "ai":
        record.ai_error = "internal"
    record.source = "default"


def _newArticleFolder(framesDir: Path, debugDir: Path, articleId: str) -> str:
    """이 기사가 처음 쓰는 폴더 이름: {id}, 그다음 {id}_2, {id}_3 … 프레임과 중간 결과에 같이 쓴다.

    프레임 폴더는 사진 그림이 나왔을 때만 생긴다. 그래서 중간 결과 폴더까지 봐야 앞의 기록과 섞이지 않는다.
    """
    for folderName in _numberedNames(articleId):
        if not (framesDir / folderName).exists() and not (debugDir / folderName).exists():
            return folderName
    raise RuntimeError(f"새 프레임 폴더를 만들 수 없음: {articleId}")


def _numberedNames(baseName: str) -> Iterator[str]:
    """baseName, baseName_2, baseName_3 …"""
    yield baseName
    for number in range(2, MAX_FOLDER_NUMBER + 1):
        yield f"{baseName}_{number}"


def main() -> None:
    """입력 JSON의 기사마다 generate()를 돌리고 결과를 한 줄씩 보여준다."""
    from dotenv import load_dotenv

    load_dotenv()  # Claude 키. 서버로 돌릴 때는 server/api.py가 읽는다
    parser = argparse.ArgumentParser(description="기사 입력으로 플립북 프레임 만들기")
    parser.add_argument("--input", required=True, help="PipelineInput JSON 파일 (한 건 또는 목록)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    rows = json.loads(Path(args.input).read_text(encoding="utf-8"))
    for row in rows if isinstance(rows, list) else [rows]:
        meta = generate(PipelineInput.model_validate(row))
        print(f"{meta.id}  {meta.category:<13} → {meta.frame_dir}")


if __name__ == "__main__":
    main()
