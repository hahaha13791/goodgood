"""Qt의 HTTP 요청과 로컬 파일로 프레임 캐시의 흐름을 검증한다."""

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import QTimer, Signal
from PySide6.QtNetwork import QHostAddress, QTcpServer, QTcpSocket
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QApplication

from desktop.animations.frames import loadFrames
from desktop.feed.frame_cache import FrameCache, FrameError, FrameFailure
from shared.mock import MOCK_DIR
from shared.schemas import FRAME_COUNT

_MOCK_FRAMES = MOCK_DIR / "frames" / "06a87cd6e52b2d42"
_FRAME_FOLDER = "/frames/library/default_life/"


class FakeFrameServer(QTcpServer):
    """제어할 수 있는 응답을 반환하는 로컬 HTTP 서버."""

    requestReceived = Signal(bytes)

    def __init__(self) -> None:
        super().__init__()
        assert self.listen(QHostAddress.SpecialAddress.LocalHost)
        self.baseUrl = f"http://127.0.0.1:{self.serverPort()}"
        self.requests: list[bytes] = []
        self.response: Callable[[bytes], tuple[int, bytes] | None] = self.readFrame
        self.newConnection.connect(self._acceptConnection)

    @staticmethod
    def readFrame(path: bytes) -> tuple[int, bytes]:
        """요청한 이름의 정상 목업 PNG를 반환한다."""
        fileName = path.split(b"?", 1)[0].rsplit(b"/", 1)[1].decode("ascii")
        return 200, (_MOCK_FRAMES / fileName).read_bytes()

    def _acceptConnection(self) -> None:
        socket = self.nextPendingConnection()
        assert socket is not None
        socket.readyRead.connect(self._respond)

    def _respond(self) -> None:
        socket = self.sender()
        assert isinstance(socket, QTcpSocket)
        if b"\r\n\r\n" not in bytes(socket.peek(socket.bytesAvailable())):
            return
        method, path, _ = bytes(socket.readAll()).split(b"\r\n", 1)[0].split(b" ")
        assert method == b"GET"
        self.requests.append(path)
        self.requestReceived.emit(path)
        response = self.response(path)
        if response is None:
            return

        statusCode, body = response
        headers = (
            f"HTTP/1.1 {statusCode} Response\r\n"
            "Content-Type: image/png\r\n"
            "Connection: close\r\n"
            f"Content-Length: {len(body)}\r\n\r\n"
        )
        socket.write(headers.encode() + body)
        socket.disconnectFromHost()


@pytest.fixture
def frameServer(qtApp: QApplication) -> Iterator[FakeFrameServer]:
    """테스트 동안만 로컬 서버를 열어 둔다."""
    server = FakeFrameServer()
    yield server
    server.close()


def _result(completed: QSignalSpy) -> Path | FrameFailure:
    if not completed.count():
        assert completed.wait(5000)
    assert completed.count() == 1
    return completed.at(0)[0]


def test_download_coalesces_and_reuses_complete_cache(
    frameServer: FakeFrameServer, tmp_path: Path
) -> None:
    """하위 폴더를 보존하고 같은 경로에 대한 요청과 캐시 파일을 재사용한다."""
    cache = FrameCache(frameServer.baseUrl + "/?case=normal", tmp_path)
    completed = QSignalSpy(cache.completed)
    cache.prepareFrames(_FRAME_FOLDER)
    cache.prepareFrames(_FRAME_FOLDER)

    frameDir = _result(completed)
    assert isinstance(frameDir, Path) and len(loadFrames(frameDir)) == FRAME_COUNT
    assert frameServer.requests == [
        f"{_FRAME_FOLDER}frame_{index:02d}.png?case=normal".encode() for index in range(FRAME_COUNT)
    ]
    assert list(tmp_path.iterdir()) == [frameDir]

    anotherCache = FrameCache(frameServer.baseUrl, tmp_path)
    cached = QSignalSpy(anotherCache.completed)
    anotherCache.prepareFrames(_FRAME_FOLDER)
    assert _result(cached) == frameDir
    assert len(frameServer.requests) == FRAME_COUNT


