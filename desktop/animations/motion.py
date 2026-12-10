"""작업 영역 안에서 오버레이가 따라갈 이동 좌표를 계산한다."""

from math import cos, sin, tau

from PySide6.QtCore import QPoint, QRect, QSize


def roamingPosition(workArea: QRect, overlaySize: QSize, progress: float) -> QPoint:
    """주어진 재생 시점에서 작업 영역 안의 타원 경로 좌표를 구한다."""
    angle = tau * min(1.0, max(0.0, progress))
    horizontalRatio = (1.0 - cos(angle)) / 2.0
    verticalRatio = (1.0 - sin(angle)) / 2.0
    # 창보다 좁은 축에서는 작업 영역의 시작 좌표에 고정한다.
    horizontalTravel = max(0, workArea.width() - overlaySize.width())
    verticalTravel = max(0, workArea.height() - overlaySize.height())
    return QPoint(
        workArea.x() + round(horizontalTravel * horizontalRatio),
        workArea.y() + round(verticalTravel * verticalRatio),
    )
