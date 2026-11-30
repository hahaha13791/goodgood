"""데스크톱 앱의 기본 창."""

from PySide6.QtWidgets import QMainWindow

WINDOW_TITLE = "뉴스 시각화"
WINDOW_SIZE = (800, 600)


class MainWindow(QMainWindow):
    """뉴스 시각화 앱의 메인 창."""

    def __init__(self) -> None:
        """메인 창의 기본 제목과 크기를 설정한다."""
        super().__init__()
        self.setWindowTitle(WINDOW_TITLE)
        self.resize(*WINDOW_SIZE)
