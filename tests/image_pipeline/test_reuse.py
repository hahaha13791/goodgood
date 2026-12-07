"""기본 그림과 AI 그림은 공용 폴더를 여러 기사가 같이 가리키고, 한 번 만든 폴더는 바뀌지 않는지 확인한다."""

import json
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from image_pipeline import generate
from image_pipeline.context import StageError
from image_pipeline.processors import ai_image
from shared.schemas import CATEGORIES, FRAME_COUNT, PipelineInput

FIRST_ID = "1" * 16
SECOND_ID = "2" * 16
SNOWMAN_PHOTO = "shared/mock/photos/snowman.jpg"


def runGenerate(tmp_path: Path, articleId: str, category: str = "tech", **values) -> str:
    """generate()를 돌려 프레임 폴더 이름(generated/frames/ 아래)을 돌려준다. 6장이 있는지도 본다."""
    meta = generate(
        PipelineInput(id=articleId, category=category, **values),
        framesDir=tmp_path / "frames",
        debugDir=tmp_path / "debug",
    )
    assert (meta.id, meta.category) == (articleId, category)
    folderName = meta.frame_dir.removeprefix("generated/frames/")
    frameDir = tmp_path / "frames" / folderName
    assert sorted(path.name for path in frameDir.glob("frame_*.png")) == meta.frameNames()
    return folderName


def readRecord(tmp_path: Path, debugName: str) -> dict:
    return json.loads((tmp_path / "debug" / debugName / "result.json").read_text(encoding="utf-8"))


def snapshot(folderDir: Path) -> dict:
    """폴더 안 파일들의 내용과 고친 시각. 앞뒤를 비교해 폴더가 그대로인지 본다."""
    return {
        path.name: (path.stat().st_mtime_ns, path.read_bytes())
        for path in folderDir.iterdir()
        if path.is_file()
    }


def saveOldFrames(folderDir: Path, count: int = FRAME_COUNT) -> None:
    """기본 그림이 바뀌기 전에 만들어 둔 폴더 흉내: 빨간 그림 count장."""
    folderDir.mkdir(parents=True)
    for index in range(count):
        Image.new("RGBA", (256, 256), "red").save(folderDir / f"frame_{index:02d}.png")


@pytest.fixture
def drawnObjects(monkeypatch) -> dict:
    """Claude 대신 사물마다 정해 둔 그림을 준다. 값(네모의 윗변)을 바꾸면 다시 그린 것과 같다."""
    tops = {"robot": 100, "soccer ball": 300}

    def drawObject(objectName: str, timeoutSec: float) -> Image.Image:
        if objectName not in tops:
            raise StageError("no_image", "그리지 못함")
        drawing = Image.new("RGBA", (1024, 1024), (0, 0, 0, 0))
        ImageDraw.Draw(drawing).rectangle((200, tops[objectName], 800, 900), fill="navy")
        return drawing

    monkeypatch.setattr(ai_image, "drawObject", drawObject)
    return tops


# ── 기본 그림 ──


@pytest.mark.parametrize("category", CATEGORIES)
def test_default_result_points_to_shared_folder(tmp_path, category):
    folderName = runGenerate(tmp_path, FIRST_ID, category)

    assert folderName == f"library/default_{category}"
    assert not (tmp_path / "frames" / FIRST_ID).exists()  # 기사마다 같은 그림을 복사하지 않는다
    record = readRecord(tmp_path, FIRST_ID)
    assert record["source"] == "default"
    assert record["frame_dir"] == f"generated/frames/library/default_{category}"


def test_second_default_article_does_not_touch_shared_folder(tmp_path):
    folderName = runGenerate(tmp_path, FIRST_ID)
    before = snapshot(tmp_path / "frames" / folderName)

    assert runGenerate(tmp_path, SECOND_ID) == folderName

    assert snapshot(tmp_path / "frames" / folderName) == before


