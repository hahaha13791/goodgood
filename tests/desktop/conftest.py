"""데스크톱 테스트에서 Qt 앱과 메인 창을 준비한다."""

from collections.abc import Iterator

import pytest
from PySide6.QtWidgets import QApplication

from desktop.main_window import MainWindow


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
