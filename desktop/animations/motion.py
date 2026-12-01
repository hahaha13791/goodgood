"""작업 영역 안에서 오버레이가 따라갈 이동 좌표를 계산한다."""

from PySide6.QtCore import QPoint, QRect, QSize


def bottomEdgePosition(workArea: QRect, overlaySize: QSize, progress: float) -> QPoint:
    """작업 영역 하단의 왼쪽 끝에서 오른쪽 끝으로 이동할 위치를 구한다."""
    progress = min(1.0, max(0.0, progress))
    # 창보다 좁은 축에서는 작업 영역의 시작 좌표에 고정한다.
    horizontalTravel = max(0, workArea.width() - overlaySize.width())
    verticalOffset = max(0, workArea.height() - overlaySize.height())
    return QPoint(workArea.x() + round(horizontalTravel * progress), workArea.y() + verticalOffset)