def test_changed_default_picture_gets_new_folder(tmp_path):
    """전에 만든 폴더는 다른 기사가 가리키고, 앱도 폴더 이름으로 그림을 저장해 둔다. 고치지 않고 새로 만든다."""
    oldDir = tmp_path / "frames" / "library" / "default_tech"
    saveOldFrames(oldDir)
    before = snapshot(oldDir)

    assert runGenerate(tmp_path, FIRST_ID) == "library/default_tech_2"
    assert runGenerate(tmp_path, SECOND_ID) == "library/default_tech_2"

    assert snapshot(oldDir) == before


@pytest.mark.parametrize("breakFolder", ["missing", "broken", "cut"])
def test_unusable_shared_folder_is_left_and_replaced(tmp_path, breakFolder):
    firstDir = tmp_path / "frames" / runGenerate(tmp_path, FIRST_ID)
    lastFrame = firstDir / "frame_05.png"
    if breakFolder == "missing":
        lastFrame.unlink()
    elif breakFolder == "broken":
        lastFrame.write_bytes(b"not a png")
    else:
        # 저장하다 꺼져 끝만 잘린 PNG. 픽셀은 다 읽히지만 서버와 앱은 이런 파일을 거절한다
        lastFrame.write_bytes(lastFrame.read_bytes()[:-16])
    before = snapshot(firstDir)

    assert runGenerate(tmp_path, SECOND_ID) == "library/default_tech_2"

    assert snapshot(firstDir) == before


def test_old_default_folder_is_used_when_nothing_can_be_written(tmp_path, monkeypatch):
    """새 기본 그림을 쓸 수 없으면 예전 그림이라도 프레임이 있는 폴더를 돌려준다."""
    saveOldFrames(tmp_path / "frames" / "library" / "default_tech")

    def brokenSave(self, target, *args, **kwargs):
        raise OSError("디스크에 쓸 수 없음")

    monkeypatch.setattr(Image.Image, "save", brokenSave)

    assert runGenerate(tmp_path, FIRST_ID) == "library/default_tech"
    assert [path.name for path in (tmp_path / "frames" / "library").iterdir()] == ["default_tech"]


def test_default_is_saved_again_after_one_failed_write(tmp_path, monkeypatch):
    """백신이 파일을 잠깐 잠근 것처럼 첫 저장만 실패해도 프레임이 있는 폴더를 돌려준다."""
    realSave = Image.Image.save
    failures = [PermissionError("잠깐 잠김")]

    def save(self, target, *args, **kwargs):
        if failures:
            raise failures.pop()
        return realSave(self, target, *args, **kwargs)

    monkeypatch.setattr(Image.Image, "save", save)

    assert runGenerate(tmp_path, FIRST_ID) == "library/default_tech"
    assert not failures  # 저장이 정말 한 번 실패했다


# ── AI 그림 ──


def test_same_object_shares_folder(tmp_path, drawnObjects):
    folderName = runGenerate(tmp_path, FIRST_ID, object_en="robot")
    before = snapshot(tmp_path / "frames" / folderName)

    assert folderName == "library/robot_tech"
    assert runGenerate(tmp_path, SECOND_ID, object_en="robot") == folderName

    assert snapshot(tmp_path / "frames" / folderName) == before
    assert not list((tmp_path / "frames").glob("[12]*"))
    assert [readRecord(tmp_path, name)["source"] for name in (FIRST_ID, SECOND_ID)] == ["ai", "ai"]


def test_other_category_or_object_gets_own_folder(tmp_path, drawnObjects):
    """카테고리가 다르면 색이 다르다."""
    names = [
        runGenerate(tmp_path, FIRST_ID, object_en="robot"),
        runGenerate(tmp_path, SECOND_ID, "life", object_en="robot"),
        runGenerate(tmp_path, "3" * 16, object_candidates=["soccer ball"]),
    ]

    assert names == ["library/robot_tech", "library/robot_life", "library/soccer_ball_tech"]


