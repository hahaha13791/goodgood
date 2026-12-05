"""사진 받기(fetch.py): 저장소 경로 읽기, 내려받기, 받지 않는 주소 거르기."""

import functools
import io
import ipaddress
import json
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageEnhance

from image_pipeline import generate, generator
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
        elif self.path == "/redirect-out":
            self._redirect("http://example.com/a.jpg")
        elif self.path == "/redirect-internal":
            self._redirect("http://127.0.0.2/a.jpg")
        elif self.path == "/redirect-loop":
            self._redirect("/redirect-loop")
        elif self.path == "/slow-redirect":
            time.sleep(0.4)
            self._redirect("/slow-redirect")
        elif self.path == "/slow-headers":
            self._trickle(b"HTTP/1.1 200 OK\r\nX-Slow: " + b"a" * 40)
        elif self.path == "/hang":
            time.sleep(3)  # 아무것도 보내지 않고 붙잡고 있음
        else:
            super().do_GET()

    def _trickle(self, data):
        """헤더부터 0.1초에 1바이트씩 보낸다."""
        try:
            for byte in data:
                self.wfile.write(bytes([byte]))
                self.wfile.flush()
                time.sleep(0.1)
        except OSError:
            pass  # 받는 쪽이 먼저 끊음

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


# conftest가 테스트 서버(127.0.0.1)를 허용하려고 바꿔 끼우기 전의 원래 내부 주소 규칙
REAL_IS_PUBLIC = fetch.isPublicAddress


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


@pytest.mark.parametrize(
    ("imageUrl", "host"),
    [
        ("https://example.com/a.jpg", "example.com"),
        ("http://127.0.0.1@example.com/a.jpg", "example.com"),
        ("http://localhost.example.com/a.jpg", "localhost.example.com"),
    ],
    ids=["plain", "userinfo", "lookalike"],
)
def test_internet_is_blocked_in_tests(imageUrl, host, blockedLookups):
    """conftest가 실제 접속할 호스트를 이름 풀이 단계에서 막는지 확인한다. 차단을 빼면 실패한다."""
    with pytest.raises(StageError):
        fetch.fetchPhoto(imageUrl, TIMEOUT_SEC)

    assert host in blockedLookups


@pytest.mark.parametrize("source", ["http", "local"])
def test_photo_over_max_size_is_bad_image(source, photoServer, monkeypatch):
    # snowman.jpg는 약 17KB라서 제한을 0.01MB(약 10KB)로 낮추면 넘는다.
    config = {**fetch.loadPipelineConfig(), "max_photo_mb": 0.01}
    monkeypatch.setattr(fetch, "loadPipelineConfig", lambda: config)
    imageUrl = f"{photoServer}/snowman.jpg" if source == "http" else SNOWMAN_PATH

    with pytest.raises(StageError) as errorInfo:
        fetch.fetchPhoto(imageUrl, TIMEOUT_SEC)

    assert errorInfo.value.reason == "bad_image"


def test_no_time_left_is_timeout(photoServer):
    with pytest.raises(StageError) as errorInfo:
        fetch.fetchPhoto(f"{photoServer}/snowman.jpg", 0)

    assert errorInfo.value.reason == "timeout"


# ── 오류·엣지: 주소와 파일

# 이름 풀이 전에 주소 형식에서 걸리는 것들. 이름 풀이를 시도하면 conftest가 테스트를 실패시킨다.
MALFORMED_URLS = [
    "http://",
    "https://[::1",
    "http://\x00x.com/a.jpg",
    "http://" + "a" * 300 + ".com/a.jpg",
]


@pytest.mark.parametrize(
    "imageUrl", MALFORMED_URLS, ids=["no-host", "bad-ipv6", "nul", "long-label"]
)
def test_malformed_http_url_is_no_image(imageUrl):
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


@pytest.mark.parametrize("path", ["/slow.jpg", "/slow-headers", "/slow-redirect", "/hang"])
def test_slow_server_stops_at_total_time(path, photoServer):
    """본문·헤더를 조금씩 보내거나, 느리게 계속 리다이렉트하거나, 아무것도 안 보내는 서버."""
    startTime = time.monotonic()

    with pytest.raises(StageError) as errorInfo:
        fetch.fetchPhoto(f"{photoServer}{path}", 0.5)

    assert errorInfo.value.reason == "timeout"
    assert time.monotonic() - startTime < 2  # 서버는 3~4초 넘게 붙잡지만 0.5초 근처에서 끊는다


def test_redirect_to_photo_is_followed(photoServer):
    photo = fetch.fetchPhoto(f"{photoServer}/redirect-ok", TIMEOUT_SEC)

    assert photo.size == (640, 480)


