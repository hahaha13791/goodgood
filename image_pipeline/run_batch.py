"""여러 기사를 한 번에 generate()로 돌리고 리포트를 만든다. 발표에 쓸 그림 비율과 평균 시간이 여기서 나온다.

서버가 쓰는 generated/frames/와 섞이지 않게 generated/batch/{시작 시각}/에 따로 모은다.
- report.md: 그림 비율, 시간, 실패 이유, 기사별 결과
- run.log: 처리 로그. 단계마다 왜 실패했는지 남는다
- frames/, debug/{순번}/: 프레임과 중간 결과
한 건이 잘못돼도 나머지는 계속 돌고, 오류가 하나라도 있으면 종료 코드 1로 끝난다.

실행: python -m image_pipeline.run_batch shared/mock/pipeline_inputs.json
Claude는 --call-ai를 붙일 때만 새로 부른다(요금이 나온다). 붙이지 않으면 전에 저장해 둔 그림만 쓴다.
"""

import argparse
import json
import logging
import os
import sys
import time
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from PIL import Image
from pydantic import ValidationError

from image_pipeline.context import StageError
from image_pipeline.generator import generate
from image_pipeline.processors import ai_image, cutout
from image_pipeline.record import Record
from shared.config import ROOT
from shared.schemas import FRAME_SIZE_PX, GENERATE_TIMEOUT_SEC, PipelineInput
from shared.schemas.frames import FRAMES_PREFIX

logger = logging.getLogger(__name__)

BATCH_DIR = ROOT / "generated" / "batch"
# 그림 종류(Record.source)마다 리포트에 쓰는 이름과 목표(#48)
SOURCE_ROWS = (
    ("photo", "기사 사진", "60% 이상"),
    ("ai", "Claude 그림", ""),
    ("default", "기본 그림", "10% 이하"),
)


@dataclass
class BatchResult:
    """기사 한 건의 결과. 입력이 틀려 돌리지 못했으면 error만 있다."""

    id: str = "-"
    category: str = "-"
    objectName: str = ""
    record: Record | None = None
    hasFrames: bool = False
    elapsedSec: float | None = None
    # 대체 그림으로 넘어간 것은 정상이다. 약속을 어겼거나, 코드·PC·Claude 키 문제일 때만 적는다
    error: str | None = None


def runBatch(rows: list, outDir: Path) -> list[BatchResult]:
    """rows의 기사를 차례로 돌린다. 한 건이 잘못돼도 멈추지 않는다."""
    results = []
    for number, row in enumerate(rows, start=1):
        result = _runOne(row, outDir / "frames", outDir / "debug" / f"{number:03d}")
        results.append(result)
        logger.info(
            "[%d/%d] %s %s %s",
            number,
            len(rows),
            result.id,
            result.record.source if result.record else "-",
            f"오류({result.error})" if result.error else f"{result.elapsedSec:.1f}초",
        )
    return results


def _runOne(row, framesDir: Path, debugDir: Path) -> BatchResult:
    """기사 한 건을 돌리고 결과를 확인한다. debugDir은 이 기사만 쓴다."""
    try:
        pipelineInput = PipelineInput.model_validate(row)
    except ValidationError as error:
        logger.warning("입력 오류: %s", error)
        places = {".".join(map(str, detail["loc"])) or "전체" for detail in error.errors()}
        return BatchResult(error=f"입력 오류: {', '.join(sorted(places))}")

    objectNames = [pipelineInput.object_en, *pipelineInput.object_candidates]
    result = BatchResult(
        pipelineInput.id, pipelineInput.category, next(filter(None, objectNames), "")
    )
    startTime = time.monotonic()
    try:
        meta = generate(pipelineInput, framesDir=framesDir, debugDir=debugDir)
    except Exception as error:
        logger.exception("%s generate()가 예외를 냄", pipelineInput.id)
        result.error = f"예외: {type(error).__name__}"
        return result
    finally:
        result.elapsedSec = time.monotonic() - startTime
    frameDir = framesDir / meta.frame_dir.removeprefix(FRAMES_PREFIX)
    badNames = [name for name in meta.frameNames() if not _isFrame(frameDir / name)]
    result.hasFrames = not badNames
    result.record = _readRecord(debugDir)
    if badNames:
        result.error = f"프레임을 쓸 수 없음: {', '.join(badNames)}"
    else:
        result.error = _findError(result)
    return result


