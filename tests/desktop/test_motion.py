"""화면 가장자리 이동 시 작업 영역 경계를 지키는지 검사한다."""

import pytest
from PySide6.QtCore import QPoint, QRect, QSize

from desktop.animations.motion import bottomEdgePosition


@pytest.mark.parametrize(
    ("progress", "expectedX"),
    [(0.0, 80), (0.25, 286), (0.5, 492), (0.75, 698), (1.0, 904)],
)
def test_moves_along_the_bottom_without_leaving_work_area(progress: float, expectedX: int) -> None:
    workArea = QRect(80, 40, 1080, 704)
    overlaySize = QSize(256, 256)

    position = bottomEdgePosition(workArea, overlaySize, progress)

    assert position == QPoint(expectedX, 488)
    assert workArea.contains(QRect(position, overlaySize))


def test_uses_updated_logical_coordinates_on_a_secondary_monitor() -> None:
    overlaySize = QSize(256, 256)
    previousArea = QRect(-1920, -800, 1920, 1040)
    updatedArea = QRect(-1600, -950, 1440, 860)

    assert bottomEdgePosition(previousArea, overlaySize, 0.5) == QPoint(-1088, -16)
    position = bottomEdgePosition(updatedArea, overlaySize, 0.5)
    assert position == QPoint(-1008, -346)
    assert updatedArea.contains(QRect(position, overlaySize))


@pytest.mark.parametrize(
    ("overlaySize", "start", "end"),
    [
        (QSize(256, 256), QPoint(-300, -80), QPoint(-300, -80)),
        (QSize(120, 256), QPoint(-300, -80), QPoint(-180, -80)),
        (QSize(256, 100), QPoint(-300, 20), QPoint(-300, 20)),
    ],
)
def test_pins_an_axis_when_the_overlay_cannot_fit(
    overlaySize: QSize, start: QPoint, end: QPoint
) -> None:
    workArea = QRect(-300, -80, 240, 200)
    positions = [bottomEdgePosition(workArea, overlaySize, tick / 10) for tick in range(11)]

    assert positions[0] == start
    assert positions[-1] == end
    assert all(left.x() <= right.x() for left, right in zip(positions, positions[1:], strict=False))
    assert all(position.y() == start.y() for position in positions)


@pytest.mark.parametrize(("progress", "expectedX"), [(-0.5, 0), (1.5, 256)])
def test_clamps_progress_at_the_ends(progress: float, expectedX: int) -> None:
    position = bottomEdgePosition(QRect(0, 0, 512, 384), QSize(256, 256), progress)

    assert position == QPoint(expectedX, 128)
