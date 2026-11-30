"""image_pipeline 테스트 공통 설정."""

import pytest

from image_pipeline import generator
from image_pipeline.processors import fetch


@pytest.fixture(autouse=True)
def blockInternet(monkeypatch):
    """테스트가 실제 인터넷에서 사진을 받지 않게 한다. 내 컴퓨터(127.0.0.1)만 허용."""
    realGet = fetch._httpGet

    def localOnly(url, timeoutSec, maxBytes):
        if not url.startswith(("http://127.0.0.1", "http://localhost")):
            raise fetch.StageError("no_image", f"테스트 중 인터넷 막음: {url}")
        return realGet(url, timeoutSec, maxBytes)

    monkeypatch.setattr(fetch, "_httpGet", localOnly)


@pytest.fixture(autouse=True)
def waitForWorker():
    """앞 테스트가 시간 초과로 남긴 작업이 끝난 뒤에 시작한다. 작업 스레드는 하나뿐이다."""
    generator._WORKER.submit(lambda: None).result(timeout=10)
