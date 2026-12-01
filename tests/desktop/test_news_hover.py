"""뉴스 카드의 배치와 이미지·카드 사이 포인터 전환을 검증한다."""

import json
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, QSize, QTimer
from PySide6.QtGui import QEnterEvent
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QApplication, QPushButton

from desktop.overlay_window import OverlayWindow
from desktop.widgets.news_card import NewsCard
from desktop.widgets.news_hover import NewsHover, cardPosition
from shared.schemas import NextItem

MOCK_NEWS = Path(__file__).resolve().parents[2] / "shared/mock/next_items.json"


@pytest.mark.parametrize(
    ("workArea", "overlayRect", "expectedPosition"),
    (
        (QRect(0, 0, 1000, 600), QRect(100, 470, 130, 130), QPoint(238, 400)),
        (QRect(0, 0, 1000, 600), QRect(872, 472, 128, 128), QPoint(564, 400)),
        (QRect(0, 0, 360, 600), QRect(95, 470, 180, 130), QPoint(35, 262)),
        (QRect(-1280, -90, 1280, 900), QRect(-270, 554, 256, 256), QPoint(-578, 610)),
    ),
)
def test_card_position_stays_inside_work_area(
    workArea: QRect, overlayRect: QRect, expectedPosition: QPoint
) -> None:
    """양쪽 화면 가장자리와 작은·음수 좌표 화면에서 가리지 않는 위치를 찾는다."""
    size = QSize(300, 200)
    position = cardPosition(workArea, overlayRect, size)
    assert position == expectedPosition
    assert workArea.contains(QRect(position, size))
    assert not overlayRect.intersects(QRect(position, size))


def test_card_position_pins_when_larger_than_work_area() -> None:
    """작업 영역보다 카드가 큰 경우에도 유효한 시작 좌표를 돌려준다."""
    workArea = QRect(-220, 100, 220, 160)
    assert cardPosition(workArea, QRect(-220, 200, 72, 60), QSize(280, 180)) == workArea.topLeft()


def _sendEnter(widget: OverlayWindow | NewsCard) -> None:
    """플랫폼 커서에 의존하지 않고 Qt 진입 이벤트를 보낸다."""
    point = QPointF(20, 20)
    QApplication.sendEvent(widget, QEnterEvent(point, point, QPointF(widget.pos()) + point))


def test_card_stays_clickable_between_windows_and_closes_after_exit(qtApp: QApplication) -> None:
    """이미지에서 카드로 이동하는 중 유지하고 두 영역을 벗어나면 닫는다."""
    overlay = OverlayWindow()
    overlay.setGeometry(60, 60, 90, 80)
    card = NewsCard()
    controller = NewsHover(overlay, card, QObject(overlay))
    controller.setArticle(
        NextItem.model_validate(json.loads(MOCK_NEWS.read_text(encoding="utf-8"))[0])
    )
    hover = QSignalSpy(controller.hoverChanged)
    opened = QSignalSpy(card.openRequested)
    timer = controller.findChild(QTimer)
    assert timer is not None

    try:
        overlay.show()
        _sendEnter(overlay)
        assert card.isVisible()
        assert hover.count() == 1 and hover.at(0) == [True]

        QApplication.sendEvent(overlay, QEvent(QEvent.Type.Leave))
        assert card.isVisible() and timer.isActive()
        _sendEnter(card)
        assert card.isVisible() and not timer.isActive()
        button = card.findChild(QPushButton)
        assert button is not None
        button.click()
        assert opened.count() == 1 and hover.count() == 1

        QApplication.sendEvent(card, QEvent(QEvent.Type.Leave))
        assert hover.wait(1000)
        assert not card.isVisible()
        assert hover.count() == 2 and hover.at(1) == [False]
    finally:
        overlay.close()
        card.close()


def test_hiding_overlay_cancels_card_and_pending_close(qtApp: QApplication) -> None:
    """전체화면 등으로 오버레이를 숨기면 호버와 닫기 예약을 동시에 정리한다."""
    overlay = OverlayWindow()
    overlay.setGeometry(60, 60, 90, 80)
    card = NewsCard()
    controller = NewsHover(overlay, card, QObject(overlay))
    article = NextItem.model_validate(json.loads(MOCK_NEWS.read_text(encoding="utf-8"))[0])
    hover = QSignalSpy(controller.hoverChanged)
    timer = controller.findChild(QTimer)
    assert timer is not None

    try:
        overlay.show()
        _sendEnter(overlay)
        assert not card.isVisible()

        controller.setArticle(article)
        _sendEnter(overlay)
        assert card.isVisible()
        QApplication.sendEvent(overlay, QEvent(QEvent.Type.Leave))
        assert timer.isActive()

        overlay.hide()
        assert not card.isVisible() and not timer.isActive()
        assert hover.count() == 2 and hover.at(1) == [False]

        overlay.show()
        _sendEnter(overlay)
        assert card.isVisible()
        controller.setArticle(None)
        assert not card.isVisible()
        _sendEnter(overlay)
        assert not card.isVisible() and hover.count() == 4
    finally:
        overlay.close()
        card.close()
