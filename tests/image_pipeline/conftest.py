"""image_pipeline 테스트 공통 설정."""

import ipaddress
import socket

import pytest

from image_pipeline import generator
from image_pipeline.processors import fetch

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
def waitForWorker():
    """앞 테스트가 시간 초과로 남긴 작업이 끝난 뒤에 시작한다. 작업 스레드는 하나뿐이다."""
    generator._WORKER.submit(lambda: None).result(timeout=10)
