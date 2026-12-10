"""오버레이 호버로 뉴스 카드를 표시하고 두 창 사이 이동을 이어 준다."""

from collections.abc import Callable

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QSize, QTimer, Signal, Slot
from PySide6.QtGui import QEnterEvent, QGuiApplication, QMouseEvent

from desktop.overlay_window import OverlayWindow
from desktop.widgets.news_card import NewsCard
from shared.schemas import NextItem

_CARD_GAP_PX = 8
_POINTER_CROSSING_MS = 220


def cardPosition(workArea: QRect, overlayRect: QRect, cardSize: QSize) -> QPoint:
    """작업 영역으로 제한한 후보 중 오버레이를 가장 적게 가리는 위치를 고른다."""
    width, height = cardSize.width(), cardSize.height()
    centeredX = overlayRect.x() + (overlayRect.width() - width) // 2
    bottomAlignedY = overlayRect.bottom() + 1 - height
    candidates = (
        QPoint(overlayRect.right() + 1 + _CARD_GAP_PX, bottomAlignedY),
        QPoint(overlayRect.left() - _CARD_GAP_PX - width, bottomAlignedY),
        QPoint(centeredX, overlayRect.top() - _CARD_GAP_PX - height),
        QPoint(centeredX, overlayRect.bottom() + 1 + _CARD_GAP_PX),
    )
    maxX = max(workArea.left(), workArea.right() + 1 - width)
    maxY = max(workArea.top(), workArea.bottom() + 1 - height)
    positions = (
        QPoint(
            min(maxX, max(workArea.left(), position.x())),
            min(maxY, max(workArea.top(), position.y())),
        )
        for position in candidates
    )

    def overlapArea(position: QPoint) -> int:
        """후보 위치에서 카드가 이미지 창을 가리는 면적을 구한다."""
        overlap = QRect(position, cardSize).intersected(overlayRect)
        return overlap.width() * overlap.height()

    return min(positions, key=overlapArea)


class NewsHover(QObject):
    """한 카드의 표시 상태를 관리하고 이미지와 카드의 호버를 이어 준다."""

    hoverChanged = Signal(bool)

    def __init__(
        self,
        overlay: OverlayWindow,
        card: NewsCard,
        parent: QObject,
        *,
        displayWorkArea: Callable[[], QRect | None] | None = None,
    ) -> None:
        """두 창의 포인터 이벤트를 관찰할 필터와 닫기 타이머를 연결한다."""
        super().__init__(parent)
        self._overlay = overlay
        self._card = card
        self._displayWorkArea = displayWorkArea
        self._hasArticle = False
        self._isHovering = False
        self._pointerEntryPosition: QPoint | None = None
        self._leaveTimer = QTimer(self)
        self._leaveTimer.setSingleShot(True)
        self._leaveTimer.setInterval(_POINTER_CROSSING_MS)
        self._leaveTimer.timeout.connect(self.clear)
        self._overlay.setMouseTracking(True)
        self._overlay.installEventFilter(self)
        self._card.installEventFilter(self)

    def setArticle(self, article: NextItem | None) -> None:
        """현재 이미지에 대응하는 기사로 카드 내용을 교체한다."""
        self._hasArticle = article is not None
        if article is None:
            self.clear()
            return
        self._card.setArticle(article)
        self.refreshPosition()

    @Slot()
    def refreshPosition(self) -> None:
        """열린 카드가 있다면 바뀐 작업 영역에 맞춰 위치를 갱신한다."""
        if self._isHovering:
            self._positionCard()

    @Slot()
    def clear(self) -> None:
        """호버와 카드 표시를 끝내고 현재 기사는 다음 표시에 보존한다."""
        self._leaveTimer.stop()
        self._pointerEntryPosition = None
        if self._isHovering:
            self._isHovering = False
            self._card.hide()
            self.hoverChanged.emit(False)

    def close(self) -> None:
        """창을 닫기 전에 두 이벤트 필터와 카드 표시 상태를 정리한다."""
        self._overlay.removeEventFilter(self)
        self._card.removeEventFilter(self)
        self.clear()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """호버 전환만 기록하고 두 창의 기본 포인터 처리는 유지한다."""
        eventType = event.type()
        if eventType == QEvent.Type.Enter:
            self._leaveTimer.stop()
            if watched is self._overlay and isinstance(event, QEnterEvent):
                self._pointerEntryPosition = event.globalPosition().toPoint()
        elif eventType == QEvent.Type.Leave:
            if watched is self._overlay:
                self._pointerEntryPosition = None
            if self._isHovering:
                # 두 창 사이의 여백을 지나는 동안 카드의 버튼에 닿을 시간을 준다.
                self._leaveTimer.start()
        elif watched is self._overlay and eventType == QEvent.Type.MouseMove:
            if isinstance(event, QMouseEvent):
                self._trackPointerMove(event)
        elif watched is self._overlay and eventType in (QEvent.Type.Hide, QEvent.Type.Close):
            self.clear()
        elif (
            watched is self._overlay
            and self._isHovering
            and eventType
            in (
                QEvent.Type.Move,
                QEvent.Type.Resize,
            )
        ):
            self._positionCard()
        return super().eventFilter(watched, event)

    def _trackPointerMove(self, event: QMouseEvent) -> None:
        """정지한 커서 밑으로 창이 지나갈 때 발생하는 가짜 호버를 무시한다."""
        if self._isHovering or not self._hasArticle or not self._overlay.isVisible():
            return
        position = event.globalPosition().toPoint()
        if self._pointerEntryPosition is None:
            self._pointerEntryPosition = position
        elif position != self._pointerEntryPosition:
            self._showCard()

    def _showCard(self) -> None:
        """이미지 옆에 새 카드를 표시하고 한 번만 호버 시작을 알린다."""
        if self._isHovering:
            return
        self._isHovering = True
        self._positionCard()
        self._card.show()
        self.hoverChanged.emit(True)

    def _positionCard(self) -> None:
        """현재 오버레이가 놓인 모니터의 작업 영역에서 카드 위치를 갱신한다."""
        overlayRect = self._overlay.geometry()
        workArea = self._displayWorkArea() if self._displayWorkArea is not None else None
        if workArea is None:
            screen = QGuiApplication.screenAt(overlayRect.center()) or self._overlay.screen()
            if screen is None:
                return
            workArea = screen.availableGeometry()
        self._card.resize(self._card.sizeHint().boundedTo(workArea.size()))
        self._card.move(cardPosition(workArea, overlayRect, self._card.size()))
