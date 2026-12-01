"""사용자의 뉴스 일시정지와 전체화면으로 인한 오버레이 숨김 상태를 관리한다."""


class DoNotDisturbState:
    """오버레이 제어에 필요한 방해 금지 상태를 보관한다."""

    def __init__(self) -> None:
        self._fullscreen = False
        self._newsDisplayPaused = False
        self._restoreOverlay = False

    def isFullscreen(self) -> bool:
        """현재 전체화면에 따른 자동 숨김이 적용 중인지 반환한다."""
        return self._fullscreen

    def canShowOverlay(self) -> bool:
        """사용자가 명시적으로 오버레이를 표시할 수 있는지 반환한다."""
        return not self._fullscreen

    def isNewsDisplayPaused(self) -> bool:
        """사용자가 새 뉴스 이미지 갱신을 일시정지했는지 반환한다."""
        return self._newsDisplayPaused

    def setNewsDisplayPaused(self, paused: bool) -> None:
        """사용자의 일시정지 상태만 변경한다."""
        self._newsDisplayPaused = paused

    def hasPendingRestore(self) -> bool:
        """이번 전체화면 진입으로 숨긴 오버레이가 복구 후보인지 반환한다."""
        return self._restoreOverlay

    def cancelOverlayRestoration(self) -> None:
        """사용자가 직접 숨긴 오버레이를 나중에 자동으로 표시하지 않는다."""
        self._restoreOverlay = False

    def setFullscreen(self, fullscreen: bool, overlayVisible: bool) -> bool | None:
        """실제 오버레이에 필요한 표시 여부를 반환한다. 변경할 필요가 없으면 None."""
        if self._fullscreen == fullscreen:
            return None

        self._fullscreen = fullscreen
        if fullscreen:
            self._restoreOverlay = overlayVisible
            return False if overlayVisible else None

        restoreOverlay = self._restoreOverlay and not self._newsDisplayPaused
        self._restoreOverlay = False
        return True if restoreOverlay and not overlayVisible else None
