"""사용자의 뉴스 일시정지와 전체화면으로 인한 오버레이 숨김 상태를 관리한다."""


class DoNotDisturbState:
    """오버레이 제어에 필요한 방해 금지 상태를 보관한다."""

    def __init__(self) -> None:
        """전체화면, 뉴스 갱신 일시정지, 자동 복구 대기 상태를 초기화한다."""
        self._isFullscreen = False
        self._isNewsDisplayPaused = False
        self._hasPendingRestore = False

    def isFullscreen(self) -> bool:
        """현재 전체화면에 따른 자동 숨김이 적용 중인지 반환한다."""
        return self._isFullscreen

    def canShowOverlay(self) -> bool:
        """사용자가 명시적으로 오버레이를 표시할 수 있는지 반환한다."""
        return not self._isFullscreen

    def isNewsDisplayPaused(self) -> bool:
        """사용자가 새 뉴스 이미지 갱신을 일시정지했는지 반환한다."""
        return self._isNewsDisplayPaused

    def setNewsDisplayPaused(self, isPaused: bool) -> None:
        """사용자의 일시정지 상태만 변경한다."""
        self._isNewsDisplayPaused = isPaused

    def hasPendingRestore(self) -> bool:
        """이번 전체화면 진입으로 숨긴 오버레이가 복구 후보인지 반환한다."""
        return self._hasPendingRestore

    def cancelOverlayRestoration(self) -> None:
        """사용자가 직접 숨긴 오버레이를 나중에 자동으로 표시하지 않는다."""
        self._hasPendingRestore = False

    def setFullscreen(self, isFullscreen: bool, isOverlayVisible: bool) -> bool | None:
        """실제 오버레이에 필요한 표시 여부를 반환한다. 변경할 필요가 없으면 None."""
        if self._isFullscreen == isFullscreen:
            return None

        self._isFullscreen = isFullscreen
        if isFullscreen:
            self._hasPendingRestore = isOverlayVisible
            return False if isOverlayVisible else None

        # 일시정지는 뉴스 갱신에만 적용하고 기존 오버레이는 복구한다.
        canRestoreOverlay = self._hasPendingRestore
        self._hasPendingRestore = False
        return True if canRestoreOverlay and not isOverlayVisible else None
