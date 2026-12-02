"""server.analyzers.ai: 기사 묶음을 AI에 보내고 결과를 기사 id에 붙이기. 실제 호출 없이 가짜 응답만 쓴다."""

import json

import httpx
import pytest

from server.analyzers import ai
from shared.schemas.article import NewsBase


def article(n: int, title: str = "") -> dict:
    return {"id": f"{n:016x}", "title": title or f"기사 {n}", "summary": "요약"}


def answer(n: int, **fields) -> dict:
    return {
        "n": n,
        "category": "society",
        "object_en": "snowman",
        "object_type": "thing",
        "object_candidates": ["snow"],
        "importance": 4,
        **fields,
    }


def reply(results) -> httpx.Response:
    content = json.dumps({"results": results})
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


def useAi(monkeypatch, handler) -> list:
    """키를 넣고 httpx.post를 가짜 응답으로 바꾼다. 요청을 모아 돌려준다."""
    monkeypatch.setenv("AI_API_KEY", "key")
    requests = []

    def record(request):
        requests.append(request)
        return handler(request)

    client = httpx.Client(transport=httpx.MockTransport(record))
    monkeypatch.setattr(ai.httpx, "post", lambda url, **kwargs: client.post(url, **kwargs))
    monkeypatch.setattr(ai.time, "sleep", lambda seconds: requests.append(("sleep", seconds)))
    return requests


def test_results_are_matched_by_number(monkeypatch):
    requests = useAi(monkeypatch, lambda r: reply([answer(1, object_en="chip"), answer(0)]))
    results = ai.analyzeArticles([article(0), article(1)])
    assert results[article(0)["id"]]["object_en"] == "snowman"
    assert results[article(1)["id"]]["object_en"] == "chip"
    assert "n" not in results[article(0)["id"]]
    body = json.loads(requests[0].content)
    assert body["model"] == ai.AI_MODEL
    assert body["response_format"]["type"] == "json_schema"
    assert requests[0].headers["Authorization"] == "Bearer key"


def test_rule_filtered_articles_are_not_sent(monkeypatch):
    requests = useAi(monkeypatch, lambda r: reply([answer(0)]))
    results = ai.analyzeArticles([article(0, "[광고] 할인"), article(1)])
    assert list(results) == [article(1)["id"]]
    assert "할인" not in json.loads(requests[0].content)["messages"][1]["content"]


def test_articles_are_sent_in_batches(monkeypatch):
    monkeypatch.setattr(ai, "AI_BATCH_SIZE", 2)
    requests = useAi(monkeypatch, lambda r: reply([answer(0), answer(1)]))
    results = ai.analyzeArticles([article(n) for n in range(5)])
    assert len(requests) == 3
    assert all(r["object_en"] == "snowman" for r in results.values())


def test_no_key_skips_call(monkeypatch):
    requests = useAi(monkeypatch, lambda r: reply([]))
    monkeypatch.delenv("AI_API_KEY")
    results = ai.analyzeArticles([article(0)])
    assert requests == []
    assert results == {}


@pytest.mark.parametrize(
    "handler",
    [
        lambda r: httpx.Response(429),
        lambda r: httpx.Response(200, text="not json"),
        lambda r: httpx.Response(200, json={"choices": []}),
        lambda r: httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]}),
        lambda r: reply(["text"]),
        lambda r: reply([answer(0, category="weather")]),
    ],
)
def test_failed_batch_is_retried_once_then_left_out(monkeypatch, handler):
    requests = useAi(monkeypatch, handler)
    assert ai.analyzeArticles([article(0)]) == {}
    assert len(requests) == 3
    assert requests[1] == ("sleep", ai.AI_RETRY_WAIT_SEC)


def test_only_missing_answers_are_retried(monkeypatch):
    requests = useAi(monkeypatch, lambda r: reply([answer(0, object_en="chip")]))
    results = ai.analyzeArticles([article(0), article(1)])
    assert len(requests) == 3
    retried = json.loads(requests[2].content)["messages"][1]["content"]
    assert article(1)["title"] in retried
    assert article(0)["title"] not in retried
    assert results[article(1)["id"]]["object_en"] == "chip"


@pytest.mark.parametrize(
    "first",
    [
        [answer(0), {k: v for k, v in answer(1).items() if k != "n"}],
        [answer(0), answer(True, importance=1)],
        [answer(0), answer(1, importance=1), answer(1, importance=5)],
        [answer(0), answer(2), answer(-1), answer(1.0)],
        [answer(0), "text", answer("1")],
    ],
)
def test_only_unclear_numbers_are_retried(monkeypatch, first):
    replies = iter([reply(first), reply([answer(0, importance=4)])])
    requests = useAi(monkeypatch, lambda r: next(replies))
    results = ai.analyzeArticles([article(0), article(1)])
    retried = json.loads(requests[2].content)["messages"][1]["content"]
    assert article(0)["title"] not in retried
    assert article(1)["title"] in retried
    assert results[article(0)["id"]]["importance"] == 4
    assert results[article(1)["id"]]["importance"] == 4


def test_true_does_not_overwrite_number_one(monkeypatch):
    useAi(
        monkeypatch,
        lambda r: reply([answer(0), answer(1, importance=5), answer(True, importance=1)]),
    )
    results = ai.analyzeArticles([article(0), article(1)])
    assert results[article(1)["id"]]["importance"] == 5


def test_success_is_not_retried(monkeypatch):
    requests = useAi(monkeypatch, lambda r: reply([answer(0)]))
    ai.analyzeArticles([article(0)])
    assert len(requests) == 1


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"object_en": "Snow Man"}, {"object_en": "", "object_candidates": ["snow"]}),
        ({"object_en": "big white snowman"}, {"object_en": ""}),
        (
            {"object_candidates": ["snowman", "snow", "snow", "Ice", "hat", "scarf", "glove"]},
            {"object_candidates": ["snow", "hat", "scarf"]},
        ),
        ({"object_candidates": "snow"}, {"object_candidates": []}),
        ({"object_type": "animal"}, {"object_type": "thing"}),
        ({"importance": 9}, {"importance": 3}),
        ({"importance": True}, {"importance": 3}),
        ({"importance": "5"}, {"importance": 3}),
    ],
)
def test_wrong_fields_are_cleaned(fields, expected):
    result = ai.cleanAnswer(article(0)["id"], answer(0, **fields))
    for name, value in expected.items():
        assert result[name] == value
    result.pop("importance")
    NewsBase(id=article(0)["id"], **result)


def test_good_answer_keeps_values():
    result = ai.cleanAnswer(article(0)["id"], answer(0, object_type="person", importance=1))
    assert result == {
        "category": "society",
        "object_en": "snowman",
        "object_type": "person",
        "object_candidates": ["snow"],
        "importance": 1,
    }