def test_redirect_to_other_scheme_is_no_image(photoServer):
    with pytest.raises(StageError) as errorInfo:
        fetch.fetchPhoto(f"{photoServer}/redirect-ftp", TIMEOUT_SEC)

    assert errorInfo.value.reason == "no_image"


def test_redirect_loop_is_no_image(photoServer):
    with pytest.raises(StageError) as errorInfo:
        fetch.fetchPhoto(f"{photoServer}/redirect-loop", TIMEOUT_SEC)

    assert errorInfo.value.reason == "no_image"
    assert "리다이렉트" in str(errorInfo.value)


def test_redirect_to_outside_is_checked_again(photoServer, blockedLookups):
    """리다이렉트마다 호스트를 다시 확인한다 (테스트에서는 바깥 이름 풀이가 막힘)."""
    with pytest.raises(StageError) as errorInfo:
        fetch.fetchPhoto(f"{photoServer}/redirect-out", TIMEOUT_SEC)

    assert errorInfo.value.reason == "no_image"
    assert "example.com" in blockedLookups


# ── 내부 네트워크 주소 차단


@pytest.mark.parametrize(
    ("address", "isPublic"),
    [
        ("93.184.215.14", True),
        ("2606:4700::1111", True),
        ("127.0.0.1", False),
        ("10.1.2.3", False),
        ("172.16.0.1", False),
        ("192.168.0.1", False),
        ("169.254.169.254", False),  # 클라우드 메타데이터 주소
        ("100.64.0.1", False),
        ("0.0.0.0", False),
        ("224.0.0.1", False),
        ("::1", False),
        ("fe80::1", False),
        ("fc00::1", False),
        ("::ffff:127.0.0.1", False),
        ("::ffff:192.168.0.1", False),
    ],
)
def test_public_address_rule(address, isPublic):
    assert REAL_IS_PUBLIC(ipaddress.ip_address(address)) is isPublic


def test_loopback_url_is_refused(photoServer, monkeypatch):
    monkeypatch.setattr(fetch, "isPublicAddress", REAL_IS_PUBLIC)

    with pytest.raises(StageError) as errorInfo:
        fetch.fetchPhoto(f"{photoServer}/snowman.jpg", TIMEOUT_SEC)

    assert errorInfo.value.reason == "no_image"
    assert "내부 네트워크" in str(errorInfo.value)


def test_redirect_to_internal_address_is_refused(photoServer):
    # 테스트 서버(127.0.0.1)는 허용돼 있지만, 리다이렉트 목적지 127.0.0.2는 원래 규칙대로 막힌다.
    with pytest.raises(StageError) as errorInfo:
        fetch.fetchPhoto(f"{photoServer}/redirect-internal", TIMEOUT_SEC)

    assert errorInfo.value.reason == "no_image"
    assert "내부 네트워크" in str(errorInfo.value)


@pytest.mark.parametrize(
    "imageUrl",
    ["data:image/png;base64,AAAA", "javascript:alert(1)", "README.md:stream", "file:x.jpg"],
    ids=["data", "javascript", "ntfs-stream", "file-no-slash"],
)
def test_other_scheme_is_refused_early(imageUrl):
    with pytest.raises(StageError) as errorInfo:
        fetch.fetchPhoto(imageUrl, TIMEOUT_SEC)

    assert errorInfo.value.reason == "no_image"
    assert "받지 않는 주소 형식" in str(errorInfo.value)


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


# ── 크기·밝기 보정 (preparePhoto) ──

EXIF_ORIENTATION = 0x0112
ROTATED_90 = 6  # 휴대폰을 세워 찍은 사진에 붙는 값


def makeGradient(width: int, height: int, low: int, high: int) -> Image.Image:
    """왼쪽이 어둡고 오른쪽이 밝은 RGB 이미지."""
    row = np.linspace(low, high, width).astype(np.uint8)
    pixels = np.repeat(np.tile(row, (height, 1))[..., None], 3, axis=2)
    return Image.fromarray(pixels)


def test_prepare_applies_exif_rotation():
    photo = makeGradient(300, 200, 100, 200)
    exif = Image.Exif()
    exif[EXIF_ORIENTATION] = ROTATED_90
    photo.info["exif"] = exif.tobytes()

    prepared = fetch.preparePhoto(photo)

    assert prepared.size == (200, 300)
    # 왼쪽이 어둡던 사진이 돌아가서 위쪽이 어두워진다
    assert prepared.getpixel((100, 5))[0] < prepared.getpixel((100, 295))[0]


