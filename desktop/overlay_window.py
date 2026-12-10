"""데스크톱 앱의 투명 오버레이 창."""

from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QCloseEvent, QHideEvent, QImage, QPainter, QPaintEvent, QShowEvent
from PySide6.QtWidgets import QWidget


class OverlayWindow(QWidget):
    """부모 위젯 없이 생성되는 투명한 최상위 창."""

    visibilityChanged = Signal(bool)
    frameAvailabilityChanged = Signal()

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
        self._frameSizeLimit: QSize | None = None
        self._closed = False

    def closeIfNeeded(self) -> None:
        """숨겨진 오버레이도 닫되, 이미 처리한 닫기 요청은 반복하지 않는다."""
        if not self._closed:
            self.close()

    def closeEvent(self, event: QCloseEvent) -> None:
        """Qt가 직접 닫는 경우에도 종료 처리가 완료되었음을 기록한다."""
        super().closeEvent(event)
        self._closed = event.isAccepted()

    def showEvent(self, event: QShowEvent) -> None:
        """다음 닫기 요청을 받을 수 있게 하고 실제 표시 상태를 알린다."""
        super().showEvent(event)
        self._closed = False
        self.visibilityChanged.emit(self.isVisible())

    def hideEvent(self, event: QHideEvent) -> None:
        """오버레이를 숨겼을 때 실제 표시 상태를 알린다."""
        super().hideEvent(event)
        self.visibilityChanged.emit(self.isVisible())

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

        self.setFrame(image)

    def setFrame(self, image: QImage) -> None:
        """디코딩된 프레임을 같은 오버레이에 그린다."""
        hasPreviousFrame = self.hasFrame()
        self._image = image
        self._resizeToFrame()
        self.update()
        if hasPreviousFrame != self.hasFrame():
            self.frameAvailabilityChanged.emit()

    def setFrameSizeLimit(self, sizeLimit: QSize | None) -> None:
        """재생 중인 프레임이 작업 영역보다 크면 비율을 유지해 줄인다."""
        if self._frameSizeLimit == sizeLimit:
            return
        self._frameSizeLimit = sizeLimit
        if self.hasFrame():
            self._resizeToFrame()

    def _resizeToFrame(self) -> None:
        size = self._image.size()
        sizeLimit = self._frameSizeLimit
        if sizeLimit is not None and size.boundedTo(sizeLimit) != size:
            size = size.scaled(sizeLimit, Qt.AspectRatioMode.KeepAspectRatio)
        if self.size() != size:
            self.resize(size)

    def hasFrame(self) -> bool:
        """표시할 이미지가 준비되어 있는지 반환한다."""
        return not self._image.isNull()

    def clearFrame(self) -> None:
        """다음 표시가 준비될 때까지 이전 뉴스 이미지를 지운다."""
        if not self.hasFrame():
            return
        self._image = QImage()
        self.update()
        self.frameAvailabilityChanged.emit()

    def paintEvent(self, event: QPaintEvent) -> None:
        """현재 이미지를 오버레이에 그린다."""
        if not self.hasFrame():
            return

        with QPainter(self) as painter:
            # 투명한 픽셀도 새 이미지 값으로 덮어써 이전 이미지가 비치지 않게 한다.
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
            painter.setRenderHint(
                QPainter.RenderHint.SmoothPixmapTransform, self.size() != self._image.size()
            )
            painter.drawImage(self.rect(), self._image)
