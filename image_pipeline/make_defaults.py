"""카테고리 기본 그림 10세트 만들기 → assets/defaults/{category}/frame_NN.png

지금은 임시 그림(동그라미)으로 만든다. 사진 파이프라인이 되면 대표 사진으로 다시 만든다.
실행: python -m image_pipeline.make_defaults
"""

from image_pipeline.config import ASSETS_DIR
from image_pipeline.processors import placeholder
from shared.schemas import CATEGORIES, FRAME_COUNT


def main() -> None:
    """카테고리마다 기본 그림 프레임을 그려 저장한다."""
    frameCount = FRAME_COUNT
    for category in CATEGORIES:
        categoryDir = ASSETS_DIR / "defaults" / category
        categoryDir.mkdir(parents=True, exist_ok=True)
        for index, frame in enumerate(placeholder.drawFrames(category, frameCount)):
            frame.save(categoryDir / f"frame_{index:02d}.png")
        print(f"{category}: {frameCount}장")


if __name__ == "__main__":
    main()
