"""Qt 네트워크를 쓰는 뉴스 API 조회를 로컬 HTTP 응답으로 검증한다."""

from collections.abc import Iterator

import pytest
from PySide6.QtCore import QTimer, Signal
from PySide6.QtNetwork import QHostAddress, QTcpServer, QTcpSocket
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QApplication

from desktop.feed.api_client import (
    ApiError,
    ApiFailure,
    EventClient,
    HealthClient,
    HealthError,
    HealthFailure,
    HealthResult,
    NewsClient,
    NextResult,
)
from shared.schemas import EventIn, Health, NextItem


class FakeHealthServer(QTcpServer):
    """받은 HTTP 요청을 알리고 테스트가 정한 응답을 보낸다."""

    requestReceived = Signal(bytes)

    def __init__(self) -> None:
        """로컬에서 사용 가능한 포트로 시작한다."""
        super().__init__()
        self.statusCode = 200
        self.body: bytes | None = b'{"ok":true}'
        assert self.listen(QHostAddress.SpecialAddress.LocalHost)
        self.baseUrl = f"http://127.0.0.1:{self.serverPort()}"
        self.newConnection.connect(self._acceptConnection)

    def _acceptConnection(self) -> None:
        socket = self.nextPendingConnection()
        assert socket is not None
        socket.readyRead.connect(self._respond)

    def _respond(self) -> None:
        socket = self.sender()
        assert isinstance(socket, QTcpSocket)
        if b"\r\n\r\n" not in bytes(socket.peek(socket.bytesAvailable())):
            return
        self.requestReceived.emit(bytes(socket.readAll()).split(b"\r\n", 1)[0])
        if self.body is not None:
            headers = (
                f"HTTP/1.1 {self.statusCode} Response\r\n"
                "Content-Type: application/json\r\n"
                "Connection: close\r\n"
                f"Content-Length: {len(self.body)}\r\n\r\n"
            )
            socket.write(headers.encode() + self.body)
            socket.disconnectFromHost()


@pytest.fixture
def healthServer(qtApp: QApplication) -> Iterator[FakeHealthServer]:
    """Qt 테스트 동안만 HTTP 포트를 연다."""
    server = FakeHealthServer()
    yield server
    server.close()


def getResult(completed: QSignalSpy) -> HealthResult | NextResult:
    """비동기 응답이 한 번만 도착했는지 확인한다."""
    if not completed.count():
        assert completed.wait(5000)
    assert completed.count() == 1
    return completed.at(0)[0]


@pytest.mark.parametrize(
    ("body", "expected"),
    (
        (
            b'{"ok": true, "last_collected_at":"2026-11-24T19:20:00+09:00"}',
            Health(ok=True, last_collected_at="2026-11-24T19:20:00+09:00"),
        ),
        (b'{"ok":true,"last_collected_at":null}', Health(ok=True)),
        (b'{"ok":true}', Health(ok=True)),
        (b'{"ok":false,"last_collected_at":null}', Health(ok=False)),
    ),
)
def test_decodes_health_with_or_without_collection_time(
    healthServer: FakeHealthServer, body: bytes, expected: Health
) -> None:
    """정상·이상 상태와 수집 시각 유무를 공통 모델에 보존한다."""
    healthServer.body = body
    client = HealthClient(healthServer.baseUrl + "/?case=health_uncollected")
    requests = QSignalSpy(healthServer.requestReceived)
    completed = QSignalSpy(client.completed)
    client.checkHealth()

    assert getResult(completed) == expected
    assert requests.at(0) == [b"GET /health?case=health_uncollected HTTP/1.1"]


@pytest.mark.parametrize(
    "body",
    (
        b"bad JSON",
        b"[]",
        b'{"last_collected_at":null}',
        b'{"ok":"yes"}',
        b'{"ok":1}',
        b'{"ok":true,"last_collected_at":"2026-11-24T10:20:00Z"}',
        b'{"ok":true,"last_collected_at":"2026-02-30T19:20:00+09:00"}',
        b'{"ok":true,"last_collected_at":"2026-11-24+09:00"}',
    ),
)
def test_rejects_invalid_health_payloads(healthServer: FakeHealthServer, body: bytes) -> None:
    """잘못된 JSON, bool을 대신한 값, 규격에 어긋난 시각을 거부한다."""
    healthServer.body = body
    client = HealthClient(healthServer.baseUrl)
    completed = QSignalSpy(client.completed)
    client.checkHealth()

    assert getResult(completed) == HealthFailure(HealthError.INVALID_RESPONSE)


def test_reports_an_http_status_instead_of_parsing_its_body(healthServer: FakeHealthServer) -> None:
    """HTTP 오류를 연결 오류나 본문 오류와 구분한다."""
    healthServer.statusCode = 503
    healthServer.body = b"not JSON"
    client = HealthClient(healthServer.baseUrl)
    completed = QSignalSpy(client.completed)
    client.checkHealth()

    assert getResult(completed) == HealthFailure(HealthError.HTTP, 503)


