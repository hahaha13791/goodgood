"""server.analyze.ai: 기사 묶음을 AI에 보내고 결과를 기사 id에 붙이기. 실제 호출 없이 가짜 응답만 쓴다."""

import json

import httpx
import pytest

from server.analyze import ai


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
    assert results == {article(0)["id"]: ai.defaultResult()}


@pytest.mark.parametrize(
    "handler",
    [
        lambda r: httpx.Response(429),
        lambda r: httpx.Response(200, text="not json"),
        lambda r: httpx.Response(200, json={"choices": []}),
        lambda r: httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]}),
        lambda r: reply(["text"]),
    ],
)
def test_failed_batch_uses_defaults(monkeypatch, handler):
    useAi(monkeypatch, handler)
    assert ai.analyzeArticles([article(0)]) == {article(0)["id"]: ai.defaultResult()}


def test_missing_answer_uses_default(monkeypatch):
    useAi(monkeypatch, lambda r: reply([answer(0)]))
    results = ai.analyzeArticles([article(0), article(1)])
    assert results[article(1)["id"]] == ai.defaultResult()
