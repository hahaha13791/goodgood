"""server.collect.normalize: 같은 기사 주소는 같은 id, 시각은 KST."""

import pytest

from server.collect.normalize import articleId, normalizeUrl, parseTime
from shared.schemas import EventIn

BASE = "https://news.example.com/article/123?b=2&a=1"


@pytest.mark.parametrize(
    "url",
    [
        BASE,
        "HTTPS://News.Example.com/article/123?a=1&b=2",
        "https://news.example.com/article/123/?a=1&b=2",
        "https://news.example.com/article/123?a=1&utm_source=x&b=2&UTM_Medium=y",
        "https://news.example.com/article/123?a=1&b=2#comments",
        "  https://news.example.com/article/123?a=1&b=2\n",
    ],
)
def test_same_article_same_id(url):
    assert normalizeUrl(url) == "https://news.example.com/article/123?a=1&b=2"
    assert articleId(url) == articleId(BASE)


def test_different_query_is_different_article():
    assert articleId(BASE) != articleId("https://news.example.com/article/123?a=1&b=3")


def test_id_matches_schema():
    EventIn(id=articleId(BASE), event="shown")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Mon, 30 Nov 2026 15:00:00 GMT", "2026-12-01T00:00:00+09:00"),
        ("Tue, 01 Dec 2026 09:30:00 +0900", "2026-12-01T09:30:00+09:00"),
        ("Tue, 01 Dec 2026 09:30 +0900", "2026-12-01T09:30:00+09:00"),
        ("2026-12-01T09:30:00", "2026-12-01T09:30:00+09:00"),
        ("2026-12-01T00:30:00Z", "2026-12-01T09:30:00+09:00"),
        ("2999-12-01T00:30:00Z", None),
        ("어제", None),
        ("", None),
        (None, None),
        (20261201, None),
        (["2026-12-01"], None),
    ],
)
def test_parse_time(text, expected):
    assert parseTime(text) == expected
