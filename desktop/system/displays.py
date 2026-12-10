"""연결된 모니터를 저장 가능한 화면 선택지로 만든다."""

import json
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from hashlib import sha256

from PySide6.QtGui import QScreen

_WINDOWS_DISPLAY_PREFIX = r"\\.\DISPLAY"


@dataclass(frozen=True)
class ScreenChoice:
    """설정 파일의 식별자와 현재 연결된 화면, 설정에서 보여 줄 이름이다."""

    screenId: str
    screen: QScreen
    label: str


def _identity(screen: QScreen) -> tuple[str, ...]:
    manufacturer = screen.manufacturer().strip().casefold()
    model = screen.model().strip().casefold()
    serial = screen.serialNumber().strip().casefold()
    if serial:
        return ("serial", manufacturer, model, serial)
    return ("name", manufacturer, model, screen.name().strip().casefold())


def _label(screen: QScreen) -> str:
    displayName = screen.name().strip()
    if displayName.startswith(_WINDOWS_DISPLAY_PREFIX):
        displayName = f"디스플레이 {displayName.removeprefix(_WINDOWS_DISPLAY_PREFIX)}"
    return screen.model().strip() or displayName or "모니터"


def screenChoices(screens: Sequence[QScreen], primary: QScreen | None) -> tuple[ScreenChoice, ...]:
    """일련번호가 있으면 우선 사용하고, 기본 모니터를 목록 위에 둔다."""
    # 같은 장치 정보만 읽히는 화면은 연결 순서가 바뀌어도 좌표로 구분한다.
    screens = sorted(screens, key=lambda screen: (screen.geometry().getRect(), screen.name()))
    entries = [(screen, _identity(screen), _label(screen)) for screen in screens]
    identityCounts = Counter(identity for _, identity, _ in entries)
    labelCounts = Counter(label for _, _, label in entries)
    identityOccurrences: Counter[tuple[str, ...]] = Counter()
    labelOccurrences: Counter[str] = Counter()
    choices = []
    for screen, identity, label in entries:
        if identityCounts[identity] > 1:
            identityOccurrences[identity] += 1
            identity = (*identity, str(identityOccurrences[identity]))
        if labelCounts[label] > 1:
            labelOccurrences[label] += 1
            label = f"{label} {labelOccurrences[label]}"
        if screen == primary:
            label += " (기본 모니터)"
        screenId = sha256(json.dumps(identity, ensure_ascii=True).encode("ascii")).hexdigest()
        choices.append(ScreenChoice(screenId, screen, label))
    return tuple(sorted(choices, key=lambda choice: choice.screen != primary))
