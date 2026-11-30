"""generate(입력) → FrameMeta. 파이프라인 단계를 차례로 실행한다.

대체 순서: 기사 사진 → (사진 실패 시) 이미지 생성 AI 사진 → 카테고리 기본 그림.
어떤 입력이 와도 예외를 밖으로 내지 않고, frame_dir에 frame_00.png~frame_05.png를 둔다.
어느 경로로 나왔는지·실패 이유는 FrameMeta가 아니라 C 내부 기록(record.py)에만 남긴다.

실행: python -m image_pipeline.generator --input shared/mock/pipeline_inputs.json
"""

import argparse
import json
import logging
import time
from pathlib import Path

from PIL import Image

from image_pipeline.config import ASSETS_DIR
from image_pipeline.processors import ai_image, placeholder
from image_pipeline.record import DEBUG_DIR, FailReason, Record, Source, writeRecord
from shared.config import FRAMES_DIR
from shared.schemas import FRAME_COUNT, FRAME_SIZE_PX, FrameMeta, PipelineInput
from shared.schemas.frames import FRAMES_PREFIX

logger = logging.getLogger(__name__)


class StageError(Exception):
    """단계가 실패했을 때. reason은 내부 기록에 남길 실패 이유."""

    def __init__(self, reason: FailReason, detail: str = "") -> None:
        super().__init__(detail or reason)
        self.reason = reason


def generate(
    pipelineInput: PipelineInput, framesDir: Path = FRAMES_DIR, debugDir: Path = DEBUG_DIR
) -> FrameMeta:
    """기사 한 건의 플립북 프레임을 만들고 결과를 돌려준다. 예외를 내지 않는다."""
    startTime = time.monotonic()
    record = Record(id=pipelineInput.id, source="default")

    frames = _tryPath("photo", _makeFromPhoto, pipelineInput, record)
    if frames is None:
        frames = _tryPath("ai", _makeFromAi, pipelineInput, record)
    if frames is None:
        frames = _loadDefaultFrames(pipelineInput)

    meta = _save(pipelineInput, framesDir, frames)
    record.elapsed_sec = round(time.monotonic() - startTime, 2)
    writeRecord(record, Path(meta.frame_dir).name, debugDir)
    return meta


def _tryPath(source: Source, makeFrames, pipelineInput: PipelineInput, record: Record):
    """사진·AI 경로 하나를 시도한다. 실패하면 이유를 기록하고 None."""
    try:
        frames = makeFrames(pipelineInput)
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


def _makeFromPhoto(pipelineInput: PipelineInput) -> list[Image.Image]:
    """사진 → 배경 제거 → 선 → SVG → 스타일 → 프레임 → PNG. 아직 단계가 없다."""
    if not pipelineInput.image_url:
        raise StageError("no_image", "image_url 없음")
    # 주의: 배경 제거부터 렌더링까지의 단계는 아직 없다. P6에서 여기에 연결한다.
    raise StageError("internal", "사진 파이프라인 단계가 아직 없음")


def _makeFromAi(pipelineInput: PipelineInput) -> list[Image.Image]:
    """AI가 만든 사진을 기사 사진과 같은 파이프라인에 넣는다. 아직 단계가 없다."""
    objectName = pipelineInput.object_en or next(iter(pipelineInput.object_candidates), "")
    if not objectName:
        raise StageError("no_image", "그릴 사물 이름 없음")
    image = ai_image.generateImage(objectName)
    if image is None:
        raise StageError("no_image", "이미지 생성 AI 사용 안 함")
    # 주의: AI 사진을 넣을 단계는 아직 없다. P9에서 여기에 연결한다.
    raise StageError("internal", "AI 사진을 넣을 파이프라인 단계가 아직 없음")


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


def _save(pipelineInput: PipelineInput, framesDir: Path, frames: list[Image.Image]) -> FrameMeta:
    """프레임 6장과 meta.json을 쓰고 FrameMeta를 돌려준다."""
    folderName, frameDir = _newFrameDir(framesDir, pipelineInput.id)
    meta = FrameMeta(
        id=pipelineInput.id,
        category=pipelineInput.category,  # 받은 값 그대로
        frame_dir=FRAMES_PREFIX + folderName,
    )
    for fileName, frame in zip(meta.frameNames(), frames, strict=True):
        frame.convert("RGBA").resize((FRAME_SIZE_PX, FRAME_SIZE_PX)).save(frameDir / fileName)
    (frameDir / "meta.json").write_text(meta.model_dump_json(indent=2) + "\n", encoding="utf-8")
    return meta


def _newFrameDir(framesDir: Path, articleId: str) -> tuple[str, Path]:
    """아직 없는 새 폴더를 만든다: {id}, 그다음 {id}_2, {id}_3 …

    한 번 만든 폴더는 다른 기사가 가리키고 있을 수 있어서 고치거나 지우지 않는다.
    """
    framesDir.mkdir(parents=True, exist_ok=True)
    for number in range(1, 1000):
        folderName = articleId if number == 1 else f"{articleId}_{number}"
        frameDir = framesDir / folderName
        try:
            frameDir.mkdir()
        except FileExistsError:
            continue
        return folderName, frameDir
    raise RuntimeError(f"새 프레임 폴더를 만들 수 없음: {articleId}")


def main() -> None:
    """입력 JSON의 기사마다 generate()를 돌리고 결과를 한 줄씩 보여준다."""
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