def _readRecord(debugDir: Path) -> Record | None:
    """이 기사의 result.json. 없거나 깨졌으면 None."""
    try:
        recordPath = next(debugDir.glob("*/result.json"))
        return Record(**json.loads(recordPath.read_text(encoding="utf-8")))
    except (StopIteration, OSError, ValueError, TypeError):
        return None


def _findError(result: BatchResult) -> str | None:
    """프레임은 나왔지만 정상 결과로 볼 수 없는 이유. 문제가 없으면 None."""
    if result.elapsedSec > GENERATE_TIMEOUT_SEC:
        return f"{GENERATE_TIMEOUT_SEC}초를 넘김"
    if result.record is None:
        return "기록 없음"
    if "internal" in (result.record.photo_error, result.record.ai_error):
        return "internal"
    if result.record.ai_error == "no_image" and result.objectName and os.getenv(ai_image.KEY_NAME):
        # 주의: 키가 틀렸거나 충전한 돈을 다 써도 no_image다. 정상으로 세면 기본 그림만 잔뜩 나온
        # 실행이 오류 0건으로 끝난다. 정확한 이유는 run.log에 있다
        return "Claude 그림을 못 받음"
    return None


def _isFrame(path: Path) -> bool:
    """끝까지 온전한 규격 크기의 투명 PNG인지."""
    try:
        with Image.open(path) as image:
            image.verify()
        with Image.open(path) as image:  # verify() 뒤에는 픽셀을 읽을 수 없어 다시 연다
            image.load()
            return image.mode == "RGBA" and image.size == (FRAME_SIZE_PX, FRAME_SIZE_PX)
    except Exception:
        # Pillow는 깨진 파일 종류에 따라 OSError 말고도 여러 예외를 낸다
        return False


def makeReport(results: list[BatchResult]) -> str:
    """결과를 마크다운 리포트로. 비율은 그림이 나온 기사만 놓고 센다."""
    records = [result.record for result in results if result.record and result.hasFrames]
    errorCount = sum(bool(result.error) for result in results)
    lines = [
        f"기사 {len(results)}건 중 {len(records)}건에 그림이 나옴, 오류 {errorCount}건",
        "",
    ]

    sourceCounts = Counter(record.source for record in records)
    lines += ["| 그림 | 건수 | 비율 | 목표 |", "|---|---|---|---|"]
    for source, label, goal in SOURCE_ROWS:
        count = sourceCounts[source]
        ratio = f"{count / len(records):.1%}" if records else "-"
        lines.append(f"| {label} | {count} | {ratio} |{f' {goal} ' if goal else ' '}|")

    times = [result.elapsedSec for result in results if result.elapsedSec is not None]
    if times:
        averageSec = sum(times) / len(times)
        lines += [
            "",
            f"한 건에 평균 {averageSec:.1f}초, 가장 오래 걸린 기사는 {max(times):.1f}초",
        ]

    photoErrors = Counter(record.photo_error for record in records if record.photo_error)
    aiErrors = Counter(record.ai_error for record in records if record.ai_error)
    if photoErrors:
        lines += ["", "## 다음 그림으로 넘어간 이유", ""]
        lines += ["| 이유 | 기사 사진 | Claude 그림 |", "|---|---|---|"]
        for reason in sorted(photoErrors | aiErrors):
            lines.append(f"| {reason} | {photoErrors[reason]} | {aiErrors[reason]} |")

    lines += ["", "## 기사별 결과", ""]
    lines += ["| 번호 | id | 카테고리 | 사물 | 그림 | 사진 실패 | Claude 실패 | 품질 | 초 | 오류 |"]
    lines += ["|---|---|---|---|---|---|---|---|---|---|"]
    for number, result in enumerate(results, start=1):
        record = result.record
        cells = [
            number,
            result.id,
            result.category,
            result.objectName,
            record and record.source,
            record and record.photo_error,
            record and record.ai_error,
            record and record.quality,
            None if result.elapsedSec is None else f"{result.elapsedSec:.1f}",
            result.error,
        ]
        texts = ["" if cell is None else str(cell) for cell in cells]
        lines.append(f"| {' | '.join(texts)} |")
    return "\n".join(lines) + "\n"


