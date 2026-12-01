"""기사 주소를 검증한 후에만 브라우저 열기를 요청하는지 확인한다."""

from unittest.mock import Mock

import pytest
from PySide6.QtGui import QDesktopServices

from desktop.system.article_links import openArticle


@pytest.mark.parametrize(
    ("url", "expected"),
    (
        (
            "https://example.com/news?q=first%20snow#summary",
            b"https://example.com/news?q=first%20snow#summary",
        ),
        ("HTTP://example.com/뉴스", b"http://example.com/%EB%89%B4%EC%8A%A4"),
        ("https://[::1]:8080/news", b"https://[::1]:8080/news"),
    ),
)
def test_opens_valid_article_url(
    monkeypatch: pytest.MonkeyPatch, url: str, expected: bytes
) -> None:
    """정상 주소의 인코딩과 쿼리를 보존한 상태로 기본 브라우저를 호출한다."""
    openUrl = Mock(return_value=True)
    monkeypatch.setattr(QDesktopServices, "openUrl", openUrl)

    assert openArticle(url)

    openUrl.assert_called_once()
    assert bytes(openUrl.call_args.args[0].toEncoded()) == expected


@pytest.mark.parametrize(
    "url",
    (
        "",
        "  ",
        "/news/1000",
        "//example.com/news",
        "https:/example.com/news",
        "https:///news",
        "file:///news.html",
        "https://example.com:99999/news",
        "https://example.com/first snow",
        "https://example.com/%zz",
        "https://example.com/\x00news",
        "\ufeffhttps://example.com/news",
    ),
)
def test_rejects_invalid_article_url(monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    """비어 있거나 잘못된 주소는 운영체제에 전달하지 않는다."""
    openUrl = Mock()
    monkeypatch.setattr(QDesktopServices, "openUrl", openUrl)

    assert not openArticle(url)

    openUrl.assert_not_called()


@pytest.mark.parametrize("error", (None, RuntimeError("browser unavailable")))
def test_handles_browser_launch_failure(
    monkeypatch: pytest.MonkeyPatch, error: RuntimeError | None
) -> None:
    """운영체제가 열기 요청을 처리하지 못하면 실패를 돌려준다."""
    openUrl = Mock(return_value=False, side_effect=error)
    monkeypatch.setattr(QDesktopServices, "openUrl", openUrl)

    assert not openArticle("https://example.com/news/1000")

    openUrl.assert_called_once()
