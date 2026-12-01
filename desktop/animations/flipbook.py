"""미리 불러온 프레임을 고정 속도로 반복 재생한다."""

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QImage

from shared.schemas import FRAME_COUNT, FRAME_FPS

_MILLISECONDS_PER_SECOND = 1000


class FlipbookPlayer(QObject):
    """Qt 타이머 하나로 오버레이에 표시할 프레임을 내보낸다."""

    frameChanged = Signal(QImage)

    def __init__(self, parent: QObject | None = None) -> None:
        """프레임을 기다리는 상태에서 타이머와 변경 신호를 준비한다."""
        super().__init__(parent)
        self._frames: tuple[QImage, ...] = ()
        self._frameIndex = 0
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setInterval(_MILLISECONDS_PER_SECOND // FRAME_FPS)
        self._timer.timeout.connect(self._advanceFrame)

    def setFrames(self, frames: tuple[QImage, ...]) -> None:
        """온전한 프레임 세트로 교체하고 첫 프레임을 즉시 내보낸다."""
        if len(frames) != FRAME_COUNT or any(frame.isNull() for frame in frames):
            raise ValueError(f"재생할 이미지 {FRAME_COUNT}장이 필요합니다.")

        self._timer.stop()
        self._frames = frames
        self._frameIndex = 0
        self.frameChanged.emit(frames[0])

    def isPlaying(self) -> bool:
        """다음 프레임으로 이동하는 타이머가 작동 중인지 반환한다."""
        return self._timer.isActive()

    def start(self) -> None:
        """현재 프레임부터 재생을 시작하거나 이어간다."""
        if self._frames and not self.isPlaying():
            self._timer.start()

    def pause(self) -> None:
        """현재 프레임을 유지하고 다음 프레임으로 이동하지 않는다."""
        self._timer.stop()

    def stop(self) -> None:
        """재생을 중지하고 다음 재생을 위해 첫 프레임으로 돌아간다."""
        self._timer.stop()
        if self._frameIndex != 0:
            self._frameIndex = 0
            self.frameChanged.emit(self._frames[0])

    @Slot()
    def _advanceFrame(self) -> None:
        """타이머가 작동 중이면 다음 프레임을 내보내고 마지막에서 반복한다."""
        if not self.isPlaying():
            return

        self._frameIndex = (self._frameIndex + 1) % len(self._frames)
        self.frameChanged.emit(self._frames[self._frameIndex])
