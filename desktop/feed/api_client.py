"""Qt 이벤트 루프에서 뉴스 서버의 상태를 조회한다."""

from dataclasses import dataclass
from datetime import datetime
from enum import Enum, auto

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

from shared.config import SERVER_URL
from shared.schemas import Health

HEALTH_TIMEOUT_MS = 3000


class HealthError(Enum):
    """서버 상태를 읽지 못한 이유."""

    CONNECTION = auto()
    TIMEOUT = auto()
    HTTP = auto()
    INVALID_RESPONSE = auto()


@dataclass(frozen=True, slots=True)
class HealthFailure:
    """상태 조회 실패와 서버에서 받은 HTTP 상태 코드."""

    kind: HealthError
    statusCode: int | None = None


type HealthResult = Health | HealthFailure


class HealthClient(QObject):
    """중복 요청 없이 서버 상태를 조회해 HealthResult를 전달한다."""

    completed = Signal(object)

    def __init__(
        self,
        baseUrl: str = SERVER_URL,
        parent: QObject | None = None,
        *,
        timeoutMs: int = HEALTH_TIMEOUT_MS,
    ) -> None:
        """기본 서버 주소나 목업 주소로 GET /health를 준비한다."""
        super().__init__(parent)
        self._url = QUrl(baseUrl)
        self._url.setPath(f"{self._url.path().rstrip('/')}/health")
        self._network = QNetworkAccessManager(self)
        self._network.finished.connect(self._finishRequest)
        self._reply: QNetworkReply | None = None
        self._timeout = QTimer(self)
        self._timeout.setSingleShot(True)
        self._timeout.setInterval(timeoutMs)
        self._timeout.timeout.connect(self._handleTimeout)

    def checkHealth(self) -> None:
        """진행 중인 조회가 없으면 새 요청을 시작한다."""
        if self._reply is not None:
            return
        request = QNetworkRequest(self._url)
        request.setRawHeader(b"Accept", b"application/json")
        request.setAttribute(
            QNetworkRequest.Attribute.RedirectPolicyAttribute,
            QNetworkRequest.RedirectPolicy.ManualRedirectPolicy,
        )
        self._reply = self._network.get(request)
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
            self.completed.emit(HealthFailure(HealthError.TIMEOUT))

    def _finishRequest(self, reply: QNetworkReply) -> None:
        reply.deleteLater()
        if reply is not self._reply:
            return
        self._reply = None
        self._timeout.stop()
        self.completed.emit(_readHealthResult(reply))


def _readHealthResult(reply: QNetworkReply) -> HealthResult:
    statusCode = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
    if statusCode is not None and not 200 <= statusCode < 300:
        return HealthFailure(HealthError.HTTP, statusCode)
    networkError = reply.error()
    if networkError in (
        QNetworkReply.NetworkError.TimeoutError,
        QNetworkReply.NetworkError.ProxyTimeoutError,
    ):
        return HealthFailure(HealthError.TIMEOUT)
    if networkError != QNetworkReply.NetworkError.NoError:
        return HealthFailure(HealthError.CONNECTION)

    try:
        health = Health.model_validate_json(bytes(reply.readAll()), strict=True)
        collectedAt = health.last_collected_at
        if collectedAt is not None and (
            not collectedAt.endswith("+09:00") or datetime.fromisoformat(collectedAt).tzinfo is None
        ):
            return HealthFailure(HealthError.INVALID_RESPONSE)
    except ValueError:
        return HealthFailure(HealthError.INVALID_RESPONSE)
    return health
