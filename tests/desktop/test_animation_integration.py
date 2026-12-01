"""로컬 프레임과 오버레이 표시 생명주기의 연결을 검증한다."""

from pathlib import Path

import pytest
from PySide6.QtCore import QAbstractAnimation, Qt, QVariantAnimation
from PySide6.QtGui import QImage
from PySide6.QtTest import QSignalSpy

from desktop.animations.flipbook import FlipbookPlayer
from desktop.animations.motion import bottomEdgePosition
from desktop.animations.presentation import DISPLAY_DURATION_MS, FADE_IN_MS
from desktop.main_window import MainWindow
from shared.schemas import FRAME_COUNT

MOCK_FRAMES = (
    Path(__file__).resolve().parents[2] / "shared" / "mock" / "frames" / "06a87cd6e52b2d42"
)


def test_mock_animation_enters_moves_and_hides_one_overlay(mainWindow: MainWindow) -> None:
    """목업 재생, 작업 영역 이동과 20초 후 퇴장을 기존 창 하나에서 확인한다."""
    overlay = mainWindow.overlayWindow
    assert mainWindow.updateNewsFrames(MOCK_FRAMES)
    player = mainWindow.findChild(FlipbookPlayer)
    timeline = mainWindow.findChild(QVariantAnimation)
    assert player is not None and timeline is not None
    frames = QSignalSpy(player.frameChanged)
    visibility = QSignalSpy(overlay.visibilityChanged)

    mainWindow.showOverlay()
    mainWindow.showOverlay()
    assert overlay.isVisible()
    assert overlay.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    assert overlay.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus
    assert player.isPlaying()
    assert frames.wait(1000)

    workArea = overlay.screen().availableGeometry()
    timeline.setCurrentTime(FADE_IN_MS // 2)
    assert 0.0 < overlay.windowOpacity() < 1.0
    timeline.setCurrentTime(DISPLAY_DURATION_MS - 1)
    assert overlay.windowOpacity() == 1.0
    assert overlay.pos() == bottomEdgePosition(
        workArea, overlay.size(), (DISPLAY_DURATION_MS - 1) / DISPLAY_DURATION_MS
    )
    timeline.setCurrentTime(DISPLAY_DURATION_MS + 100)
    assert 0.0 < overlay.windowOpacity() < 1.0
    assert overlay.pos() == bottomEdgePosition(workArea, overlay.size(), 1.0)
    timeline.setCurrentTime(timeline.duration())
    assert not overlay.isVisible() and not player.isPlaying()
    assert timeline.state() == QAbstractAnimation.State.Stopped
    assert visibility.count() == 2

    mainWindow.showOverlay()
    assert mainWindow.overlayWindow is overlay
    assert timeline.currentTime() == 0
    assert overlay.pos() == bottomEdgePosition(workArea, overlay.size(), 0.0)


def test_bad_frame_update_keeps_playing_and_static_image_replaces_it(
    mainWindow: MainWindow, tmp_path: Path
) -> None:
    """실패한 세트는 기존 재생을 유지하고 유효한 정지 이미지로 교체할 수 있다."""
    for index in range(FRAME_COUNT - 1):
        source = MOCK_FRAMES / f"frame_{index:02d}.png"
        (tmp_path / source.name).write_bytes(source.read_bytes())
    assert mainWindow.updateNewsFrames(MOCK_FRAMES)
    mainWindow.showOverlay()
    player = mainWindow.findChild(FlipbookPlayer)
    assert player is not None
    frames = QSignalSpy(player.frameChanged)
    assert frames.wait(1000)

    assert not mainWindow.updateNewsFrames(tmp_path)
    assert frames.count() == 1 and player.isPlaying()
    with pytest.raises(FileNotFoundError):
        mainWindow.updateNewsImage(tmp_path / "missing.png")
    assert player.isPlaying()

    path = tmp_path / "still.png"
    staticImage = QImage(9, 7, QImage.Format.Format_ARGB32)
    staticImage.fill(Qt.GlobalColor.red)
    assert staticImage.save(str(path), "PNG")
    assert mainWindow.updateNewsImage(path)
    overlay = mainWindow.overlayWindow
    rendered = QImage(overlay.size(), QImage.Format.Format_ARGB32)
    overlay.render(rendered)
    assert rendered == staticImage
    assert not player.isPlaying() and overlay.windowOpacity() == 1.0
