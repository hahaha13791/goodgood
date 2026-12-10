"""오버레이의 순환 경로와 화면 경계를 검증한다."""

import pytest
from PySide6.QtCore import QPoint, QRect, QSize

from desktop.animations.motion import roamingPosition


@pytest.mark.parametrize(
    ("progress", "expectedPosition"),
    [
        (0.0, QPoint(80, 264)),
        (0.25, QPoint(492, 40)),
        (0.5, QPoint(904, 264)),
        (0.75, QPoint(492, 488)),
        (1.0, QPoint(80, 264)),
    ],
)
def test_roaming_makes_one_loop_across_both_axes(progress: float, expectedPosition: QPoint) -> None:
    """왼쪽, 위, 오른쪽과 아래를 지나 처음 위치로 돌아온다."""
    workArea = QRect(80, 40, 1080, 704)
    overlaySize = QSize(256, 256)

    assert roamingPosition(workArea, overlaySize, progress) == expectedPosition


def test_roaming_stays_inside_the_work_area_without_jumping() -> None:
    """연속한 지점 사이에 큰 이동이 없으며 이미지 전체가 작업 영역 안에 있다."""
    workArea = QRect(-920, -740, 1080, 704)
    overlaySize = QSize(256, 256)
    positions = [roamingPosition(workArea, overlaySize, tick / 100) for tick in range(101)]

    assert all(workArea.contains(QRect(position, overlaySize)) for position in positions)
    moves = (after - before for before, after in zip(positions, positions[1:], strict=False))
    assert all(abs(move.x()) <= 27 and abs(move.y()) <= 16 for move in moves)


def test_uses_updated_logical_coordinates_on_a_secondary_monitor() -> None:
    """음수 원점의 화면에서도 새 작업 영역으로 같은 진행률을 계산한다."""
    overlaySize = QSize(256, 256)
    previousArea = QRect(-1920, -800, 1920, 1040)
    updatedArea = QRect(-1600, -950, 1440, 860)

    assert roamingPosition(previousArea, overlaySize, 0.5) == QPoint(-256, -408)
    position = roamingPosition(updatedArea, overlaySize, 0.5)
    assert position == QPoint(-416, -648)
    assert updatedArea.contains(QRect(position, overlaySize))


@pytest.mark.parametrize(
    ("overlaySize", "minPosition", "maxPosition"),
    [
        (QSize(256, 256), QPoint(-300, -80), QPoint(-300, -80)),
        (QSize(120, 256), QPoint(-300, -80), QPoint(-180, -80)),
        (QSize(256, 100), QPoint(-300, -80), QPoint(-300, 20)),
        (QSize(239, 199), QPoint(-300, -80), QPoint(-299, -79)),
    ],
)
def test_roaming_limits_each_axis_independently_on_a_small_area(
    overlaySize: QSize, minPosition: QPoint, maxPosition: QPoint
) -> None:
    """이미지가 들어가지 않는 축만 고정하고 나머지 축의 이동은 이어간다."""
    workArea = QRect(-300, -80, 240, 200)
    positions = [roamingPosition(workArea, overlaySize, tick / 20) for tick in range(21)]

    assert min(position.x() for position in positions) == minPosition.x()
    assert min(position.y() for position in positions) == minPosition.y()
    assert max(position.x() for position in positions) == maxPosition.x()
    assert max(position.y() for position in positions) == maxPosition.y()


@pytest.mark.parametrize("progress", (-0.5, 1.5))
def test_clamps_progress_at_the_ends(progress: float) -> None:
    """진입 전과 퇴장 중 진행률은 경로 양 끝으로 제한한다."""
    position = roamingPosition(QRect(0, 0, 512, 384), QSize(256, 256), progress)

    assert position == QPoint(0, 64)
