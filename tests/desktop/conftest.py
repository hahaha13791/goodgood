"""데스크톱 테스트에서 Qt 앱과 메인 창을 준비한다."""

from collections.abc import Callable, Iterator

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QEnterEvent, QMouseEvent
from PySide6.QtWidgets import QApplication

from desktop.main_window import MainWindow
from desktop.overlay_window import OverlayWindow


@pytest.fixture(scope="session")
def qtApp() -> QApplication:
    """테스트 세션에서 하나의 QApplication을 사용한다."""
    app = QApplication.instance()
    if app is None:
        return QApplication(["pytest", "-platform", "offscreen"])
    assert isinstance(app, QApplication)
    return app


@pytest.fixture
def mainWindow(qtApp: QApplication) -> Iterator[MainWindow]:
    """메인 창을 만들어 제공하고 테스트가 끝나면 닫는다."""
    window = MainWindow()
    yield window
    window.close()


@pytest.fixture
def hoverOverlay() -> Callable[[OverlayWindow], None]:
    """물리 커서를 움직이지 않고 오버레이에 진입한 뒤 포인터를 이동한다."""

    def hover(overlay: OverlayWindow) -> None:
        point = QPointF(20, 20)
        origin = QPointF(overlay.mapToGlobal(point.toPoint()))
        offset = QPointF(2, 0)
        QApplication.sendEvent(overlay, QEnterEvent(point, point, origin))
        QApplication.sendEvent(
            overlay,
            QMouseEvent(
                QEvent.Type.MouseMove,
                point + offset,
                origin + offset,
                Qt.MouseButton.NoButton,
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
            ),
        )

    return hover
