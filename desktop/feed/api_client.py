"""Qt 이벤트 루프에서 뉴스 서버에 비동기 요청을 보낸다."""

from dataclasses import dataclass
from datetime import datetime
from enum import Enum, auto

from PySide6.QtCore import QObject, QTimer, QUrl, Signal, Slot
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

from shared.config import SERVER_URL
from shared.schemas import EventIn, Health, NextItem

HEALTH_TIMEOUT_MS = 3000
NEWS_TIMEOUT_MS = 5000


class ApiError(Enum):
    """서버 응답을 처리하지 못한 이유."""

    CONNECTION = auto()
    TIMEOUT = auto()
    HTTP = auto()
    INVALID_RESPONSE = auto()


@dataclass(frozen=True, slots=True)
class ApiFailure:
    """요청 실패와 서버에서 받은 HTTP 상태 코드."""

    kind: ApiError
    statusCode: int | None = None


# 설정 팝업에서 사용하던 P7 타입 이름도 기존과 같이 제공한다.
HealthError = ApiError
HealthFailure = ApiFailure
type HealthResult = Health | ApiFailure
type NextResult = NextItem | ApiFailure | None


def serverEndpoint(baseUrl: str, path: str) -> QUrl:
    """서버 주소의 접두 경로와 목업 쿼리를 유지하며 API 경로를 붙인다."""
    url = QUrl(baseUrl)
    url.setPath(f"{url.path().rstrip('/')}{path}")
    return url


def serverRequest(url: QUrl, accept: bytes = b"application/json") -> QNetworkRequest:
    """자동 리디렉션 없이 요청하도록 설정한다."""
    request = QNetworkRequest(url)
    request.setRawHeader(b"Accept", accept)
    request.setAttribute(
        QNetworkRequest.Attribute.RedirectPolicyAttribute,
        QNetworkRequest.RedirectPolicy.ManualRedirectPolicy,
    )
    return request


class _JsonClient(QObject):
    """한 번에 JSON 요청 하나를 관리하고 Qt 신호로 그 결과를 전달한다."""

    completed = Signal(object)

    def __init__(
        self,
        url: QUrl,
        parent: QObject | None,
        timeoutMs: int,
    ) -> None:
        """공통 요청 타이머와 네트워크 관리자 하나를 준비한다."""
        super().__init__(parent)
        self._url = url
        self._network = QNetworkAccessManager(self)
        self._network.finished.connect(self._finishRequest)
        self._reply: QNetworkReply | None = None
        self._timeout = QTimer(self)
        self._timeout.setSingleShot(True)
        self._timeout.setInterval(timeoutMs)
        self._timeout.timeout.connect(self._handleTimeout)

    def _get(self) -> None:
        """진행 중인 요청이 없으면 새 조회를 시작한다."""
        if self._reply is not None:
            return
        self._reply = self._network.get(serverRequest(self._url))
        self._timeout.start()

    def cancel(self) -> None:
        """진행 중인 조회를 중단하고 해당 결과는 전달하지 않는다."""
        if self._reply is None:
            return
        reply = self._reply
        self._reply = None
        self._timeout.stop()
        reply.abort()

    def _handleTimeout(self) -> None:
        if self._reply is not None:
            self.cancel()
            self.completed.emit(ApiFailure(ApiError.TIMEOUT))

    def _finishRequest(self, reply: QNetworkReply) -> None:
        reply.deleteLater()
        if reply is not self._reply:
            return
        self._reply = None
        self._timeout.stop()
        self.completed.emit(self._readResult(reply))

    def _readResult(self, reply: QNetworkReply) -> HealthResult | NextResult:
        """완료된 응답을 각 API의 결과로 읽는다."""
        raise NotImplementedError