def test_redrawn_object_gets_new_folder(tmp_path, drawnObjects):
    """마음에 들지 않아 저장한 그림을 지우고 다시 그리면 새 그림이 나와야 한다."""
    firstDir = tmp_path / "frames" / runGenerate(tmp_path, FIRST_ID, object_en="robot")
    before = snapshot(firstDir)
    drawnObjects["robot"] = 500

    assert runGenerate(tmp_path, SECOND_ID, object_en="robot") == "library/robot_tech_2"

    assert snapshot(firstDir) == before


def test_unsavable_drawing_falls_back_to_default(tmp_path, drawnObjects, monkeypatch):
    realSave = Image.Image.save

    def save(self, target, *args, **kwargs):
        if Path(target).name == "frame_03.png" and "robot" in Path(target).parent.name:
            raise OSError("디스크에 쓸 수 없음")
        return realSave(self, target, *args, **kwargs)

    monkeypatch.setattr(Image.Image, "save", save)

    assert runGenerate(tmp_path, FIRST_ID, object_en="robot") == "library/default_tech"

    record = readRecord(tmp_path, FIRST_ID)
    assert (record["source"], record["ai_error"]) == ("default", "internal")
    # 쓰다 만 폴더가 남지 않는다
    assert [path.name for path in (tmp_path / "frames" / "library").iterdir()] == ["default_tech"]


# ── 기사 사진 ──


def test_photo_result_keeps_own_folder(tmp_path):
    """사물이 같아도 기사마다 사진이 달라서 사진 그림은 같이 쓰지 않는다."""
    values = {"object_en": "snowman", "image_url": SNOWMAN_PHOTO}

    names = [runGenerate(tmp_path, name, "life", **values) for name in (FIRST_ID, SECOND_ID)]

    assert names == [FIRST_ID, SECOND_ID]
    assert readRecord(tmp_path, FIRST_ID)["frame_dir"] == f"generated/frames/{FIRST_ID}"


def test_same_article_again_keeps_earlier_record(tmp_path):
    """첫 번째가 기본 그림이라 기사 폴더가 없어도 중간 결과와 기록이 섞이지 않는다."""
    runGenerate(tmp_path, FIRST_ID, "life")

    folderName = runGenerate(tmp_path, FIRST_ID, "life", image_url=SNOWMAN_PHOTO)

    assert folderName == f"{FIRST_ID}_2"
    assert readRecord(tmp_path, FIRST_ID)["source"] == "default"
    assert readRecord(tmp_path, f"{FIRST_ID}_2")["source"] == "photo"


def test_existing_article_folder_is_not_touched(tmp_path):
    """generated/debug만 비운 PC에서도 전에 만든 기사 폴더를 고치지 않는다."""
    oldDir = tmp_path / "frames" / FIRST_ID
    saveOldFrames(oldDir)
    before = snapshot(oldDir)

    assert runGenerate(tmp_path, FIRST_ID, "life", image_url=SNOWMAN_PHOTO) == f"{FIRST_ID}_2"

    assert snapshot(oldDir) == before


def test_photo_frames_are_kept_when_meta_json_cannot_be_written(tmp_path, monkeypatch):
    """meta.json은 사람이 보는 확인용이다. 못 써도 다 그린 그림을 버리지 않는다."""
    realWrite = Path.write_text

    def writeText(self, *args, **kwargs):
        if self.name == "meta.json":
            raise OSError("디스크에 쓸 수 없음")
        return realWrite(self, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", writeText)

    assert runGenerate(tmp_path, FIRST_ID, "life", image_url=SNOWMAN_PHOTO) == FIRST_ID
    assert readRecord(tmp_path, FIRST_ID)["source"] == "photo"


def test_photo_frames_are_made_without_debug_folder(tmp_path):
    (tmp_path / "debug").write_text(
        "폴더 자리에 파일이 있어 중간 결과를 쓸 수 없다", encoding="utf-8"
    )

    assert runGenerate(tmp_path, FIRST_ID, "life", image_url=SNOWMAN_PHOTO) == FIRST_ID
