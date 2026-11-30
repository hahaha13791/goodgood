"""사진 받기(fetch.py): 저장소 경로 읽기, 내려받기, 받지 않는 주소 거르기."""

import functools
import json
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import pytest
from PIL import Image

from image_pipeline import generate
from image_pipeline.context import StageError
from image_pipeline.processors import fetch
from shared.mock import MOCK_DIR
from shared.schemas import PipelineInput

PHOTOS_DIR = MOCK_DIR / "photos"
SNOWMAN_PATH = "shared/mock/photos/snowman.jpg"
TIMEOUT_SEC = 5


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        pass


class EdgeHandler(QuietHandler):
    """목업 사진 폴더 + 일부러 이상하게 답하는 주소 몇 개."""

    def do_GET(self):
        if self.path == "/page.html":
            self._send(200, "text/html; charset=utf-8", b"<html>not a photo</html>")
        elif self.path == "/slow.jpg":
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.end_headers()
            try:
                for _ in range(40):  # 0.1초마다 1바이트씩, 4초 동안
                    self.wfile.write(b"x")
                    self.wfile.flush()
                    time.sleep(0.1)
            except OSError:
                pass  # 받는 쪽이 먼저 끊음
        elif self.path == "/redirect-ok":
            self._redirect("/snowman.jpg")
        elif self.path == "/redirect-ftp":
            self._redirect("ftp://example.com/a.jpg")
        else:
            super().do_GET()

    def _send(self, status, contentType, body):
        self.send_response(status)
        self.send_header("Content-Type", contentType)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _redirect(self, location):
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.end_headers()


# conftest가 실제 내려받기 함수를 바꿔 끼우기 전의 원래 함수 (주소 형식 오류 시험용)
REAL_HTTP_GET = fetch._httpGet


@pytest.fixture
def photoServer():
    """목업 사진 폴더를 내 컴퓨터(127.0.0.1)에서 내려받을 수 있게 띄운다."""
    handler = functools.partial(EdgeHandler, directory=str(PHOTOS_DIR))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)


def loadBadUrlCases() -> list[tuple[str, str]]:
    """엣지 키트 schema_gap 중 image_url이 잘못된 경우."""
    rows = json.loads((MOCK_DIR / "edge" / "schema_gap_cases.json").read_text(encoding="utf-8"))
    return [
        (row["case"], row["payload"]["image_url"])
        for row in rows
        if row["model"] == "PipelineInput" and row["case"].startswith("image_url_")
    ]


BAD_URL_CASES = loadBadUrlCases()


def test_reads_repo_relative_path():
    photo = fetch.fetchPhoto(SNOWMAN_PATH, TIMEOUT_SEC)

    assert isinstance(photo, Image.Image)
    assert photo.size == (640, 480)


def test_edge_kit_has_five_bad_urls():
    """엣지 키트가 바뀌어 잘못된 주소 케이스가 빠지면 알 수 있게."""
    assert {imageUrl for _, imageUrl in BAD_URL_CASES} == {
        "../secret.jpg",
        "C:/Users/USER/a.jpg",
        "file:///etc/passwd",
        "ftp://example.com/a.jpg",
        "",
    }


@pytest.mark.parametrize(("caseName", "imageUrl"), BAD_URL_CASES, ids=[c for c, _ in BAD_URL_CASES])
def test_bad_url_is_no_image(caseName, imageUrl):
    with pytest.raises(StageError) as errorInfo:
        fetch.fetchPhoto(imageUrl, TIMEOUT_SEC)

    assert errorInfo.value.reason == "no_image"


def test_missing_local_file_is_no_image():
    with pytest.raises(StageError) as errorInfo:
        fetch.fetchPhoto("shared/mock/photos/not_here.jpg", TIMEOUT_SEC)

    assert errorInfo.value.reason == "no_image"


def test_downloads_from_http(photoServer):
    photo = fetch.fetchPhoto(f"{photoServer}/snowman.jpg", TIMEOUT_SEC)

    assert photo.size == (640, 480)


def test_http_404_is_no_image(photoServer):
    with pytest.raises(StageError) as errorInfo:
        fetch.fetchPhoto(f"{photoServer}/not_here.jpg", TIMEOUT_SEC)

    assert errorInfo.value.reason == "no_image"


def test_internet_is_blocked_in_tests():
    """conftest가 127.0.0.1 밖 주소를 막는지 확인한다. 실제로 나가지 않는다."""
    with pytest.raises(StageError) as errorInfo:
        fetch.fetchPhoto("https://example.com/a.jpg", TIMEOUT_SEC)

    assert errorInfo.value.reason == "no_image"