def _readRows(paths: list[Path]) -> list:
    """입력 파일들의 기사를 한 목록으로. 읽을 수 없거나 한 건도 없으면 ValueError."""
    rows = []
    for path in paths:
        try:
            content = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise ValueError(f"읽을 수 없는 입력 파일: {path} ({error})") from error
        rows += content if isinstance(content, list) else [content]
    if not rows:
        raise ValueError("입력 파일에 기사가 없음")
    return rows


def _prepare(callAi: bool) -> None:
    """기사를 돌리기 전에 모델과 키를 확인하고 미리 불러온다. 쓸 수 없으면 StageError나 ImportError.

    모델이 없으면 사진이 모두 실패해 Claude로 넘어가므로, 요금이 나오기 전에 여기서 멈춘다.
    처음 불러오는 몇 초가 첫 기사의 시간에 섞이지 않게 하는 일도 한다.
    """
    cutout.getSession()
    if not callAi:
        os.environ.pop(ai_image.KEY_NAME, None)
        return
    load_dotenv()
    if not ai_image.KEY_PATTERN.fullmatch(os.getenv(ai_image.KEY_NAME, "").strip()):
        raise StageError("no_image", f"쓸 수 있는 {ai_image.KEY_NAME}가 없음 (.env 확인)")
    import anthropic  # noqa: F401


def main() -> None:
    """입력 파일의 기사를 모두 돌리고 리포트 경로를 보여 준다. 오류가 있으면 종료 코드 1."""
    parser = argparse.ArgumentParser(description="여러 기사를 한 번에 돌리고 리포트 만들기")
    parser.add_argument("inputs", nargs="+", type=Path, help="PipelineInput JSON (한 건 또는 목록)")
    parser.add_argument("--call-ai", action="store_true", help="Claude를 새로 부름 (요금이 나옴)")
    args = parser.parse_args()
    try:
        rows = _readRows(args.inputs)
    except ValueError as error:
        parser.exit(1, f"{error}\n")
    try:
        _prepare(args.call_ai)
    except (StageError, ImportError) as error:
        parser.exit(1, f"{error}\n")
    savedDrawings = set(ai_image.SAVE_DIR.glob("*.svg"))

    startTime = datetime.now()
    outDir = BATCH_DIR / startTime.strftime("%Y%m%d_%H%M%S")
    outDir.mkdir(parents=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[
            logging.StreamHandler(),
            logging.FileHandler(outDir / "run.log", encoding="utf-8"),
        ],
        force=True,
    )
    results = runBatch(rows, outDir)
    newCount = len(set(ai_image.SAVE_DIR.glob("*.svg")) - savedDrawings)
    header = [
        "# 실행 리포트",
        "",
        f"- 시작: {startTime:%Y-%m-%d %H:%M}",
        f"- 입력: {', '.join(path.name for path in args.inputs)}",
        # 새로 그리면 한 장에 몇 초씩 더 걸린다. 평균 시간을 비교할 때 같이 본다
        f"- Claude: {f'새로 그린 사물 {newCount}가지' if args.call_ai else '새로 부르지 않음'}",
        "",
    ]
    reportPath = outDir / "report.md"
    reportPath.write_text("\n".join(header) + "\n" + makeReport(results), encoding="utf-8")
    print(reportPath)
    if any(result.error for result in results):
        sys.exit(1)


if __name__ == "__main__":
    main()
