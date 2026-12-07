"""카테고리 기본 그림 10세트 만들기: assets/default_photos/{category}.jpg → assets/defaults/{category}/

기사 사진과 똑같이 generate()로 만들어서 선·색·움직임이 기사 그림과 같다. 사진 출처는 assets/SOURCES.md.
사진이나 style.json, pipeline.json을 바꾸면 다시 돌린다. 사진을 고른 기준은 docs/default_frames.md.
실행: python -m image_pipeline.make_defaults
"""

import json
import shutil
import sys
import tempfile
from pathlib import Path

from image_pipeline.config import ASSETS_DIR
from image_pipeline.generator import generate
from shared.config import ROOT
from shared.schemas import CATEGORIES, PipelineInput
from shared.schemas.frames import FRAMES_PREFIX

PHOTOS_DIR = ASSETS_DIR / "default_photos"
DEFAULTS_DIR = ASSETS_DIR / "defaults"


def makeDefault(category: str) -> str | None:
    """category의 대표 사진으로 기본 그림 6장을 만든다. 실패하면 있던 그림은 그대로 두고 이유를 돌려준다."""
    photoPath = PHOTOS_DIR / f"{category}.jpg"
    pipelineInput = PipelineInput(
        id="0" * 16, category=category, image_url=photoPath.relative_to(ROOT).as_posix()
    )
    with tempfile.TemporaryDirectory() as tempName:
        tempDir = Path(tempName)
        meta = generate(pipelineInput, framesDir=tempDir / "frames", debugDir=tempDir / "debug")
        recordPath = tempDir / "debug" / meta.id / "result.json"
        record = json.loads(recordPath.read_text(encoding="utf-8"))
        # 주의: 사진이 실패하면 generate()는 지금 있는 기본 그림을 돌려준다. 그것을 다시 저장하면 실패를 놓친다
        if record["source"] != "photo":
            return record["photo_error"]
        frameDir = tempDir / "frames" / meta.frame_dir.removeprefix(FRAMES_PREFIX)
        categoryDir = DEFAULTS_DIR / category
        categoryDir.mkdir(parents=True, exist_ok=True)
        for fileName in meta.frameNames():
            shutil.copyfile(frameDir / fileName, categoryDir / fileName)
    return None


def main() -> None:
    """카테고리 10개를 모두 만든다. 하나라도 실패하면 종료 코드 1."""
    errors = {category: makeDefault(category) for category in CATEGORIES}
    for category, error in errors.items():
        print(f"{category}: {f'실패({error}), 있던 그림 그대로' if error else '만듦'}")
    if any(errors.values()):
        sys.exit(1)


if __name__ == "__main__":
    main()
