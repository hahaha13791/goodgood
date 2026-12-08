"""기본 그림 10세트가 대표 사진에서 나온 규격대로인지, 다시 만드는 명령이 실패를 숨기지 않는지 확인한다."""

import shutil

import numpy as np
import pytest
from PIL import Image

from image_pipeline import make_defaults
from image_pipeline.config import ASSETS_DIR, loadStyle
from shared.mock import MOCK_DIR
from shared.schemas import CATEGORIES, FRAME_COUNT, FRAME_SIZE_PX

MAX_FILE_BYTES = 1000 * 1024  # pre-commit이 막는 크기
FRAME_NAMES = [f"frame_{index:02d}.png" for index in range(FRAME_COUNT)]


def readFrames(category: str) -> list[np.ndarray]:
    frames = []
    for fileName in FRAME_NAMES:
        with Image.open(make_defaults.DEFAULTS_DIR / category / fileName) as frame:
            assert (frame.mode, frame.size) == ("RGBA", (FRAME_SIZE_PX, FRAME_SIZE_PX))
            frames.append(np.asarray(frame))
    return frames


# ── 저장소에 있는 그림 ──


@pytest.mark.parametrize("category", CATEGORIES)
def test_repo_defaults_are_playable(category):
    categoryDir = make_defaults.DEFAULTS_DIR / category
    assert sorted(path.name for path in categoryDir.iterdir()) == FRAME_NAMES
    assert all(path.stat().st_size < MAX_FILE_BYTES for path in categoryDir.iterdir())

    frames = readFrames(category)

    assert len({frame.tobytes() for frame in frames}) == FRAME_COUNT  # 기사 그림처럼 살랑인다
    for frame in frames:
        edges = [frame[0], frame[-1], frame[:, 0], frame[:, -1]]
        assert not any(edge[..., 3].any() for edge in edges)  # 테두리가 잘리지 않았다


@pytest.mark.parametrize("category", CATEGORIES)
def test_repo_defaults_use_current_style(category):
    """style.json의 색을 바꾸고 기본 그림을 다시 만들지 않으면 알려 준다."""
    style = loadStyle()
    frame = readFrames(category)[0]
    for colorHex in (style["category_colors"][category], style["line_color"]):
        color = (*bytes.fromhex(colorHex.removeprefix("#")), 255)
        assert (frame == color).all(axis=-1).mean() > 0.02, colorHex


@pytest.mark.parametrize("category", CATEGORIES)
def test_default_photo_has_source(category):
    photoPath = make_defaults.PHOTOS_DIR / f"{category}.jpg"
    assert photoPath.stat().st_size < MAX_FILE_BYTES

    sources = (ASSETS_DIR / "SOURCES.md").read_text(encoding="utf-8")

    (row,) = [line for line in sources.splitlines() if f"`default_photos/{category}.jpg`" in line]
    cells = [cell.strip() for cell in row.strip("|").split("|")]
    assert len(cells) == 5 and all(cells)
    assert "https://" in cells[2]


# ── 다시 만드는 명령 ──


@pytest.fixture
def tempAssets(tmp_path, monkeypatch):
    """명령이 저장소의 그림 대신 임시 폴더에 쓰게 한다. 사진은 목업 눈사람 한 장씩."""
    photosDir = tmp_path / "default_photos"
    photosDir.mkdir()
    for category in CATEGORIES:
        shutil.copyfile(MOCK_DIR / "photos" / "snowman.jpg", photosDir / f"{category}.jpg")
    monkeypatch.setattr(make_defaults, "ROOT", tmp_path)
    monkeypatch.setattr("image_pipeline.processors.fetch.ROOT", tmp_path)
    monkeypatch.setattr(make_defaults, "PHOTOS_DIR", photosDir)
    monkeypatch.setattr(make_defaults, "DEFAULTS_DIR", tmp_path / "defaults")
    return tmp_path


def test_command_makes_ten_sets(tempAssets, capsys):
    make_defaults.main()

    for category in CATEGORIES:
        assert len(readFrames(category)) == FRAME_COUNT
    assert capsys.readouterr().out.count("만듦") == len(CATEGORIES)


def test_failed_photo_keeps_old_frames_and_exits_with_error(tempAssets, capsys):
    (tempAssets / "default_photos" / "life.jpg").write_bytes(b"not a photo")
    lifeDir = tempAssets / "defaults" / "life"
    lifeDir.mkdir(parents=True)
    (lifeDir / "frame_00.png").write_bytes(b"old")

    with pytest.raises(SystemExit) as exitInfo:
        make_defaults.main()

    assert exitInfo.value.code == 1
    assert "life: 실패(bad_image)" in capsys.readouterr().out
    assert [path.read_bytes() for path in lifeDir.iterdir()] == [b"old"]
    assert len(readFrames("tech")) == FRAME_COUNT  # 나머지는 만든다