def test_prepare_shrinks_long_side():
    prepared = fetch.preparePhoto(makeGradient(3000, 1500, 100, 200))

    assert prepared.size == (1024, 512)


def test_prepare_does_not_enlarge_small_photo():
    photo = makeGradient(640, 480, 100, 200)

    prepared = fetch.preparePhoto(photo)

    assert prepared.size == (640, 480)
    assert prepared.tobytes() == photo.tobytes()  # 밝은 사진은 그대로 둔다


def test_prepare_brightens_dark_photo():
    photo = makeGradient(640, 480, 5, 60)

    prepared = fetch.preparePhoto(photo)

    before = np.asarray(photo.convert("L"))
    after = np.asarray(prepared.convert("L"))
    assert after.mean() > before.mean() + 10
    assert after.std() > before.std()  # 밝고 어두운 차이도 커져서 대상이 잘 보인다


@pytest.mark.parametrize("mode", ["RGBA", "L", "P", "CMYK"])
def test_prepare_returns_rgb(mode):
    prepared = fetch.preparePhoto(makeGradient(300, 200, 100, 200).convert(mode))

    assert prepared.mode == "RGB"


def test_prepare_puts_transparent_photo_on_white():
    photo = Image.new("RGBA", (300, 200), (0, 0, 0, 0))

    prepared = fetch.preparePhoto(photo)

    assert prepared.getpixel((10, 10)) == (255, 255, 255)


def test_prepare_keeps_photo_when_exif_is_broken(monkeypatch):
    def brokenExif(photo):
        raise SyntaxError("EXIF가 깨짐")

    monkeypatch.setattr(fetch.ImageOps, "exif_transpose", brokenExif)

    prepared = fetch.preparePhoto(makeGradient(300, 200, 100, 200))

    assert prepared.size == (300, 200)
    assert prepared.mode == "RGB"


def test_unconvertible_mode_is_bad_image():
    with pytest.raises(StageError) as errorInfo:
        fetch.preparePhoto(Image.new("La", (300, 200)))

    assert errorInfo.value.reason == "bad_image"


@pytest.mark.parametrize("mode", ["I;16", "I", "F", "1"])
def test_prepare_accepts_unusual_modes(mode):
    prepared = fetch.preparePhoto(makeGradient(300, 200, 100, 200).convert("L").convert(mode))

    assert prepared.mode == "RGB"


def test_prepare_handles_all_black_photo():
    prepared = fetch.preparePhoto(Image.new("RGB", (300, 200)))

    assert prepared.size == (300, 200)
    assert prepared.mode == "RGB"


def test_prepare_brightens_darkened_real_photo():
    original = Image.open(PHOTOS_DIR / "snowman.jpg").convert("RGB")
    dark = ImageEnhance.Brightness(original).enhance(0.2)  # 평균 밝기 약 39

    prepared = fetch.preparePhoto(dark)

    darkGray = np.asarray(dark.convert("L"), dtype=float)
    preparedGray = np.asarray(prepared.convert("L"), dtype=float)
    originalGray = np.asarray(original.convert("L"), dtype=float)
    assert preparedGray.mean() > darkGray.mean() + 30  # 대상이 보일 만큼 밝아졌다
    # 밝기만 올렸고 모양은 그대로다 (원본과 밝기 분포가 거의 같은 모양)
    assert np.corrcoef(preparedGray.ravel(), originalGray.ravel())[0, 1] > 0.9


def test_real_jpeg_with_exif_rotation_stands_upright():
    """휴대폰처럼 회전 정보가 든 실제 JPEG 파일 바이트로 받기 → 거르기 → 보정을 돌린다."""
    landscape = Image.open(PHOTOS_DIR / "snowman.jpg").convert("RGB").resize((400, 300))
    exif = Image.Exif()
    exif[EXIF_ORIENTATION] = ROTATED_90
    buffer = io.BytesIO()
    landscape.save(buffer, format="JPEG", exif=exif.tobytes())

    photo = fetch.decodePhoto(buffer.getvalue())
    fetch.checkPhoto(photo)
    prepared = fetch.preparePhoto(photo)

    assert photo.size == (400, 300)  # 파일에 저장된 그대로는 가로
    assert prepared.size == (300, 400)  # 회전 정보대로 세움


