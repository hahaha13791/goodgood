"""공통 재생 속도와 플립북의 프레임 전환을 검증한다."""

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QImage

from desktop.animations.flipbook import FlipbookPlayer
from shared.schemas import FRAME_COUNT, FRAME_FPS


@pytest.fixture
def flipbook(qtApp):
    """서로 구분되는 프레임과 방출된 색 순서를 준비한다."""
    player = FlipbookPlayer()
    timer = player.findChild(QTimer)
    assert timer is not None
    frames = []
    for index in range(FRAME_COUNT):
        frame = QImage(2, 2, QImage.Format.Format_ARGB32)
        frame.fill(QColor(index + 1, 0, 0))
        frames.append(frame)
    shown = []
    player.frameChanged.connect(lambda frame: shown.append(frame.pixelColor(0, 0).red()))
    yield player, timer, tuple(frames), shown
    player.stop()


def test_timer_replays_preloaded_frames_in_sequence(flipbook):
    player, timer, frames, shown = flipbook

    player.start()
    assert not player.isPlaying()
    player.setFrames(frames)
    assert shown == [1]
    assert not player.isPlaying()
    assert timer.interval() == 1000 // FRAME_FPS == 125
    assert timer.timerType() == Qt.TimerType.PreciseTimer

    player.start()
    for _ in range(FRAME_COUNT + 1):
        timer.timeout.emit()

    assert shown == [*range(1, FRAME_COUNT + 1), 1, 2]


def test_pause_holds_current_frame_and_start_resumes(flipbook):
    player, timer, frames, shown = flipbook
    player.setFrames(frames)
    player.start()
    timerId = timer.timerId()
    player.start()

    assert player.findChildren(QTimer) == [timer]
    assert timer.timerId() == timerId
    timer.timeout.emit()
    player.pause()
    player.pause()
    timer.timeout.emit()
    assert shown == [1, 2]
    assert not player.isPlaying()

    player.start()
    timer.timeout.emit()
    assert shown == [1, 2, 3]
    player.stop()
    player.stop()
    timer.timeout.emit()
    assert shown == [1, 2, 3, 1]
    assert not player.isPlaying()

    player.start()
    timer.timeout.emit()
    assert shown == [1, 2, 3, 1, 2]


def test_setting_frames_replaces_only_a_complete_set(flipbook):
    player, timer, frames, shown = flipbook
    player.setFrames(frames)
    player.start()
    timer.timeout.emit()

    with pytest.raises(ValueError):
        player.setFrames(frames[:-1])
    with pytest.raises(ValueError):
        player.setFrames((QImage(), *frames[1:]))

    assert player.isPlaying()
    assert shown == [1, 2]
    player.setFrames(frames[::-1])
    assert not player.isPlaying()
    assert shown == [1, 2, FRAME_COUNT]
