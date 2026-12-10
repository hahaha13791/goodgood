"""로컬 프레임과 오버레이 표시 생명주기의 연결을 검증한다."""

from pathlib import Path

import pytest
from PySide6.QtCore import QAbstractAnimation, Qt, QVariantAnimation
from PySide6.QtGui import QImage
from PySide6.QtTest import QSignalSpy, QTest

from desktop.animations.flipbook import FlipbookPlayer
from desktop.animations.motion import roamingPosition
from desktop.animations.presentation import DISPLAY_DURATION_MS, FADE_IN_MS
from desktop.main_window import MainWindow
from shared.schemas import FRAME_COUNT

MOCK_FRAMES = (
    Path(__file__).resolve().parents[2] / "shared" / "mock" / "frames" / "06a87cd6e52b2d42"
)


def test_mock_animation_enters_roams_and_hides_one_overlay(mainWindow: MainWindow) -> None:
    """목업 재생, 가로·세로 이동과 20초 후 퇴장을 기존 창 하나에서 확인한다."""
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

    timeline.setCurrentTime(DISPLAY_DURATION_MS // 4)
    topPosition = overlay.pos()
    assert overlay.windowOpacity() == 1.0
    assert workArea.contains(overlay.geometry())
    timeline.setCurrentTime(DISPLAY_DURATION_MS // 2)
    assert overlay.pos().x() > topPosition.x()
    assert workArea.contains(overlay.geometry())
    timeline.setCurrentTime(3 * DISPLAY_DURATION_MS // 4)
    assert overlay.pos().y() > topPosition.y()
    assert workArea.contains(overlay.geometry())

    timeline.setCurrentTime(DISPLAY_DURATION_MS)
    endPosition = overlay.pos()
    assert overlay.windowOpacity() == 1.0
    timeline.setCurrentTime(DISPLAY_DURATION_MS + 100)
    assert 0.0 < overlay.windowOpacity() < 1.0
    assert overlay.pos() == endPosition == roamingPosition(workArea, overlay.size(), 1.0)
    timeline.setCurrentTime(timeline.duration())
    assert not overlay.isVisible() and not player.isPlaying()
    assert timeline.state() == QAbstractAnimation.State.Stopped
    assert visibility.count() == 2

    mainWindow.showOverlay()
    assert mainWindow.overlayWindow is overlay
    assert timeline.currentTime() == 0
    assert overlay.pos() == roamingPosition(workArea, overlay.size(), 0.0)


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
    timeline = mainWindow.findChild(QVariantAnimation)
    assert timeline is not None
    timeline.setCurrentTime(DISPLAY_DURATION_MS // 2)
    position = mainWindow.overlayWindow.pos()
    assert mainWindow.updateNewsImage(path)
    overlay = mainWindow.overlayWindow
    rendered = QImage(overlay.size(), QImage.Format.Format_ARGB32)
    overlay.render(rendered)
    assert rendered == staticImage
    assert overlay.pos() == position
    assert not player.isPlaying() and overlay.windowOpacity() == 1.0


@pytest.mark.parametrize("isCancelled", (False, True))
def test_initial_demo_waits_for_fullscreen_to_end(
    mainWindow: MainWindow, isCancelled: bool
) -> None:
    """시작 시 전체화면이면 목업을 예약하고 수동 숨김은 예약을 취소한다."""
    overlay = mainWindow.overlayWindow
    changes = QSignalSpy(overlay.visibilityChanged)
    mainWindow.setFullscreen(True)
    assert mainWindow.updateNewsFrames(MOCK_FRAMES)
    mainWindow.showInitialOverlay()
    assert overlay.isHidden() and mainWindow.canHideOverlay()
    if isCancelled:
        mainWindow.toggleOverlay()
        assert not mainWindow.canHideOverlay()

    mainWindow.setFullscreen(False)
    mainWindow.setFullscreen(False)
    assert overlay.isVisible() is not isCancelled
    assert changes.count() == int(not isCancelled)


def test_fullscreen_freezes_and_restores_the_same_animation(mainWindow: MainWindow) -> None:
    """뉴스 갱신을 막아도 전체화면 이후 기존 프레임과 남은 시간을 복구한다."""
    assert mainWindow.updateNewsFrames(MOCK_FRAMES)
    mainWindow.showOverlay()
    overlay = mainWindow.overlayWindow
    timeline = mainWindow.findChild(QVariantAnimation)
    player = mainWindow.findChild(FlipbookPlayer)
    assert timeline is not None and player is not None
    frames = QSignalSpy(player.frameChanged)
    visibility = QSignalSpy(overlay.visibilityChanged)
    assert frames.wait(1000)
    timeline.setCurrentTime(DISPLAY_DURATION_MS - 80)
    mainWindow.pauseNewsDisplay()
    mainWindow.setFullscreen(True)
    pausedTime = timeline.currentTime()
    position = overlay.pos()
    assert overlay.isHidden() and not player.isPlaying()
    assert timeline.state() == QAbstractAnimation.State.Paused
    assert not mainWindow.updateNewsFrames(MOCK_FRAMES)

    mainWindow.setFullscreen(True)
    QTest.qWait(timeline.duration() - pausedTime + 100)
    assert frames.count() == 1 and visibility.count() == 1
    assert timeline.currentTime() == pausedTime and overlay.pos() == position

    mainWindow.setFullscreen(False)
    mainWindow.setFullscreen(False)
    assert mainWindow.overlayWindow is overlay and overlay.isVisible()
    assert mainWindow.isNewsDisplayPaused() and player.isPlaying()
    assert timeline.currentTime() == pausedTime
    assert overlay.pos() == position and frames.count() == 1 and visibility.count() == 2
    assert frames.wait(1000)
    assert visibility.wait(1000)
    assert overlay.isHidden() and not player.isPlaying()


@pytest.mark.parametrize("hideReason", ("manual", "close"))
def test_hiding_or_closing_during_fullscreen_stops_animation(
    mainWindow: MainWindow, hideReason: str
) -> None:
    """자동 숨김 중 직접 숨기거나 닫으면 재생과 이동이 정리된다."""
    assert mainWindow.updateNewsFrames(MOCK_FRAMES)
    mainWindow.showOverlay()
    overlay = mainWindow.overlayWindow
    timeline = mainWindow.findChild(QVariantAnimation)
    player = mainWindow.findChild(FlipbookPlayer)
    assert timeline is not None and player is not None
    mainWindow.setFullscreen(True)
    if hideReason == "manual":
        mainWindow.toggleOverlay()
    else:
        assert mainWindow.close()
    mainWindow.setFullscreen(False)
    assert overlay.isHidden() and not player.isPlaying()
    assert timeline.state() == QAbstractAnimation.State.Stopped