class HealthClient(_JsonClient):
    """중복 요청 없이 서버 상태를 조회해 HealthResult를 전달한다."""

    def __init__(
        self,
        baseUrl: str = SERVER_URL,
        parent: QObject | None = None,
        *,
        timeoutMs: int = HEALTH_TIMEOUT_MS,
    ) -> None:
        """기본 서버 주소나 목업 주소로 GET /health를 준비한다."""
        super().__init__(serverEndpoint(baseUrl, "/health"), parent, timeoutMs)

    def checkHealth(self) -> None:
        """서버 상태를 조회한다."""
        self._get()

    def _readResult(self, reply: QNetworkReply) -> HealthResult:
        failure = readRequestFailure(reply)
        if failure is not None:
            return failure

        try:
            health = Health.model_validate_json(bytes(reply.readAll()), strict=True)
            collectedAt = health.last_collected_at
            if collectedAt is not None and (
                not collectedAt.endswith("+09:00")
                or datetime.fromisoformat(collectedAt).tzinfo is None
            ):
                return ApiFailure(ApiError.INVALID_RESPONSE)
        except ValueError:
            return ApiFailure(ApiError.INVALID_RESPONSE)
        return health


class NewsClient(_JsonClient):
    """표시할 기사 하나를 조회하며 204는 기사 없음으로 전달한다."""

    def __init__(
        self,
        baseUrl: str = SERVER_URL,
        parent: QObject | None = None,
        *,
        timeoutMs: int = NEWS_TIMEOUT_MS,
    ) -> None:
        """기본 서버 주소나 목업 주소로 GET /next를 준비한다."""
        super().__init__(serverEndpoint(baseUrl, "/next"), parent, timeoutMs)

    def fetchNext(self) -> None:
        """표시할 기사를 조회한다."""
        self._get()

    def _readResult(self, reply: QNetworkReply) -> NextResult:
        failure = readRequestFailure(reply, (200, 204))
        if failure is not None:
            return failure
        if reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute) == 204:
            return None
        try:
            return NextItem.model_validate_json(bytes(reply.readAll()), strict=True)
        except ValueError:
            return ApiFailure(ApiError.INVALID_RESPONSE)


class EventClient(QObject):
    """표시 흐름과 독립적으로 기사 이벤트를 전송한다."""

    completed = Signal(object, object)

    def __init__(
        self,
        baseUrl: str = SERVER_URL,
        parent: QObject | None = None,
        *,
        timeoutMs: int = NEWS_TIMEOUT_MS,
    ) -> None:
        """공통 서버 주소와 POST /events 응답 제한 시간을 설정한다."""
        super().__init__(parent)
        self._url = serverEndpoint(baseUrl, "/events")
        self._timeoutMs = timeoutMs
        self._network = QNetworkAccessManager(self)
        self._network.finished.connect(self._finishRequest)
        self._events: dict[QNetworkReply, EventIn] = {}

    def sendEvent(self, event: EventIn) -> None:
        """전송을 시작하고 결과를 기다리는 동안 UI와 스케줄을 유지한다."""
        request = serverRequest(self._url)
        request.setHeader(QNetworkRequest.KnownHeaders.ContentTypeHeader, "application/json")
        request.setTransferTimeout(self._timeoutMs)
        reply = self._network.post(request, event.model_dump_json().encode())
        self._events[reply] = event

    def cancel(self) -> None:
        """종료 시 진행 중인 이벤트를 조용히 중단한다."""
        replies = tuple(self._events)
        self._events.clear()
        for reply in replies:
            reply.abort()

    @Slot(QNetworkReply)
    def _finishRequest(self, reply: QNetworkReply) -> None:
        reply.deleteLater()
        event = self._events.pop(reply, None)
        if event is not None:
            self.completed.emit(event, readRequestFailure(reply, (204,)))


def readRequestFailure(
    reply: QNetworkReply, acceptedStatuses: tuple[int, ...] | None = None
) -> ApiFailure | None:
    """HTTP 상태와 Qt 네트워크 오류를 공통 요청 실패로 변환한다."""
    statusCode = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
    if statusCode is not None:
        isAccepted = (
            200 <= statusCode < 300 if acceptedStatuses is None else statusCode in acceptedStatuses
        )
        if not isAccepted:
            return ApiFailure(ApiError.HTTP, statusCode)
    networkError = reply.error()
    if networkError in (
        QNetworkReply.NetworkError.TimeoutError,
        QNetworkReply.NetworkError.ProxyTimeoutError,
    ):
        return ApiFailure(ApiError.TIMEOUT)
    if networkError != QNetworkReply.NetworkError.NoError:
        return ApiFailure(ApiError.CONNECTION)
    return None