def test_generate_saves_prepared_input(tmp_path, monkeypatch):
    bigPhoto = Image.open(PHOTOS_DIR / "snowman.jpg").resize((3000, 1500))
    monkeypatch.setattr(fetch, "fetchPhoto", lambda imageUrl, timeoutSec: bigPhoto)
    pipelineInput = PipelineInput(id="06a87cd6e52b2d42", category="life", image_url=SNOWMAN_PATH)

    meta = generate(pipelineInput, framesDir=tmp_path / "frames", debugDir=tmp_path / "debug")

    with Image.open(tmp_path / "debug" / meta.id / "01_input.png") as image:
        assert image.size == (1024, 512)
        assert image.mode == "RGB"


def test_slow_download_stops_before_prepare(tmp_path, monkeypatch):
    prepared = []

    def slowFetch(imageUrl, timeoutSec):
        time.sleep(0.5)  # 시간 예산(0.3초)을 넘긴다
        # 주의: 컬러 사진이어야 한다. 회색 사진은 시간과 상관없이 흑백 거르기에서 먼저 걸려서,
        # checkTime 줄이 없어도 이 테스트가 통과해 버린다.
        return Image.open(PHOTOS_DIR / "snowman.jpg").convert("RGB")

    monkeypatch.setattr(generator, "GENERATE_TIMEOUT_SEC", 0.5)
    monkeypatch.setattr(generator, "SAVE_RESERVE_SEC", 0.2)
    monkeypatch.setattr(fetch, "fetchPhoto", slowFetch)
    monkeypatch.setattr(fetch, "preparePhoto", lambda photo: prepared.append(photo) or photo)
    pipelineInput = PipelineInput(id="06a87cd6e52b2d42", category="life", image_url=SNOWMAN_PATH)

    meta = generate(pipelineInput, framesDir=tmp_path / "frames", debugDir=tmp_path / "debug")
    generator._WORKER.submit(lambda: None).result(timeout=5)  # 남은 작업이 끝날 때까지

    assert prepared == []  # 시간이 넘은 뒤에는 보정하지 않았다
    record = json.loads((tmp_path / "debug" / meta.id / "result.json").read_text(encoding="utf-8"))
    assert record["photo_error"] == "timeout"


# ── 쓸 수 없는 사진 거르기 (checkPhoto) ──

GOOD_PHOTO_NAMES = [
    "bar_chart.jpg",
    "person_speech.jpg",
    "smartphone.jpg",
    "snowman.jpg",
    "soccer_ball.jpg",
    "tower.jpg",
]


def makeLogo() -> Image.Image:
    """흰 바탕에 색 두 가지로 그린 로고 모양 이미지."""
    logo = Image.new("RGB", (600, 400), "white")
    draw = ImageDraw.Draw(logo)
    draw.ellipse((150, 80, 450, 320), fill=(220, 30, 40))
    draw.rectangle((250, 170, 350, 230), fill=(20, 20, 120))
    return logo


def loadMockInput(photoName: str) -> PipelineInput:
    rows = json.loads((MOCK_DIR / "pipeline_inputs.json").read_text(encoding="utf-8"))
    row = next(row for row in rows if (row["image_url"] or "").endswith(photoName))
    return PipelineInput.model_validate(row)


@pytest.mark.parametrize("photoName", GOOD_PHOTO_NAMES)
def test_check_passes_mock_photos(photoName):
    photo = fetch.fetchPhoto(f"shared/mock/photos/{photoName}", TIMEOUT_SEC)

    fetch.checkPhoto(photo)  # 예외가 없어야 한다


def test_broken_file_is_bad_image():
    with pytest.raises(StageError) as errorInfo:
        fetch.fetchPhoto("shared/mock/photos/broken.jpg", TIMEOUT_SEC)

    assert errorInfo.value.reason == "bad_image"


def test_check_rejects_tiny_photo():
    photo = fetch.fetchPhoto("shared/mock/photos/tiny.jpg", TIMEOUT_SEC)

    with pytest.raises(StageError) as errorInfo:
        fetch.checkPhoto(photo)

    assert errorInfo.value.reason == "bad_image"


@pytest.mark.parametrize("size", [(640, 199), (199, 640)])
def test_check_rejects_short_side_under_minimum(size):
    with pytest.raises(StageError) as errorInfo:
        fetch.checkPhoto(makeGradient(*size, 100, 200))

    assert errorInfo.value.reason == "bad_image"


def test_check_rejects_logo():
    with pytest.raises(StageError) as errorInfo:
        fetch.checkPhoto(makeLogo())

    assert errorInfo.value.reason == "bad_image"


@pytest.mark.parametrize("mode", ["L", "RGB"])
def test_check_rejects_grayscale(mode):
    photo = fetch.fetchPhoto(SNOWMAN_PATH, TIMEOUT_SEC).convert("L").convert(mode)

    with pytest.raises(StageError) as errorInfo:
        fetch.checkPhoto(photo)

    assert errorInfo.value.reason == "bad_image"