@pytest.mark.parametrize("source", ["http", "local"])
def test_photo_over_max_size_is_bad_image(source, photoServer, monkeypatch):
    # snowman.jpg는 약 17KB라서 제한을 0.01MB(약 10KB)로 낮추면 넘는다.
    config = {**fetch.loadPipelineConfig(), "max_photo_mb": 0.01}
    monkeypatch.setattr(fetch, "loadPipelineConfig", lambda: config)
    imageUrl = f"{photoServer}/snowman.jpg" if source == "http" else SNOWMAN_PATH

    with pytest.raises(StageError) as errorInfo:
        fetch.fetchPhoto(imageUrl, TIMEOUT_SEC)

    assert errorInfo.value.reason == "bad_image"


def test_no_time_left_is_no_image(photoServer):
    with pytest.raises(StageError) as errorInfo:
        fetch.fetchPhoto(f"{photoServer}/snowman.jpg", 0)

    assert errorInfo.value.reason == "no_image"


# ── 오류·엣지: 주소와 파일

# 연결을 시도하기 전에 주소 형식에서 걸리는 것들이라 실제 인터넷에 나가지 않는다.
MALFORMED_URLS = [
    "http://",
    "https://[::1",
    "http://\x00x.com/a.jpg",
    "http://" + "a" * 300 + ".com/a.jpg",
]


@pytest.mark.parametrize(
    "imageUrl", MALFORMED_URLS, ids=["no-host", "bad-ipv6", "nul", "long-label"]
)
def test_malformed_http_url_is_no_image(imageUrl, monkeypatch):
    monkeypatch.setattr(fetch, "_httpGet", REAL_HTTP_GET)

    with pytest.raises(StageError) as errorInfo:
        fetch.fetchPhoto(imageUrl, TIMEOUT_SEC)

    assert errorInfo.value.reason == "no_image"


@pytest.mark.parametrize(
    "imageUrl",
    ["shared/mock/photos/\x00.jpg", "shared/mock/photos", "   "],
    ids=["nul", "directory", "spaces"],
)
def test_unreadable_local_path_is_no_image(imageUrl):
    with pytest.raises(StageError) as errorInfo:
        fetch.fetchPhoto(imageUrl, TIMEOUT_SEC)

    assert errorInfo.value.reason == "no_image"


def test_html_response_is_no_image(photoServer):
    with pytest.raises(StageError) as errorInfo:
        fetch.fetchPhoto(f"{photoServer}/page.html", TIMEOUT_SEC)

    assert errorInfo.value.reason == "no_image"


def test_slow_trickle_download_stops_at_total_time(photoServer):
    startTime = time.monotonic()

    with pytest.raises(StageError) as errorInfo:
        fetch.fetchPhoto(f"{photoServer}/slow.jpg", 0.5)

    assert errorInfo.value.reason == "no_image"
    assert time.monotonic() - startTime < 2  # 서버는 4초 동안 보내지만 0.5초 근처에서 끊는다


def test_redirect_to_photo_is_followed(photoServer):
    photo = fetch.fetchPhoto(f"{photoServer}/redirect-ok", TIMEOUT_SEC)

    assert photo.size == (640, 480)


def test_redirect_to_other_scheme_is_no_image(photoServer):
    with pytest.raises(StageError) as errorInfo:
        fetch.fetchPhoto(f"{photoServer}/redirect-ftp", TIMEOUT_SEC)

    assert errorInfo.value.reason == "no_image"


def test_too_many_pixels_is_bad_image(monkeypatch):
    # snowman.jpg는 640x480(약 0.3메가픽셀)이라 0.1메가픽셀 제한을 넘는다.
    config = {**fetch.loadPipelineConfig(), "max_photo_megapixels": 0.1}
    monkeypatch.setattr(fetch, "loadPipelineConfig", lambda: config)

    with pytest.raises(StageError) as errorInfo:
        fetch.fetchPhoto(SNOWMAN_PATH, TIMEOUT_SEC)

    assert errorInfo.value.reason == "bad_image"


@pytest.mark.parametrize("cut", ["half", "header-only", "empty"])
def test_truncated_file_is_bad_image(cut):
    data = (PHOTOS_DIR / "snowman.jpg").read_bytes()
    data = {"half": data[: len(data) // 2], "header-only": data[:20], "empty": b""}[cut]

    with pytest.raises(StageError) as errorInfo:
        fetch.decodePhoto(data)

    assert errorInfo.value.reason == "bad_image"


def test_generate_saves_input_image(tmp_path):
    pipelineInput = PipelineInput(id="06a87cd6e52b2d42", category="life", image_url=SNOWMAN_PATH)

    meta = generate(pipelineInput, framesDir=tmp_path / "frames", debugDir=tmp_path / "debug")

    with Image.open(tmp_path / "debug" / meta.id / "01_input.png") as image:
        assert image.size == (640, 480)


def test_generate_downloads_photo(photoServer, tmp_path):
    pipelineInput = PipelineInput(
        id="06a87cd6e52b2d42", category="life", image_url=f"{photoServer}/snowman.jpg"
    )

    meta = generate(pipelineInput, framesDir=tmp_path / "frames", debugDir=tmp_path / "debug")

    assert (tmp_path / "debug" / meta.id / "01_input.png").is_file()
