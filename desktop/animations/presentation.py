"""플립북과 오버레이의 진입, 이동, 퇴장 시점을 연결한다."""

from PySide6.QtCore import QAbstractAnimation, QObject, QVariantAnimation, Signal, Slot
from PySide6.QtGui import QCursor, QGuiApplication, QImage, QScreen

from desktop.animations.flipbook import FlipbookPlayer
from desktop.animations.motion import bottomEdgePosition
from desktop.overlay_window import OverlayWindow

DISPLAY_DURATION_MS = 20_000
FADE_IN_MS = 300
FADE_OUT_MS = 350
PRESENTATION_DURATION_MS = DISPLAY_DURATION_MS + FADE_OUT_MS


class OverlayPresentation(QObject):
    """기존 오버레이에서 프레임 재생과 화면 가장자리 이동을 관리한다."""

    finished = Signal()

    def __init__(self, overlay: OverlayWindow, parent: QObject) -> None:
        """하나의 프레임 재생기와 이동·퇴장 타임라인을 준비한다."""
        super().__init__(parent)
        self._overlay = overlay
        self._hasFrames = False
        self._screen: QScreen | None = None
        self._player = FlipbookPlayer(self)
        self._player.frameChanged.connect(self._applyFrame)
        self._timeline = QVariantAnimation(self)
        self._timeline.setDuration(PRESENTATION_DURATION_MS)
        self._timeline.setStartValue(0.0)
        self._timeline.setEndValue(float(PRESENTATION_DURATION_MS))
        self._timeline.valueChanged.connect(self._applyPresentation)
        self._timeline.finished.connect(self.finished)

    def setFrames(self, frames: tuple[QImage, ...]) -> None:
        """현재 재생을 멈추고 새 세트의 첫 프레임을 준비한다."""
        self.stop()
        self._hasFrames = True
        self._player.setFrames(frames)

    def useStaticImage(self) -> None:
        """현재 정지 이미지를 덮지 않고 기존 재생을 끝낸다."""
        self._hasFrames = False
        self.stop()

    def start(self) -> None:
        """새 표시 세션을 현재 포인터가 있는 화면에서 시작한다."""
        if not self._hasFrames or self._timeline.state() != QAbstractAnimation.State.Stopped:
            return
        self._screen = QGuiApplication.screenAt(QCursor.pos()) or self._overlay.screen()
        self._applyPresentation(0.0)
        self._timeline.start()
        self._player.start()

    def pause(self) -> None:
        """현재 프레임과 남은 표시 시간을 전체화면 동안 보존한다."""
        if self._timeline.state() == QAbstractAnimation.State.Running:
            self._timeline.pause()
        self._player.pause()

    def setHoverPaused(self, isHovered: bool) -> None:
        """카드를 읽는 동안 이동·퇴장을 보류하고 플립북을 유지한다."""
        state = self._timeline.state()
        if isHovered and state == QAbstractAnimation.State.Running:
            self._timeline.pause()
        elif not isHovered and state == QAbstractAnimation.State.Paused:
            self._timeline.resume()

    def resume(self) -> None:
        """숨기기 직전의 프레임과 이동 시점에서 표시를 이어간다."""
        if self._timeline.state() == QAbstractAnimation.State.Paused:
            self._applyPresentation(self._timeline.currentTime())
            self._timeline.resume()
            self._player.start()
        else:
            self.start()

    def stop(self) -> None:
        """프레임과 이동을 중단하고 다음 표시를 준비한다."""
        self._timeline.stop()
        self._player.stop()
        self._screen = None
        self._overlay.setWindowOpacity(1.0)

    @Slot(QImage)
    def _applyFrame(self, frame: QImage) -> None:
        """현재 프레임 세트가 유효할 때만 오버레이를 갱신한다."""
        if self._hasFrames:
            self._overlay.setFrame(frame)

    @Slot(object)
    def _applyPresentation(self, elapsed: float) -> None:
        """현재 작업 영역과 경과 시간에 맞춰 위치와 불투명도를 계산한다."""
        if self._screen not in QGuiApplication.screens():
            self._screen = self._overlay.screen()
        if self._screen is not None:
            position = bottomEdgePosition(
                self._screen.availableGeometry(),
                self._overlay.size(),
                elapsed / DISPLAY_DURATION_MS,
            )
            self._overlay.move(position)

        opacity = min(1.0, elapsed / FADE_IN_MS, (PRESENTATION_DURATION_MS - elapsed) / FADE_OUT_MS)
        self._overlay.setWindowOpacity(opacity)
