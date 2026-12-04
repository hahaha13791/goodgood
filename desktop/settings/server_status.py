"""설정 팝업이 열린 동안 뉴스 서버 상태를 갱신한다."""

from datetime import datetime

from PySide6.QtCore import Qt, QTimer, Slot
from PySide6.QtGui import QHideEvent, QShowEvent
from PySide6.QtWidgets import QFormLayout, QGroupBox, QLabel, QWidget

from desktop.feed.api_client import HealthClient, HealthError, HealthResult
from shared.schemas import Health

_REFRESH_INTERVAL_MS = 30_000
_ERROR_MESSAGES = {
    HealthError.CONNECTION: "서버 연결 오류",
    HealthError.TIMEOUT: "서버 응답 시간 초과",
    HealthError.HTTP: "서버 응답 오류",
    HealthError.INVALID_RESPONSE: "잘못된 서버 응답",
}


class SettingsStatus(QGroupBox):
    """연결 결과와 마지막 뉴스 수집 시각을 표시한다."""

    def __init__(self, serverUrl: str, parent: QWidget) -> None:
        """서버 상태 필드와 응답 후 다음 조회를 예약하는 타이머를 준비한다."""
        super().__init__("서버 상태", parent)
        self._status = QLabel(self)
        self._status.setObjectName("serverStatus")
        self._status.setProperty("statusTone", "pending")
        self._lastCollectedAt = QLabel(self)
        self._lastCollectedAt.setObjectName("lastCollectedAt")
        self._lastCollectedAt.setWordWrap(True)
        layout = QFormLayout(self)
        layout.addRow("연결 상태", self._status)
        layout.setAlignment(self._status, Qt.AlignmentFlag.AlignLeft)
        layout.addRow("마지막 뉴스 수집", self._lastCollectedAt)

        self._client = HealthClient(serverUrl, self)
        self._client.completed.connect(self._displayResult)
        self._refreshTimer = QTimer(self)
        self._refreshTimer.setSingleShot(True)
        self._refreshTimer.setInterval(_REFRESH_INTERVAL_MS)
        self._refreshTimer.timeout.connect(self._client.checkHealth)

    def showEvent(self, event: QShowEvent) -> None:
        """팝업을 열 때 이전 표시 대신 현재 서버 상태를 바로 확인한다."""
        super().showEvent(event)
        self._setStatus("확인 중…", "pending")
        self._lastCollectedAt.setText("—")
        self._client.checkHealth()

    def hideEvent(self, event: QHideEvent) -> None:
        """팝업이 닫히거나 숨겨지면 예약과 진행 중인 조회를 중단한다."""
        self._refreshTimer.stop()
        self._client.cancel()
        super().hideEvent(event)

    @Slot(object)
    def _displayResult(self, result: HealthResult) -> None:
        """보이는 팝업에 최신 결과를 반영하고 다음 확인을 예약한다."""
        if not self.isVisible():
            return

        if isinstance(result, Health):
            if result.ok:
                self._setStatus("정상", "healthy")
            else:
                self._setStatus("서버 상태 이상", "unhealthy")
            collectedAt = result.last_collected_at
            self._lastCollectedAt.setText(
                datetime.fromisoformat(collectedAt).strftime("%Y.%m.%d %H:%M KST")
                if collectedAt is not None
                else "아직 수집 기록 없음"
            )
        else:
            statusText = _ERROR_MESSAGES[result.kind]
            if result.statusCode is not None:
                statusText += f" (HTTP {result.statusCode})"
            self._setStatus(statusText, "unhealthy")
            self._lastCollectedAt.setText("확인할 수 없음")

        self._refreshTimer.start()

    def _setStatus(self, text: str, tone: str) -> None:
        self._status.setText(text)
        if self._status.property("statusTone") != tone:
            self._status.setProperty("statusTone", tone)
            # 동적 속성이 바뀌었을 때 현재 상태의 스타일을 다시 적용한다.
            style = self._status.style()
            style.unpolish(self._status)
            style.polish(self._status)
            self._status.update()