@pytest.mark.parametrize("photoName", ["broken.jpg", "tiny.jpg"])
def test_generate_records_bad_image(photoName, tmp_path):
    pipelineInput = loadMockInput(photoName)

    meta = generate(pipelineInput, framesDir=tmp_path / "frames", debugDir=tmp_path / "debug")

    recordDir = tmp_path / "debug" / meta.id
    record = json.loads((recordDir / "result.json").read_text(encoding="utf-8"))
    assert record["source"] == "default"
    assert record["photo_error"] == "bad_image"
    assert not (recordDir / "01_input.png").exists()  # 걸러진 사진은 저장하지 않는다


def test_check_passes_small_color_subject_on_gray_background():
    """회색 배경이 넓고 컬러 대상이 작은(사진 넓이 5%) 사진은 흑백이 아니다."""
    background = Image.new("RGB", (640, 480), (245, 245, 245))
    subject = fetch.fetchPhoto(SNOWMAN_PATH, TIMEOUT_SEC).resize((160, 120))
    background.paste(subject, (240, 180))
    buffer = io.BytesIO()
    background.save(buffer, format="JPEG", quality=85)

    fetch.checkPhoto(fetch.decodePhoto(buffer.getvalue()))  # 예외가 없어야 한다


def makeSmoothLogo() -> Image.Image:
    """makeLogo와 같은 모양을 4배로 그려 줄인 것. 실제 로고 PNG처럼 가장자리에 중간색이 있다."""
    big = Image.new("RGB", (2400, 1600), "white")
    draw = ImageDraw.Draw(big)
    draw.ellipse((600, 320, 1800, 1280), fill=(220, 30, 40))
    draw.rectangle((1000, 680, 1400, 920), fill=(20, 20, 120))
    return big.resize((600, 400), Image.Resampling.LANCZOS)


@pytest.mark.xfail(
    reason="가장자리가 부드러운 로고는 색 개수로 못 거름. 품질 검사(#45)에서 다룸", strict=True
)
def test_check_rejects_smooth_logo():
    with pytest.raises(StageError):
        fetch.checkPhoto(makeSmoothLogo())


def test_check_rejects_banner():
    banner = fetch.fetchPhoto(SNOWMAN_PATH, TIMEOUT_SEC).resize((1000, 200))  # 5:1

    with pytest.raises(StageError) as errorInfo:
        fetch.checkPhoto(banner)

    assert errorInfo.value.reason == "bad_image"


def test_check_passes_wide_photo_at_limit():
    wide = fetch.fetchPhoto(SNOWMAN_PATH, TIMEOUT_SEC).resize((800, 200))  # 4:1

    fetch.checkPhoto(wide)  # 예외가 없어야 한다


def test_check_rejects_fully_transparent_image():
    with pytest.raises(StageError) as errorInfo:
        fetch.checkPhoto(Image.new("RGBA", (400, 300), (0, 0, 0, 0)))

    assert errorInfo.value.reason == "bad_image"


def test_check_rejects_16bit_grayscale_without_crash():
    photo = fetch.fetchPhoto(SNOWMAN_PATH, TIMEOUT_SEC).convert("L").convert("I;16")

    with pytest.raises(StageError) as errorInfo:
        fetch.checkPhoto(photo)

    assert errorInfo.value.reason == "bad_image"


@pytest.mark.parametrize("photoName", GOOD_PHOTO_NAMES)
def test_generate_saves_input_for_every_sample(photoName, tmp_path):
    """#21 기준: 샘플 사진이 모두 01_input.png로 저장된다."""
    pipelineInput = loadMockInput(photoName)

    meta = generate(pipelineInput, framesDir=tmp_path / "frames", debugDir=tmp_path / "debug")

    recordDir = tmp_path / "debug" / meta.id
    assert (recordDir / "01_input.png").is_file()
    record = json.loads((recordDir / "result.json").read_text(encoding="utf-8"))
    assert record["source"] == "photo"  # 사진을 받아 프레임까지 만듦
    assert record["photo_error"] is None


def test_generate_rejects_logo_before_prepare(tmp_path, monkeypatch):
    monkeypatch.setattr(fetch, "fetchPhoto", lambda imageUrl, timeoutSec: makeLogo())
    pipelineInput = loadMockInput("snowman.jpg")

    meta = generate(pipelineInput, framesDir=tmp_path / "frames", debugDir=tmp_path / "debug")

    record = json.loads((tmp_path / "debug" / meta.id / "result.json").read_text(encoding="utf-8"))
    assert record["photo_error"] == "bad_image"
