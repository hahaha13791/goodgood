"""실제 기사 사진 판정 세트로 품질 검사가 판정과 얼마나 맞는지 본다. docs/quality_check.md의 표를 다시 만들 때 쓴다.

판정 세트(docs/quality_sets/*.json)의 사진을 내려받아 generate()와 같은 순서(받기 → 확인 → 보정 →
배경 제거 → 정리)로 배경을 지우고 품질 점수를 매긴다. 사진은 저장하지 않는다.
판정이 좋음(good)인데 통과했거나 나쁨(bad)인데 미달이면 맞은 것으로 센다. 애매(meh)는 틀린 것으로 센다.
정리 단계에서 배경을 거의 못 지운 사진(low_quality)은 generate()처럼 기준값과 상관없이 미달로 센다.
판정이 비어 있는 사진(품질 검사 전에 기본 그림이 되는 사진)은 세지 않는다.

실행: python -m image_pipeline.check_quality docs/quality_sets/check_1203.json
인터넷과 rembg 모델 파일이 필요하다. 한 장에 1~3초.
"""

import argparse
import json
import logging
import sys
from pathlib import Path

from image_pipeline.config import loadPipelineConfig
from image_pipeline.context import StageError
from image_pipeline.processors import cutout, fetch, quality
from shared.config import ROOT

LABELS = ("good", "meh", "bad")
# 판정 세트 한 줄에 꼭 있어야 하는 키
ROW_KEYS = ("category", "url", "image_url", "label", "note")
# 저장소에 둔 판정 세트(사진 주소와 판정만, 사진은 넣지 않는다)
SETS_DIR = ROOT / "docs" / "quality_sets"


def checkSet(setPath: Path) -> tuple[int, int, int]:
    """판정 세트 하나를 돌려 사진마다 한 줄씩 출력하고 (센 장수, 맞은 장수, 확인 못 한 장수)를 돌려준다.

    세트 모양이 틀리면(목록이 아님, 키가 빠짐, 판정 값 오타) 사진을 받기 전에 ValueError.
    모델 파일이 없는 등 이 PC 문제(StageError internal)는 모든 사진이 같은 이유로 빠지므로 바로 멈춘다.
    """
    config = loadPipelineConfig()
    rows = json.loads(setPath.read_text(encoding="utf-8"))
    _checkRows(setPath.name, rows)
    counted = agreed = unchecked = 0
    for index, row in enumerate(rows):
        if row["label"] is None:
            continue
        try:
            signals = _measure(row["image_url"], config)
        except StageError as error:
            if error.reason == "internal":
                raise
            # 사진이 지워졌거나 바뀌었거나 인터넷이 끊긴 경우. 판정과 비교할 수 없어서 세지 않는다
            unchecked += 1
            print(f"{index:3d} {row['label']:4s} 확인 못 함({error.reason}) {row['note']}")
            continue
        if signals is None:
            # 점수를 매기기 전에 미달로 끝난 사진. 0점으로 바꿔 비교하면 min_quality가 0일 때 통과가 된다
            isPassed, scoreText, detail = False, "점수 없음", "배경을 거의 못 지움"
        else:
            score = quality.scoreSignals(signals)
            isPassed = score >= config["min_quality"]
            # result.json의 quality와 같이 셋째 자리까지 쓴다(둘째 자리로 다시 반올림하면 기록과 달라짐)
            scoreText = f"{score:.3f}"
            detail = (
                f"넓음 {signals.wideRatio:.2f} 조각 {signals.mainPieceRatio:.2f} "
                f"위 {signals.topTouchRatio:.2f} 반투명 {signals.softRatio:.2f}"
            )
        isAgreed = (row["label"] == "good" and isPassed) or (row["label"] == "bad" and not isPassed)
        counted += 1
        agreed += isAgreed
        print(
            f"{index:3d} {row['label']:4s} {scoreText} {'통과' if isPassed else '미달'} {detail} "
            f"{'' if isAgreed else '(다름) '}{row['note']}"
        )
    print(f"{setPath.name}: {counted}장 중 {agreed}장 일치 (애매는 틀린 것으로 셈)")
    if unchecked:
        print(f"{setPath.name}: 확인 못 한 사진 {unchecked}장은 세지 않았음")
    return counted, agreed, unchecked


def _checkRows(setName: str, rows) -> None:
    """판정 세트 모양을 사진을 받기 전에 확인한다. 틀리면 ValueError."""
    if not isinstance(rows, list):
        raise ValueError(f"{setName}: 판정 세트는 목록이어야 함")
    for index, row in enumerate(rows):
        missingKeys = [key for key in ROW_KEYS if not isinstance(row, dict) or key not in row]
        if missingKeys:
            raise ValueError(f"{setName} {index}번 줄에 없는 키: {', '.join(missingKeys)}")
        if row["label"] is not None and row["label"] not in LABELS:
            raise ValueError(f"{setName} {index}번 판정 값이 잘못됨: {row['label']!r}")


def _measure(imageUrl: str, config: dict) -> quality.CutoutSignals | None:
    """generate()의 사진 경로와 같은 순서로 배경을 지우고 품질 신호를 잰다.

    정리 단계에서 배경을 거의 못 지웠으면(low_quality) generate()처럼 미달이라 None.
    """
    photo = fetch.fetchPhoto(imageUrl, config["photo_timeout_sec"])
    fetch.checkPhoto(photo)
    cutImage = cutout.removeBackground(fetch.preparePhoto(photo))
    try:
        cutout.cleanCutout(cutImage)
    except StageError as error:
        if error.reason == "low_quality":
            return None
        raise
    return quality.measureCutout(cutImage)


def main() -> None:
    """명령줄에서 받은 판정 세트를 차례로 돌린다. 확인 못 한 사진이 있으면 종료 코드 1."""
    parser = argparse.ArgumentParser(description="실제 기사 사진 판정 세트로 품질 검사 확인")
    parser.add_argument("sets", nargs="+", type=Path, help="판정 세트 JSON 파일")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)
    totalUnchecked = sum(checkSet(setPath)[2] for setPath in args.sets)
    if totalUnchecked:
        sys.exit(1)


if __name__ == "__main__":
    main()
