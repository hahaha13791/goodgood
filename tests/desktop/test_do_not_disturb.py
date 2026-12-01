"""전체화면 상태와 사용자의 일시정지 및 숨김이 충돌할 때의 정책을 확인한다."""

import pytest

from desktop.system.do_not_disturb import DoNotDisturbState


def test_fullscreen_hides_and_restores_a_visible_overlay_once() -> None:
    state = DoNotDisturbState()

    assert state.setFullscreen(True, isOverlayVisible=True) is False
    assert state.isFullscreen()
    assert not state.canShowOverlay()
    assert state.hasPendingRestore()

    assert state.setFullscreen(True, isOverlayVisible=False) is None
    assert state.hasPendingRestore()

    assert state.setFullscreen(False, isOverlayVisible=False) is True
    assert not state.isFullscreen()
    assert state.canShowOverlay()
    assert not state.hasPendingRestore()
    assert state.setFullscreen(False, isOverlayVisible=True) is None


def test_overlay_hidden_before_fullscreen_stays_hidden() -> None:
    state = DoNotDisturbState()

    assert state.setFullscreen(True, isOverlayVisible=False) is None
    assert not state.canShowOverlay()
    assert not state.hasPendingRestore()
    assert state.setFullscreen(False, isOverlayVisible=False) is None
    assert state.canShowOverlay()


def test_explicit_hide_cancels_pending_fullscreen_restore() -> None:
    state = DoNotDisturbState()

    assert state.setFullscreen(True, isOverlayVisible=True) is False
    state.cancelOverlayRestoration()
    state.cancelOverlayRestoration()

    assert not state.hasPendingRestore()
    assert state.setFullscreen(False, isOverlayVisible=False) is None


@pytest.mark.parametrize("isPausedBeforeFullscreen", (True, False), ids=("before", "during"))
def test_manual_pause_preserves_restore_of_the_existing_overlay(
    isPausedBeforeFullscreen: bool,
) -> None:
    state = DoNotDisturbState()
    if isPausedBeforeFullscreen:
        state.setNewsDisplayPaused(True)
        assert state.canShowOverlay()

    assert state.setFullscreen(True, isOverlayVisible=True) is False
    state.setNewsDisplayPaused(True)
    assert state.isNewsDisplayPaused()

    assert state.setFullscreen(False, isOverlayVisible=False) is True
    assert not state.hasPendingRestore()
    assert state.isNewsDisplayPaused()
    assert state.canShowOverlay()

    assert state.setFullscreen(False, isOverlayVisible=True) is None


def test_resuming_before_fullscreen_exit_keeps_pending_restore() -> None:
    state = DoNotDisturbState()

    assert state.setFullscreen(True, isOverlayVisible=True) is False
    state.setNewsDisplayPaused(True)
    assert state.hasPendingRestore()
    state.setNewsDisplayPaused(False)

    assert not state.canShowOverlay()
    assert state.setFullscreen(False, isOverlayVisible=False) is True


def test_fullscreen_exit_does_not_request_show_when_overlay_is_already_visible() -> None:
    state = DoNotDisturbState()

    assert state.setFullscreen(True, isOverlayVisible=True) is False
    assert state.setFullscreen(False, isOverlayVisible=True) is None
    assert not state.hasPendingRestore()
