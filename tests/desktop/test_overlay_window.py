"""투명 오버레이 창의 기본 설정과 렌더링을 확인한다."""

from collections.abc import Iterator

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget

from desktop.overlay_window import OverlayWindow


@pytest.fixture(scope="module")
def qtApp() -> QApplication:
    """기존 QApplication을 사용하거나 화면 출력이 없는 테스트 앱을 생성한다."""
    app = QApplication.instance()
    if app is None:
        return QApplication(["pytest", "-platform", "offscreen"])
    assert isinstance(app, QApplication)
    return app


@pytest.fixture
def overlayWindow(qtApp: QApplication) -> Iterator[OverlayWindow]:
    """테스트마다 오버레이 창을 생성하고 종료 후 닫는다."""
    window = OverlayWindow()
    yield window
    window.close()


def testCreatesOverlayWindow(overlayWindow: OverlayWindow, qtApp: QApplication) -> None:
    """기존 QApplication에서 오버레이 위젯을 생성할 수 있는지 확인한다."""
    assert isinstance(overlayWindow, QWidget)
    assert QApplication.instance() is qtApp


def testUsesFramelessWindow(overlayWindow: OverlayWindow) -> None:
    """창 테두리와 제목 표시줄을 제거하는 플래그를 확인한다."""
    assert overlayWindow.windowFlags() & Qt.WindowType.FramelessWindowHint


def testUsesTranslucentBackground(overlayWindow: OverlayWindow) -> None:
    """창에 투명 배경 속성이 적용되는지 확인한다."""
    assert overlayWindow.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)


def testRendersWithoutBackgroundOrBorder(overlayWindow: OverlayWindow) -> None:
    """자동 배경 채우기나 스타일시트 없이 모든 픽셀이 투명한지 확인한다."""
    assert not overlayWindow.autoFillBackground()
    assert not overlayWindow.styleSheet()

    overlayWindow.resize(16, 16)
    image = overlayWindow.grab().toImage()
    assert not image.isNull()
    assert all(
        image.pixelColor(x, y).alpha() == 0
        for y in range(image.height())
        for x in range(image.width())
    )


def testIsIndependentTopLevelWindow(overlayWindow: OverlayWindow) -> None:
    """오버레이가 부모 위젯 없이 독립적인 최상위 창으로 생성되는지 확인한다."""
    assert overlayWindow.parentWidget() is None
    assert overlayWindow.isWindow()