def test_cache_identity_distinguishes_server_and_full_folder(
    frameServer: FakeFrameServer, tmp_path: Path
) -> None:
    """같은 마지막 폴더명이나 다른 서버에서 내려받은 프레임을 섞지 않는다."""
    results = []
    secondServer = FakeFrameServer()
    try:
        for baseUrl, folder in (
            (frameServer.baseUrl, _FRAME_FOLDER),
            (frameServer.baseUrl, "/frames/another/default_life/"),
            (secondServer.baseUrl, _FRAME_FOLDER),
        ):
            cache = FrameCache(baseUrl, tmp_path)
            completed = QSignalSpy(cache.completed)
            cache.prepareFrames(folder)
            result = _result(completed)
            assert isinstance(result, Path)
            results.append(result)
    finally:
        secondServer.close()

    assert len(set(results)) == 3
    assert len(frameServer.requests) == 2 * FRAME_COUNT
    assert len(secondServer.requests) == FRAME_COUNT


@pytest.mark.parametrize(
    ("badResponse", "expected"),
    (
        ((404, b""), FrameFailure(FrameError.HTTP, 404)),
        ((200, b"not a PNG"), FrameFailure(FrameError.INVALID_FRAME)),
        ((200, b""), FrameFailure(FrameError.INVALID_FRAME)),
        (None, FrameFailure(FrameError.TIMEOUT)),
    ),
)
def test_incomplete_set_is_removed_and_can_be_retried(
    frameServer: FakeFrameServer,
    tmp_path: Path,
    badResponse: tuple[int, bytes] | None,
    expected: FrameFailure,
) -> None:
    """중간 응답이 실패하면 일부 파일을 게시하지 않고 다음 요청으로 복구한다."""
    frameServer.response = lambda path: (
        badResponse if path.endswith(b"frame_03.png") else frameServer.readFrame(path)
    )
    cache = FrameCache(frameServer.baseUrl, tmp_path, timeoutMs=200)
    completed = QSignalSpy(cache.completed)
    timer = QTimer()
    processed = QSignalSpy(timer.timeout)
    timer.setSingleShot(True)
    timer.start(0)
    cache.prepareFrames(_FRAME_FOLDER)
    assert _result(completed) == expected
    assert processed.count() == 1
    assert list(tmp_path.iterdir()) == []

    frameServer.response = frameServer.readFrame
    retried = QSignalSpy(cache.completed)
    cache.prepareFrames(_FRAME_FOLDER)
    recovered = _result(retried)
    assert isinstance(recovered, Path) and len(loadFrames(recovered)) == FRAME_COUNT


@pytest.mark.parametrize(
    "folder",
    (
        "frames/abc/",
        "/frames/abc",
        "/frames/",
        "/frames/library/../",
        "/frames/library/%2e%2e/",
        "/frames/library%2fabc/",
        "/frames/library\\abc/",
        "https://example.com/frames/abc/",
        "//localhost/frames/abc/",
        "/frames/library?case=empty/",
    ),
)
def test_rejects_paths_outside_the_configured_frame_folder(
    frameServer: FakeFrameServer, tmp_path: Path, folder: str
) -> None:
    """다른 주소 혹은 잘못된 폴더를 네트워크 요청 전에 거부한다."""
    cache = FrameCache(frameServer.baseUrl, tmp_path)
    completed = QSignalSpy(cache.completed)
    cache.prepareFrames(folder)
    assert _result(completed) == FrameFailure(FrameError.INVALID_PATH)
    assert frameServer.requests == []


def test_cancelling_discards_staging_and_emits_only_the_new_result(
    frameServer: FakeFrameServer, tmp_path: Path
) -> None:
    """처리 중 요청을 취소하면 잠시 받은 파일이나 이전 결과가 남지 않는다."""
    frameServer.response = lambda path: (
        None if path.endswith(b"frame_01.png") else frameServer.readFrame(path)
    )
    cache = FrameCache(frameServer.baseUrl, tmp_path)
    completed = QSignalSpy(cache.completed)
    requests = QSignalSpy(frameServer.requestReceived)
    cache.prepareFrames(_FRAME_FOLDER)
    assert requests.wait(2000) and requests.wait(2000)
    assert len(frameServer.requests) == 2
    assert completed.count() == 0
    cache.cancel()
    assert list(tmp_path.iterdir()) == []

    frameServer.response = frameServer.readFrame
    cache.prepareFrames("/frames/another/default_life/")
    newResult = _result(completed)
    assert isinstance(newResult, Path)
    assert len(frameServer.requests) == FRAME_COUNT + 2
