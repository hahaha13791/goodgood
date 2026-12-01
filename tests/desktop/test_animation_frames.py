"""로컬 PNG 프레임 세트의 순서와 규격 검증을 확인한다."""

import shutil
from pathlib import Path

import pytest
from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QImage

from desktop.animations.frames import loadFrames
from shared.mock import MOCK_DIR
from shared.schemas import FRAME_COUNT, FRAME_SIZE_PX, FrameMeta

MOCK_FRAMES = MOCK_DIR / "frames" / "06a87cd6e52b2d42"


@pytest.fixture
def localFrames(tmp_path: Path) -> Path:
    """원본 목업을 바꾸지 않고 끝 프레임에 오류를 만들 수 있게 복사한다."""
    return shutil.copytree(MOCK_FRAMES, tmp_path / "로컬 프레임")


def test_loads_shared_mock_frames() -> None:
    """실제 목업이 공유 규격대로 디코딩되는지 확인한다."""
    frames = loadFrames(MOCK_FRAMES)
    assert isinstance(frames, tuple)
    assert len(frames) == FRAME_COUNT
    assert all(frame.size() == QSize(FRAME_SIZE_PX, FRAME_SIZE_PX) for frame in frames)
    assert all(frame.hasAlphaChannel() and frame.pixelColor(0, 0).alpha() == 0 for frame in frames)


def test_loads_frames_in_shared_filename_order(tmp_path: Path) -> None:
    """디렉터리에 쓴 순서와 관계없이 공통 파일명 순서로 읽는다."""
    metadata = FrameMeta.model_validate_json(
        (MOCK_FRAMES / "meta.json").read_text(encoding="utf-8")
    )
    frameNames = metadata.frameNames()
    image = QImage(FRAME_SIZE_PX, FRAME_SIZE_PX, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    for index in reversed(range(FRAME_COUNT)):
        image.setPixelColor(1, 1, QColor(index + 1, 0, 0))
        assert image.save(str(tmp_path / frameNames[index]), "PNG")

    frames = loadFrames(str(tmp_path))

    assert [frame.pixelColor(1, 1).red() for frame in frames] == list(range(1, FRAME_COUNT + 1))


def test_rejects_missing_frame_after_valid_frames(localFrames: Path) -> None:
    """끝 프레임이 누락되어도 앞서 읽은 프레임을 부분 결과로 돌려주지 않는다."""
    (localFrames / f"frame_{FRAME_COUNT - 1:02d}.png").unlink()

    with pytest.raises(FileNotFoundError):
        loadFrames(localFrames)


def test_rejects_corrupt_frame(localFrames: Path) -> None:
    """손상된 마지막 프레임은 디코딩 오류로 처리한다."""
    (localFrames / f"frame_{FRAME_COUNT - 1:02d}.png").write_bytes(b"invalid PNG")

    with pytest.raises(ValueError, match="PNG"):
        loadFrames(localFrames)


@pytest.mark.parametrize(
    ("side", "imageFormat", "fileFormat", "message"),
    [
        (FRAME_SIZE_PX - 1, QImage.Format.Format_ARGB32, "PNG", "크기"),
        (FRAME_SIZE_PX, QImage.Format.Format_RGB32, "PNG", "알파"),
        (FRAME_SIZE_PX, QImage.Format.Format_RGB32, "BMP", "PNG"),
    ],
)
def test_rejects_frame_that_does_not_fit_shared_format(
    localFrames: Path,
    side: int,
    imageFormat: QImage.Format,
    fileFormat: str,
    message: str,
) -> None:
    """파일명이 맞아도 크기, 투명 채널 또는 실제 형식이 다르면 거부한다."""
    framePath = localFrames / f"frame_{FRAME_COUNT - 1:02d}.png"
    image = QImage(side, side, imageFormat)
    image.fill(Qt.GlobalColor.transparent)
    assert image.save(str(framePath), fileFormat)

    with pytest.raises(ValueError, match=message):
        loadFrames(localFrames)
