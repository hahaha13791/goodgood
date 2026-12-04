"""설정 팝업 서버 상태가 요청 수명과 결과를 올바르게 반영하는지 검증한다."""

from collections.abc import Callable, Iterator

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QColor, QPalette
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QVBoxLayout

from desktop.feed.api_client import HealthError, HealthFailure, HealthResult
from desktop.settings import server_status
from desktop.settings.server_status import SettingsStatus
from shared.mock import MOCK_SERVER_URL
from shared.schemas import Health

_COLLECTED_AT = "2026-12-02T09:00:00+09:00"


class FakeHealthClient(QObject):
    """조회와 취소 횟수를 기록하며 원하는 시점에 결과를 전달한다."""

    requested = Signal()
    completed = Signal(object)

    def __init__(self, baseUrl: str, parent: QObject | None = None) -> None:
        """그룹이 전달한 목업 주소를 확인한다."""
        super().__init__(parent)
        assert baseUrl == MOCK_SERVER_URL
        self.cancelCount = 0

    def checkHealth(self) -> None:
        """요청 시점을 알린다."""
        self.requested.emit()

    def cancel(self) -> None:
        """닫을 때 미완료 요청 취소가 전달되는지 기록한다."""
        self.cancelCount += 1


@pytest.fixture
def statusDialog(
    qtApp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Callable[[], tuple[QDialog, SettingsStatus, FakeHealthClient]]]:
    """응답 시점을 제어할 수 있는 설정 상태 그룹을 실제 대화 상자에 설치한다."""
    dialogs: list[QDialog] = []
    monkeypatch.setattr(server_status, "HealthClient", FakeHealthClient)

    def create() -> tuple[QDialog, SettingsStatus, FakeHealthClient]:
        dialog = QDialog()
        status = SettingsStatus(MOCK_SERVER_URL, dialog)
        QVBoxLayout(dialog).addWidget(status)
        client = status.findChild(FakeHealthClient)
        assert client is not None
        dialogs.append(dialog)
        return dialog, status, client

    yield create
    for dialog in dialogs:
        dialog.close()


def _labels(status: SettingsStatus) -> tuple[str, str]:
    """사용자에게 표시된 상태와 마지막 수집 시각을 읽는다."""
    state = status.findChild(QLabel, "serverStatus")
    collectedAt = status.findChild(QLabel, "lastCollectedAt")
    assert state is not None and collectedAt is not None
    return state.text(), collectedAt.text()


@pytest.mark.parametrize(
    ("result", "expected"),
    (
        (Health(ok=True, last_collected_at=_COLLECTED_AT), ("정상", "2026.12.02 09:00 KST")),
        (Health(ok=True, last_collected_at=None), ("정상", "아직 수집 기록 없음")),
        (Health(ok=False, last_collected_at=None), ("서버 상태 이상", "아직 수집 기록 없음")),
        (HealthFailure(HealthError.CONNECTION), ("서버 연결 오류", "확인할 수 없음")),
        (HealthFailure(HealthError.TIMEOUT), ("서버 응답 시간 초과", "확인할 수 없음")),
        (HealthFailure(HealthError.HTTP, 503), ("서버 응답 오류 (HTTP 503)", "확인할 수 없음")),
        (HealthFailure(HealthError.INVALID_RESPONSE), ("잘못된 서버 응답", "확인할 수 없음")),
    ),
    ids=("healthy", "uncollected", "unhealthy", "connection", "timeout", "http", "invalid"),
)
def test_server_status_displays_health_result_and_collection_time(
    statusDialog: Callable[[], tuple[QDialog, SettingsStatus, FakeHealthClient]],
    result: HealthResult,
    expected: tuple[str, str],
) -> None:
    """정상과 응답·연결 실패를 구분하고 수집 시각을 KST로 표시한다."""
    dialog, status, client = statusDialog()
    requests = QSignalSpy(client.requested)
    assert requests.count() == 0

    dialog.show()
    assert _labels(status)[0] == "확인 중…"
    assert requests.count() == 1
    client.completed.emit(result)

    assert _labels(status) == expected


def test_server_status_style_follows_connection_changes(
    statusDialog: Callable[[], tuple[QDialog, SettingsStatus, FakeHealthClient]],
) -> None:
    """조회 중, 오류, 정상 안내에 각각 해당하는 상태 스타일을 다시 그린다."""
    dialog, status, client = statusDialog()
    dialog.setStyleSheet(
        'QLabel[statusTone="pending"] { color: #445566; }'
        'QLabel[statusTone="unhealthy"] { color: #883322; }'
        'QLabel[statusTone="healthy"] { color: #226644; }'
    )
    label = status.findChild(QLabel, "serverStatus")
    assert label is not None

    dialog.show()
    assert label.palette().color(QPalette.ColorRole.WindowText) == QColor("#445566")

    client.completed.emit(HealthFailure(HealthError.CONNECTION))
    assert label.palette().color(QPalette.ColorRole.WindowText) == QColor("#883322")

    client.completed.emit(Health(ok=True, last_collected_at=None))
    assert label.palette().color(QPalette.ColorRole.WindowText) == QColor("#226644")

    dialog.hide()
    dialog.show()
    assert label.palette().color(QPalette.ColorRole.WindowText) == QColor("#445566")


def test_server_status_polls_only_after_completion_and_recovers(
    statusDialog: Callable[[], tuple[QDialog, SettingsStatus, FakeHealthClient]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """느린 요청은 중복하지 않고 실패가 끝난 뒤 다시 조회해 정상 상태로 복구한다."""
    monkeypatch.setattr(server_status, "_REFRESH_INTERVAL_MS", 20)
    dialog, status, client = statusDialog()
    requests = QSignalSpy(client.requested)
    dialog.show()
    assert requests.count() == 1
    QTest.qWait(60)
    assert requests.count() == 1

    client.completed.emit(HealthFailure(HealthError.CONNECTION))
    assert _labels(status)[0] == "서버 연결 오류"
    assert requests.count() == 1
    assert requests.wait(1000)
    assert requests.count() == 2
    QTest.qWait(60)
    assert requests.count() == 2

    client.completed.emit(Health(ok=True, last_collected_at=None))
    assert _labels(status) == ("정상", "아직 수집 기록 없음")

    dialog.close()
    QTest.qWait(60)
    assert requests.count() == 2


def test_server_status_cancels_on_close_and_ignores_old_completion(
    statusDialog: Callable[[], tuple[QDialog, SettingsStatus, FakeHealthClient]],
) -> None:
    """닫힌 팝업의 늦은 응답을 무시하고 다시 연 팝업은 새로 조회한다."""
    oldDialog, oldStatus, oldClient = statusDialog()
    oldDialog.show()
    oldDialog.close()
    labelsAfterClose = _labels(oldStatus)
    assert oldClient.cancelCount == 1

    newDialog, newStatus, newClient = statusDialog()
    requests = QSignalSpy(newClient.requested)
    newDialog.show()
    assert requests.count() == 1

    oldClient.completed.emit(Health(ok=True, last_collected_at=_COLLECTED_AT))
    assert _labels(oldStatus) == labelsAfterClose
    assert _labels(newStatus)[0] == "확인 중…"
    newClient.completed.emit(HealthFailure(HealthError.CONNECTION))
    assert _labels(newStatus)[0] == "서버 연결 오류"
