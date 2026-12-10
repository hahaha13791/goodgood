"""플립북과 오버레이의 진입, 이동, 퇴장 시점을 연결한다."""

from PySide6.QtCore import (
    QAbstractAnimation,
    QObject,
    QPoint,
    QRect,
    QVariantAnimation,
    Signal,
    Slot,
)
from PySide6.QtGui import QCursor, QGuiApplication, QImage, QScreen

from desktop.animations.flipbook import FlipbookPlayer
from desktop.animations.motion import roamingPosition
from desktop.overlay_window import OverlayWindow
from desktop.system.displays import screenChoices

DISPLAY_DURATION_MS = 20_000
FADE_IN_MS = 300
FADE_OUT_MS = 350
PRESENTATION_DURATION_MS = DISPLAY_DURATION_MS + FADE_OUT_MS


class OverlayPresentation(QObject):
    """기존 오버레이에서 프레임 재생과 작업 영역 안의 이동을 관리한다."""

    finished = Signal()
    workAreaChanged = Signal()

    def __init__(self, overlay: OverlayWindow, parent: QObject, *, screenId: str = "") -> None:
        """하나의 프레임 재생기와 이동·퇴장 타임라인을 준비한다."""
        super().__init__(parent)
        self._overlay = overlay
        self._hasFrames = False
        self._screenId = screenId
        self._screen: QScreen | None = None
        self._player = FlipbookPlayer(self)
        self._player.frameChanged.connect(self._applyFrame)
        self._timeline = QVariantAnimation(self)
        self._timeline.setDuration(PRESENTATION_DURATION_MS)
        self._timeline.setStartValue(0.0)
        self._timeline.setEndValue(float(PRESENTATION_DURATION_MS))
        self._timeline.valueChanged.connect(self._applyPresentation)
        self._timeline.finished.connect(self.finished)
        app = QGuiApplication.instance()
        if not isinstance(app, QGuiApplication):
            raise RuntimeError("오버레이의 화면 변경을 감지하려면 QGuiApplication이 필요합니다.")
        app.screenAdded.connect(self._refreshScreens)
        app.screenRemoved.connect(self._screenRemoved)
        app.primaryScreenChanged.connect(self._refreshScreens)

    def setScreenId(self, screenId: str) -> None:
        """다음 표시 화면을 설정하고 이미 표시 중이거나 일시정지한 창을 옮긴다."""
        if self._screenId == screenId:
            return
        self._screenId = screenId
        if self._hasActivePlacement():
            self._selectScreen(isUsingCursor=True)
            self._refreshPosition()

    def workArea(self) -> QRect | None:
        """오버레이와 기사 카드에 공통으로 사용할 논리 작업 영역을 반환한다."""
        return self._screen.availableGeometry() if self._screen is not None else None

    def setFrames(self, frames: tuple[QImage, ...]) -> None:
        """현재 재생을 멈추고 새 세트의 첫 프레임을 준비한다."""
        self.stop()
        self._hasFrames = True
        self._player.setFrames(frames)

    def useStaticImage(self) -> None:
        """현재 정지 이미지를 덮지 않고 기존 재생을 끝낸다."""
        self._hasFrames = False
        self._overlay.setFrameSizeLimit(None)
        self.stop()

    def start(self) -> None:
        """새 표시 세션을 선택 화면이나 현재 포인터가 있는 화면에서 시작한다."""
        if self._timeline.state() != QAbstractAnimation.State.Stopped:
            return
        if not self._hasFrames:
            if self._screenId:
                self._selectScreen()
                self._refreshPosition()
            return
        self._selectScreen(isUsingCursor=True)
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
        self._setScreen(None)
        self._overlay.setWindowOpacity(1.0)

    def _hasActivePlacement(self) -> bool:
        """숨겨진 일시정지 세션도 다음 표시를 위해 위치를 유지한다."""
        return (
            self._screen is not None
            or self._timeline.state() != QAbstractAnimation.State.Stopped
            or (self._overlay.isVisible() and self._overlay.hasFrame())
        )

    def _selectScreen(
        self, *, isUsingCursor: bool = False, removedScreen: QScreen | None = None
    ) -> None:
        """저장된 화면을 우선 찾고 연결이 없으면 현재 기본 화면을 선택한다."""
        screens = tuple(
            screen for screen in QGuiApplication.screens() if screen is not removedScreen
        )
        primary = QGuiApplication.primaryScreen()
        if primary not in screens:
            primary = screens[0] if screens else None
        if self._screenId:
            chosen = next(
                (
                    choice.screen
                    for choice in screenChoices(screens, primary)
                    if choice.screenId == self._screenId
                ),
                primary,
            )
        elif isUsingCursor:
            chosen = QGuiApplication.screenAt(QCursor.pos()) or self._overlay.screen()
        else:
            chosen = self._screen
        self._setScreen(chosen if chosen in screens else primary)

    def _setScreen(self, screen: QScreen | None) -> None:
        """선택한 화면의 작업 영역 변경만 지켜본다."""
        if self._screen is screen:
            return
        if self._screen is not None:
            self._screen.availableGeometryChanged.disconnect(self._refreshPosition)
        self._screen = screen
        if screen is not None:
            screen.availableGeometryChanged.connect(self._refreshPosition)

    @Slot()
    def _refreshScreens(self) -> None:
        """다시 연결한 선택 화면이나 새 기본 화면을 현재 표시 세션에 적용한다."""
        if self._hasActivePlacement() and (self._screenId or self._hasFrames):
            self._selectScreen()
            self._refreshPosition()

    @Slot(QScreen)
    def _screenRemoved(self, screen: QScreen) -> None:
        """분리 신호를 받은 화면은 현재 후보에서 즉시 제외한다."""
        if screen is self._screen or (
            self._hasActivePlacement() and (self._screenId or self._hasFrames)
        ):
            self._selectScreen(removedScreen=screen)
            self._refreshPosition()

    @Slot()
    def _refreshPosition(self) -> None:
        """남은 시간과 재생 상태를 바꾸지 않고 이미지와 카드 위치를 갱신한다."""
        elapsed = self._timeline.currentTime() if self._hasFrames else 0
        self._positionOverlay(elapsed)
        self.workAreaChanged.emit()

    @Slot(QImage)
    def _applyFrame(self, frame: QImage) -> None:
        """현재 프레임 세트가 유효할 때만 오버레이를 갱신한다."""
        if self._hasFrames:
            self._overlay.setFrame(frame)

    @Slot(object)
    def _applyPresentation(self, elapsed: float) -> None:
        """현재 작업 영역과 경과 시간에 맞춰 위치와 불투명도를 계산한다."""
        self._positionOverlay(elapsed)
        opacity = min(1.0, elapsed / FADE_IN_MS, (PRESENTATION_DURATION_MS - elapsed) / FADE_OUT_MS)
        self._overlay.setWindowOpacity(opacity)

    def _positionOverlay(self, elapsed: float) -> None:
        workArea = self.workArea()
        if workArea is None or workArea.isEmpty():
            return
        if self._hasFrames:
            self._overlay.setFrameSizeLimit(workArea.size())
            position = roamingPosition(
                workArea, self._overlay.size(), elapsed / DISPLAY_DURATION_MS
            )
        else:
            position = QPoint(
                workArea.x(),
                workArea.y() + max(0, workArea.height() - self._overlay.height()),
            )
        self._overlay.move(position)
