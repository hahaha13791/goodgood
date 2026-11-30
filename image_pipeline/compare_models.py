"""배경 제거 모델 비교. docs/rembg_model_comparison.md의 표를 다시 만들 때 쓴다.

목업 사진 6장을 파이프라인과 같은 순서(받기 → 보정 → 배경 제거 → 정리)로 모델마다 돌려
걸린 시간, 남은 대상 비율, 반투명 비율을 표로 보여 주고, 결과 그림을 저장한다.
이 PC에 받아 둔 모델만 돈다 (python -m image_pipeline.download_models 참고).

실행: python -m image_pipeline.compare_models --models isnet-general-use u2net
결과 그림: generated/debug/model_comparison/
"""

import argparse
import time

import numpy as np
from PIL import Image

from image_pipeline.config import loadPipelineConfig
from image_pipeline.context import StageError
from image_pipeline.processors import cutout, fetch
from image_pipeline.record import DEBUG_DIR

SAMPLE_PHOTOS = ["snowman", "person_speech", "tower", "soccer_ball", "smartphone", "bar_chart"]
DEFAULT_MODELS = ["isnet-general-use", "u2net"]
# 반투명으로 보는 투명도 범위의 위쪽 끝 (아래쪽 끝은 pipeline.json의 cutout_alpha_threshold)
SEMI_ALPHA_MAX = 200
TILE_PX = 160
TILE_BACKGROUND = (90, 140, 90)  # 투명한 부분이 보이게 까는 초록 바탕
PHOTO_TIMEOUT_SEC = 10


def compareModel(modelName: str, photos: dict[str, Image.Image]) -> tuple[list[str], Image.Image]:
    """모델 하나로 사진들을 돌려 표의 줄들과 결과 그림 한 줄을 돌려준다."""
    from rembg import new_session, remove

    alphaThreshold = loadPipelineConfig()["cutout_alpha_threshold"]
    startTime = time.monotonic()
    session = new_session(modelName)
    loadSec = time.monotonic() - startTime
    rows = [f"| {modelName} | 모델 읽기 | {loadSec:.1f}초 | | |"]
    sheet = Image.new("RGB", (TILE_PX * len(photos), TILE_PX), TILE_BACKGROUND)
    for index, (photoName, photo) in enumerate(photos.items()):
        startTime = time.monotonic()
        mask = remove(photo, session=session, only_mask=True)
        elapsedSec = time.monotonic() - startTime
        alpha = np.asarray(mask.convert("L"))
        keptPixels = alpha >= alphaThreshold
        semiRatio = float((keptPixels & (alpha < SEMI_ALPHA_MAX)).sum()) / max(keptPixels.sum(), 1)
        cutImage = photo.copy()
        cutImage.putalpha(mask.convert("L"))
        try:
            cleaned = cutout.cleanCutout(cutImage)
        except StageError as error:
            rows.append(f"| {modelName} | {photoName} | {elapsedSec:.2f}초 | {error.reason} | |")
            continue
        keptRatio = float((np.asarray(cleaned.getchannel("A")) == 255).sum()) / alpha.size
        rows.append(
            f"| {modelName} | {photoName} | {elapsedSec:.2f}초 | {keptRatio:.1%} | {semiRatio:.1%} |"
        )
        tile = cleaned.resize((TILE_PX - 10, TILE_PX - 10))
        sheet.paste(tile, (index * TILE_PX + 5, 5), tile)
    return rows, sheet


def main() -> None:
    """받아 둔 모델들을 목업 사진으로 비교해 표를 보여 주고 결과 그림을 저장한다."""
    parser = argparse.ArgumentParser(description="rembg 배경 제거 모델 비교")
    parser.add_argument("--models", nargs="+", default=DEFAULT_MODELS, help="비교할 모델 이름들")
    args = parser.parse_args()

    from rembg import sessions

    available = {sessionClass.name(): sessionClass for sessionClass in sessions.sessions_class}
    photos = {
        name: fetch.preparePhoto(
            fetch.fetchPhoto(f"shared/mock/photos/{name}.jpg", PHOTO_TIMEOUT_SEC)
        )
        for name in SAMPLE_PHOTOS
    }
    outDir = DEBUG_DIR / "model_comparison"
    outDir.mkdir(parents=True, exist_ok=True)

    print("| 모델 | 사진 | 시간 | 남은 대상 | 반투명 |")
    print("|---|---|---|---|---|")
    for modelName in args.models:
        sessionClass = available.get(modelName)
        if sessionClass is None or sessionClass.resolve_existing(f"{modelName}.onnx") is None:
            print(f"| {modelName} | (이 PC에 모델 파일이 없어 건너뜀) | | | |")
            continue
        rows, sheet = compareModel(modelName, photos)
        print("\n".join(rows))
        sheet.save(outDir / f"{modelName}.png")
    print(f"\n결과 그림: {outDir}")


if __name__ == "__main__":
    main()
