"""image_pipeline 테스트 공통 설정."""

import ipaddress
import socket

import pytest
from PIL import Image, ImageDraw

from image_pipeline import config, generator
from image_pipeline.processors import ai_image, cutout, fetch

# 가짜로 바꿔 끼우기 전의 진짜 배경 제거 함수들
REAL_RUN_REMBG = cutout._runRembg
REAL_GET_SESSION = cutout.getSession

# 정상 목업 사진 이름(shared/mock/photos/{이름}.jpg). 진짜 사진 테스트는 samplePhotoName으로 받는다.
SAMPLE_PHOTOS = ["snowman", "person_speech", "tower", "soccer_ball", "smartphone", "bar_chart"]

# 목업 데이터가 일부러 쓰는 문서용 도메인(RFC 2606). 막기는 하되 테스트 실패로 보지 않는다.
DOC_DOMAINS = ("example.com", "example.net", "example.org")


def isDocDomain(host: str) -> bool:
    return any(host == domain or host.endswith("." + domain) for domain in DOC_DOMAINS)


class LookupLog(list):
    """막은 바깥 주소 목록. expected가 참이면 일부러 막히는지 시험하는 테스트다."""

    expected = False


def isLocalName(host: str) -> bool:
    """내 컴퓨터를 가리키는 이름인지 (localhost, 127.x.x.x, ::1)."""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


@pytest.fixture(autouse=True)
def blockInternet(monkeypatch):
    """테스트가 실제 인터넷에 나가지 않게 이름 풀이(getaddrinfo) 단계에서 막는다.

    주소 문자열이 아니라 실제로 접속하려는 호스트를 보므로, `http://127.0.0.1@example.com`이나
    `http://localhost.example.com`, 바깥으로 가는 리다이렉트도 막힌다. 막히면 테스트가 실패한다.
    """
    realGetaddrinfo = socket.getaddrinfo
    lookupLog = LookupLog()

    def localOnly(host, *args, **kwargs):
        name = host.decode() if isinstance(host, bytes) else str(host)
        if not isLocalName(name):
            lookupLog.append(name)
            raise socket.gaierror(f"테스트 중 인터넷 막음: {name}")
        return realGetaddrinfo(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", localOnly)
    # 테스트 서버(127.0.0.1)에서는 받을 수 있게 한다. 내부 주소 차단 규칙 자체는 test_fetch.py에서
    # 원래 함수로 시험한다.
    realIsPublic = fetch.isPublicAddress
    monkeypatch.setattr(
        fetch,
        "isPublicAddress",
        lambda address: str(address) == "127.0.0.1" or realIsPublic(address),
    )
    yield lookupLog
    unexpected = sorted({name for name in lookupLog if not isDocDomain(name)})
    if unexpected and not lookupLog.expected:
        pytest.fail(f"테스트가 바깥 주소에 접속하려 했음: {unexpected}")


@pytest.fixture
def blockedLookups(blockInternet):
    """바깥 주소가 막히는지 일부러 시험하는 테스트용. 막힌 이름 목록을 돌려준다."""
    blockInternet.expected = True
    return blockInternet


@pytest.fixture(autouse=True)
def noClaude(monkeypatch, tmp_path):
    """이 PC에 진짜 Claude 키나 저장해 둔 그림이 있어도 테스트가 쓰지 않게 한다.

    Claude가 필요한 테스트는 가짜 키를 넣는다(test_ai_image.py의 fakeClaude).
    """
    monkeypatch.delenv(ai_image.KEY_NAME, raising=False)
    monkeypatch.setattr(ai_image, "SAVE_DIR", tmp_path / "ai_drawings")


@pytest.fixture(autouse=True)
def waitForWorker():
    """앞 테스트가 시간 초과로 남긴 작업이 끝난 뒤에 시작한다. 작업 스레드는 하나뿐이다."""
    generator._WORKER.submit(lambda: None).result(timeout=10)


def fakeRembg(photo, session):
    """테스트용 가짜 배경 제거: 가운데 타원만 대상인 마스크. 진짜 모델은 사진 한 장에 1~3초 걸린다."""
    mask = Image.new("L", photo.size, 0)
    width, height = photo.size
    ImageDraw.Draw(mask).ellipse((width * 0.3, height * 0.2, width * 0.7, height * 0.8), fill=255)
    return mask


@pytest.fixture(autouse=True)
def fastRembg(monkeypatch):
    """기본으로는 가짜 배경 제거를 쓴다. 진짜 모델 시험은 realRembg를 요청한다."""
    monkeypatch.setattr(cutout, "_runRembg", fakeRembg)
    monkeypatch.setattr(cutout, "getSession", lambda: None)


@pytest.fixture
def realRembg(monkeypatch):
    """진짜 rembg 모델로 시험한다. 이 PC에 모델 파일이 없으면 건너뛴다."""
    if cutout.findModelFile() is None:
        pytest.skip("rembg 모델 파일 없음 (python -m image_pipeline.download_models)")
    monkeypatch.setattr(cutout, "_runRembg", REAL_RUN_REMBG)
    monkeypatch.setattr(cutout, "getSession", REAL_GET_SESSION)


@pytest.fixture(params=SAMPLE_PHOTOS)
def samplePhotoName(request) -> str:
    """정상 목업 사진 이름. 이 fixture를 받는 테스트는 사진마다 한 번씩 돈다."""
    return request.param


@pytest.fixture
def freshLoadStyle():
    """loadStyle이 다시 파일을 읽게 한다. 끝나면 다른 테스트를 위해 한 번 더 비운다."""
    config.loadStyle.cache_clear()
    yield config.loadStyle
    config.loadStyle.cache_clear()
