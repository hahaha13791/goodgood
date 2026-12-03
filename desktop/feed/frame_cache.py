"""서버 프레임을 완전한 세트 단위로 내려받고 로컬에서 재사용한다."""

import logging
from dataclasses import dataclass
from enum import Enum, auto
from hashlib import sha256
from pathlib import Path
from shutil import rmtree
from tempfile import TemporaryDirectory
from urllib.parse import unquote

from PySide6.QtCore import QLockFile, QObject, QTimer, QUrl, Signal
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

from desktop.animations.frames import loadFrames
from desktop.feed.api_client import serverRequest
from shared.schemas import FRAME_COUNT

FRAME_TIMEOUT_MS = 3000
_MAX_FRAME_BYTES = 2 * 1024 * 1024
_FRAME_PREFIX = "/frames/"
_FRAME_NAMES = tuple(f"frame_{index:02d}.png" for index in range(FRAME_COUNT))
_LOGGER = logging.getLogger(__name__)


class FrameError(Enum):
    """프레임 세트를 준비하지 못한 이유."""

    INVALID_PATH = auto()
    HTTP = auto()
    CONNECTION = auto()
    TIMEOUT = auto()
    INVALID_FRAME = auto()
    CACHE = auto()


@dataclass(frozen=True, slots=True)
class FrameFailure:
    """프레임 준비 실패와 서버에서 받은 HTTP 상태 코드."""

    kind: FrameError
    statusCode: int | None = None


@dataclass(slots=True)
class _Download:
    folder: str
    target: Path
    staging: TemporaryDirectory[str]
    index: int = 0


