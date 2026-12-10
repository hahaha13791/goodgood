"""화면 선택지가 같은 장치를 식별하고 중복 이름을 구분하는지 확인한다."""

from dataclasses import dataclass, replace

from PySide6.QtCore import QRect

from desktop.system.displays import screenChoices


@dataclass(frozen=True)
class _ConnectedScreen:
    displayName: str
    left: int
    deviceSerial: str = ""

    def name(self) -> str:
        return self.displayName

    def manufacturer(self) -> str:
        return "Example"

    def model(self) -> str:
        return "Panel"

    def serialNumber(self) -> str:
        return self.deviceSerial

    def geometry(self) -> QRect:
        return QRect(self.left, 0, 640, 480)


def test_screen_id_keeps_serial_when_name_and_layout_change() -> None:
    initial = _ConnectedScreen("DISPLAY1", 0, "serial-a")
    moved = replace(initial, displayName="DISPLAY2", left=640)

    (initialChoice,) = screenChoices([initial], initial)
    (movedChoice,) = screenChoices([moved], moved)

    assert initialChoice.screenId == movedChoice.screenId
    assert "기본 모니터" in initialChoice.label


def test_same_model_with_different_names_keeps_id_after_peer_disconnects() -> None:
    left = _ConnectedScreen("DISPLAY1", 0)
    right = _ConnectedScreen("DISPLAY2", 640)

    leftChoice, rightChoice = screenChoices([right, left], left)
    (remainingChoice,) = screenChoices([right], right)

    assert leftChoice.screen is left
    assert leftChoice.screenId != rightChoice.screenId
    assert leftChoice.label != rightChoice.label
    assert rightChoice.screenId == remainingChoice.screenId


def test_identically_named_screens_have_distinct_ids_in_the_same_layout() -> None:
    left = _ConnectedScreen("DISPLAY", 0)
    right = _ConnectedScreen("DISPLAY", 640)

    before = screenChoices([left, right], left)
    after = screenChoices([right, left], right)

    assert len({choice.screenId for choice in before}) == 2
    assert {choice.screen: choice.screenId for choice in before} == {
        choice.screen: choice.screenId for choice in after
    }