def test_reports_connection_failure(healthServer: FakeHealthServer) -> None:
    """응답을 받기 전에 연결이 끊기면 연결 오류를 전달한다."""

    def dropConnection() -> None:
        socket = healthServer.nextPendingConnection()
        assert socket is not None
        socket.abort()

    healthServer.newConnection.disconnect()
    healthServer.newConnection.connect(dropConnection)
    client = HealthClient(healthServer.baseUrl)
    completed = QSignalSpy(client.completed)
    client.checkHealth()

    assert getResult(completed) == HealthFailure(HealthError.CONNECTION)


def test_timeout_leaves_the_qt_event_loop_running(healthServer: FakeHealthServer) -> None:
    """응답이 없어도 Qt 이벤트를 처리하고 정해진 시간에 조회를 종료한다."""
    healthServer.body = None
    client = HealthClient(healthServer.baseUrl, timeoutMs=100)
    completed = QSignalSpy(client.completed)
    timer = QTimer()
    processed = QSignalSpy(timer.timeout)
    timer.setSingleShot(True)
    timer.start(0)
    client.checkHealth()

    assert completed.count() == 0
    assert getResult(completed) == HealthFailure(HealthError.TIMEOUT)
    assert processed.count() == 1


def test_deduplicates_requests_and_cancels_without_a_result(healthServer: FakeHealthServer) -> None:
    """한 번만 조회하고, 취소한 요청은 다음 결과를 덮어쓰지 않는다."""
    healthServer.body = None
    client = HealthClient(healthServer.baseUrl)
    completed = QSignalSpy(client.completed)
    requests = QSignalSpy(healthServer.requestReceived)
    client.checkHealth()
    client.checkHealth()
    assert requests.wait(2000)
    client.cancel()
    assert completed.count() == 0

    healthServer.body = b'{"ok":false}'
    client.checkHealth()
    assert getResult(completed) == Health(ok=False)
    assert requests.count() == 2


def test_next_returns_a_validated_item_from_configured_server(
    healthServer: FakeHealthServer,
) -> None:
    """공통 스키마의 기사를 파싱하고 목업용 쿼리도 전달한다."""
    article = NextItem(
        id="0123456789abcdef",
        category="life",
        title="새 기사",
        summary="본문 요약",
        url="https://example.com/article",
        frames_url="/frames/library/default_life/",
    )
    healthServer.body = article.model_dump_json().encode()
    client = NewsClient(healthServer.baseUrl + "/?case=normal")
    requests = QSignalSpy(healthServer.requestReceived)
    completed = QSignalSpy(client.completed)
    client.fetchNext()

    assert getResult(completed) == article
    assert requests.at(0) == [b"GET /next?case=normal HTTP/1.1"]


@pytest.mark.parametrize(
    ("statusCode", "body", "expected"),
    (
        (204, b"", None),
        (503, b"", ApiFailure(ApiError.HTTP, 503)),
        (200, b"{invalid", ApiFailure(ApiError.INVALID_RESPONSE)),
        (200, b'{"id":12}', ApiFailure(ApiError.INVALID_RESPONSE)),
    ),
)
def test_next_distinguishes_empty_and_failed_responses(
    healthServer: FakeHealthServer, statusCode: int, body: bytes, expected: NextResult
) -> None:
    """204 응답, HTTP 오류, JSON 및 모델 오류를 구분한다."""
    healthServer.statusCode = statusCode
    healthServer.body = body
    client = NewsClient(healthServer.baseUrl)
    completed = QSignalSpy(client.completed)
    client.fetchNext()

    assert getResult(completed) == expected


def test_next_timeout_keeps_qt_responsive(healthServer: FakeHealthServer) -> None:
    """응답이 늦어도 Qt 타이머가 실행되고 타임아웃을 보고한다."""
    healthServer.body = None
    client = NewsClient(healthServer.baseUrl, timeoutMs=100)
    completed = QSignalSpy(client.completed)
    timer = QTimer()
    processed = QSignalSpy(timer.timeout)
    timer.setSingleShot(True)
    timer.start(0)
    client.fetchNext()

    assert getResult(completed) == ApiFailure(ApiError.TIMEOUT)
    assert processed.count() == 1


@pytest.mark.parametrize(
    ("statusCode", "expected"),
    ((204, None), (503, ApiFailure(ApiError.HTTP, 503))),
)
def test_event_client_reports_success_or_failure_asynchronously(
    healthServer: FakeHealthServer, statusCode: int, expected: ApiFailure | None
) -> None:
    """같은 주소의 POST /events가 204 또는 전송 오류를 신호로 반환한다."""
    healthServer.statusCode = statusCode
    healthServer.body = b""
    client = EventClient(healthServer.baseUrl + "/?case=events_error")
    event = EventIn(id="0123456789abcdef", event="shown")
    requests = QSignalSpy(healthServer.requestReceived)
    completed = QSignalSpy(client.completed)
    client.sendEvent(event)

    assert completed.count() == 0
    assert completed.wait(5000)
    assert completed.at(0) == [event, expected]
    assert requests.at(0) == [b"POST /events?case=events_error HTTP/1.1"]