class FrameCache(QObject):
    """비동기 요청으로 검증된 프레임 폴더 또는 FrameFailure를 반환한다."""

    completed = Signal(object)

    def __init__(
        self,
        baseUrl: str,
        cacheDir: Path,
        parent: QObject | None = None,
        *,
        timeoutMs: int = FRAME_TIMEOUT_MS,
    ) -> None:
        """서버별 프레임 캐시와 프레임 하나의 응답 제한 시간을 설정한다."""
        super().__init__(parent)
        self._baseUrl = QUrl(baseUrl, QUrl.ParsingMode.StrictMode)
        self._baseUrl.setFragment(None)
        self._cacheDir = cacheDir
        self._network = QNetworkAccessManager(self)
        self._network.finished.connect(self._finishReply)
        self._timeout = QTimer(self)
        self._timeout.setSingleShot(True)
        self._timeout.setInterval(timeoutMs)
        self._timeout.timeout.connect(self._onTimeout)
        self._download: _Download | None = None
        self._reply: QNetworkReply | None = None

    def prepareFrames(self, framesUrl: str) -> None:
        """검증된 캐시를 재사용하거나 새 프레임 세트를 내려받는다."""
        folder = _frameFolder(framesUrl)
        if self._download is not None and self._download.folder == folder:
            return
        self.cancel()
        if (
            folder is None
            or self._baseUrl.scheme() not in {"http", "https"}
            or not self._baseUrl.isValid()
            or not self._baseUrl.host()
        ):
            self.completed.emit(FrameFailure(FrameError.INVALID_PATH))
            return

        # 기사 ID가 달라도 서버와 전체 frame_dir이 같으면 같은 세트다.
        identity = QUrl(self._baseUrl)
        identity.setPath(folder)
        identity.setQuery(None)
        identity.setUserInfo(None)
        target = self._cacheDir / sha256(bytes(identity.toEncoded())).hexdigest()
        try:
            if _hasValidFrames(target):
                self.completed.emit(target)
                return
            self._cacheDir.mkdir(parents=True, exist_ok=True)
            staging = TemporaryDirectory(
                dir=self._cacheDir, prefix=".frames-", ignore_cleanup_errors=True
            )
        except OSError as error:
            _LOGGER.warning("프레임 캐시를 준비하지 못했습니다. %s", error)
            self._fail(FrameError.CACHE)
            return
        self._download = _Download(folder, target, staging)
        self._requestFrame()

    def cancel(self) -> None:
        """대기 중인 응답과 미완성 파일을 정리하고 결과를 알리지 않는다."""
        self._timeout.stop()
        pending, self._download = self._download, None
        reply, self._reply = self._reply, None
        if reply is not None:
            reply.abort()
        if pending is not None:
            try:
                pending.staging.cleanup()
            except OSError as error:
                _LOGGER.warning("임시 프레임을 정리하지 못했습니다. %s", error)

    def _requestFrame(self) -> None:
        pending = self._download
        assert pending is not None
        url = QUrl(self._baseUrl)
        url.setPath(pending.folder + _FRAME_NAMES[pending.index])
        reply = self._network.get(serverRequest(url, b"image/png"))
        self._reply = reply
        reply.setReadBufferSize(_MAX_FRAME_BYTES + 1)
        reply.readyRead.connect(self._checkResponseSize)
        self._timeout.start()

    def _checkResponseSize(self) -> None:
        if self._reply is not None and self._reply.bytesAvailable() > _MAX_FRAME_BYTES:
            self._fail(FrameError.INVALID_FRAME)

    def _onTimeout(self) -> None:
        if self._reply is not None:
            self._fail(FrameError.TIMEOUT)

    def _fail(self, error: FrameError, statusCode: int | None = None) -> None:
        self.cancel()
        self.completed.emit(FrameFailure(error, statusCode))

    def _finishReply(self, reply: QNetworkReply) -> None:
        reply.deleteLater()
        if reply is not self._reply:
            return
        self._reply = None
        self._timeout.stop()
        statusCode = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
        error = reply.error()
        if statusCode is not None and statusCode != 200:
            self._fail(FrameError.HTTP, statusCode)
        elif error in (
            QNetworkReply.NetworkError.TimeoutError,
            QNetworkReply.NetworkError.ProxyTimeoutError,
        ):
            self._fail(FrameError.TIMEOUT)
        elif error != QNetworkReply.NetworkError.NoError:
            self._fail(FrameError.CONNECTION)
        else:
            self._writeFrame(bytes(reply.readAll()))

    def _writeFrame(self, data: bytes) -> None:
        pending = self._download
        assert pending is not None
        if not data or len(data) > _MAX_FRAME_BYTES:
            self._fail(FrameError.INVALID_FRAME)
            return
        stagingDir = Path(pending.staging.name)
        try:
            (stagingDir / _FRAME_NAMES[pending.index]).write_bytes(data)
        except OSError as error:
            _LOGGER.warning("임시 프레임을 저장하지 못했습니다. %s", error)
            self._fail(FrameError.CACHE)
            return
        pending.index += 1
        if pending.index < FRAME_COUNT:
            self._requestFrame()
        else:
            self._publishFrames(stagingDir, pending.target)

    def _publishFrames(self, stagingDir: Path, target: Path) -> None:
        try:
            if not _hasValidFrames(stagingDir):
                self._fail(FrameError.INVALID_FRAME)
                return
            lock = QLockFile(str(target.with_suffix(".lock")))
            if lock.tryLock(0):
                try:
                    if not _hasValidFrames(target):
                        if target.is_symlink() or target.is_file():
                            target.unlink()
                        elif target.is_dir():
                            rmtree(target)
                        stagingDir.rename(target)
                finally:
                    lock.unlock()
            elif not _hasValidFrames(target):
                self._fail(FrameError.CACHE)
                return
        except OSError as error:
            _LOGGER.warning("프레임 캐시를 저장하지 못했습니다. %s", error)
            self._fail(FrameError.CACHE)
            return
        self.cancel()
        self.completed.emit(target)


def _hasValidFrames(directory: Path) -> bool:
    if directory.is_symlink():
        return False
    try:
        loadFrames(directory)
    except (FileNotFoundError, NotADirectoryError, ValueError):
        return False
    return True


def _frameFolder(framesUrl: str) -> str | None:
    """서버가 준 상대 폴더만 받고 숨겨진 경로 구분자를 배제한다."""
    if not framesUrl.startswith(_FRAME_PREFIX) or not framesUrl.endswith("/"):
        return None
    folder = framesUrl[len(_FRAME_PREFIX) : -1]
    try:
        parts = [unquote(part, errors="strict") for part in folder.split("/")]
    except UnicodeDecodeError:
        return None
    if any(
        part in {"", ".", ".."}
        or any(char in "/\\?#%" or ord(char) < 32 or ord(char) == 127 for char in part)
        for part in parts
    ):
        return None
    return _FRAME_PREFIX + "/".join(parts) + "/"
