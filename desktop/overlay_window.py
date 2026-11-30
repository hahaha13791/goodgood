"""데스크톱 앱의 투명 오버레이 창."""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPainter, QPaintEvent
from PySide6.QtWidgets import QWidget


class OverlayWindow(QWidget):
    """부모 위젯 없이 생성되는 투명한 최상위 창."""

    def __init__(self) -> None:
        """이미 생성된 QApplication에서 포커스를 받지 않는 투명 창을 초기화한다."""
        windowFlags = (
            Qt.WindowType.Window
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        super().__init__(None, windowFlags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._image = QImage()

    def setImage(self, imagePath: str | Path) -> None:
        """파일의 이미지를 원본 크기로 표시하고, 읽기 실패 시 기존 이미지를 유지한다.

        Raises:
            FileNotFoundError: 지정한 파일이 존재하지 않을 때.
            OSError: 권한 문제 등으로 파일을 읽을 수 없을 때.
            ValueError: 경로에 널 문자가 있거나 이미지 데이터를 디코딩할 수 없을 때.
        """
        path = Path(imagePath)
        image = QImage.fromData(path.read_bytes())
        if image.isNull():
            raise ValueError(f"손상되었거나 지원하지 않는 이미지입니다: {path}")

        self._image = image
        self.resize(image.size())
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        """현재 이미지를 오버레이에 그린다."""
        if self._image.isNull():
            return

        with QPainter(self) as painter:
            # 투명한 픽셀도 새 이미지 값으로 덮어써 이전 이미지가 비치지 않게 한다.
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
            painter.drawImage(0, 0, self._image)
