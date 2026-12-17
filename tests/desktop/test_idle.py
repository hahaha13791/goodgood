"""Windows 마지막 입력 조회의 시간 경계와 실패 처리를 검증한다."""

from unittest.mock import Mock

import pytest

from desktop.system import idle

_DWORD_RANGE = 1 << 32


@pytest.fixture
def windowsApi(monkeypatch: pytest.MonkeyPatch) -> tuple[Mock, Mock]:
    user32, kernel32 = Mock(), Mock()
    monkeypatch.setattr(idle, "_loadWindowsApi", lambda: (user32, kernel32))
    return user32, kernel32


@pytest.mark.parametrize(
    ("now", "lastInput", "expected"),
    (
        pytest.param(1_000_000, 1_000_000, False, id="just-active"),
        pytest.param(1_000_000, 700_001, False, id="below-five-minutes"),
        pytest.param(1_000_000, 700_000, True, id="exactly-five-minutes"),
        pytest.param(1_000_000, 699_999, True, id="above-five-minutes"),
        pytest.param(_DWORD_RANGE + 200, _DWORD_RANGE - 100, False, id="recent-across-wrap"),
        pytest.param(_DWORD_RANGE + 10_000, _DWORD_RANGE - 290_000, True, id="idle-across-wrap"),
        pytest.param(1_000_000, 1_000_001, None, id="future-input"),
        pytest.param(_DWORD_RANGE - 200, 10, None, id="future-across-wrap"),
        pytest.param(500_000, _DWORD_RANGE - 100, None, id="impossible-before-boot"),
        pytest.param(_DWORD_RANGE + _DWORD_RANGE // 2, 0, None, id="ambiguous-half-cycle"),
    ),
)
def test_input_idle_checks_threshold_and_tick_wrap(
    windowsApi: tuple[Mock, Mock], now: int, lastInput: int, expected: bool | None
) -> None:
    user32, kernel32 = windowsApi
    calls = []

    def readLastInput(pointer: object) -> bool:
        calls.append("input")
        info = pointer._obj
        assert info.cbSize == 8
        info.dwTime = lastInput
        return True

    def readCurrentTick() -> int:
        calls.append("clock")
        return now

    user32.GetLastInputInfo.side_effect = readLastInput
    kernel32.GetTickCount64.side_effect = readCurrentTick

    assert idle.isInputIdle() is expected
    assert calls == ["input", "clock"]


def test_windows_input_query_failure_returns_unknown(windowsApi: tuple[Mock, Mock]) -> None:
    user32, kernel32 = windowsApi
    user32.GetLastInputInfo.return_value = False

    assert idle.isInputIdle() is None
    kernel32.GetTickCount64.assert_not_called()


def test_windows_clock_exception_returns_unknown(windowsApi: tuple[Mock, Mock]) -> None:
    user32, kernel32 = windowsApi
    user32.GetLastInputInfo.return_value = True
    kernel32.GetTickCount64.side_effect = OSError("clock unavailable")

    assert idle.isInputIdle() is None


def test_unavailable_windows_api_returns_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(idle, "_loadWindowsApi", Mock(side_effect=OSError("DLL unavailable")))

    assert idle.isInputIdle() is None


def test_non_windows_does_not_load_windows_libraries(monkeypatch: pytest.MonkeyPatch) -> None:
    loadDll = Mock()
    monkeypatch.setattr(idle, "_IS_WINDOWS", False)
    monkeypatch.setattr(idle.ctypes, "WinDLL", loadDll, raising=False)
    idle._loadWindowsApi.cache_clear()
    try:
        assert idle.isInputIdle() is None
    finally:
        idle._loadWindowsApi.cache_clear()
    loadDll.assert_not_called()
