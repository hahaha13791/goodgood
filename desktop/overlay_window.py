"""데스크톱 앱의 투명 오버레이 창."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget


class OverlayWindow(QWidget):
    """부모 위젯 없이 생성되는 투명한 최상위 창."""

    def __init__(self) -> None:
        """이미 생성된 QApplication에서 테두리 없는 투명 창을 초기화한다."""
        super().__init__(None, Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
