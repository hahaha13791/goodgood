"""기사 묶음을 AI에 보내 카테고리·대표 사물·중요도를 받는다.

OpenAI 형식 API를 httpx로 직접 부른다(기본 Gemini). 응답은 json_schema로 모양을 정해 받는다.
"""

import json
import logging
import os
import time

import httpx
from pydantic import ValidationError

from server.analyzers.rules import ruleReason
from server.config import (
    AI_BATCH_SIZE,
    AI_DEFAULT_IMPORTANCE,
    AI_MODEL,
    AI_RETRY_WAIT_SEC,
    AI_TIMEOUT_SEC,
    AI_URL,
)
from shared.schemas.article import CATEGORIES, OBJECT_NAME_PATTERN, NewsBase

logger = logging.getLogger(__name__)

INSTRUCTIONS = """한국 뉴스 기사 목록을 받아 기사마다 아래를 정한다. 기사 번호 n은 받은 그대로 돌려준다.
- category: 기사 분야 하나.
- object_en: 기사를 한 장 그림으로 그릴 때 대표 사물. 영어 소문자 명사, 두 단어까지 (예: snowman, soccer ball).
- object_type: object_en이 사물이면 thing, 사람이면 person, 장소면 place.
- object_candidates: object_en 다음으로 어울리는 사물 최대 3개. object_en과 같은 값은 넣지 않고, 서로 겹치지 않게.
- importance: 많은 사람이 알아야 할 정도 1~5. 5는 재난·큰 사건처럼 모두에게 중요한 뉴스, 3은 보통, 1은 거의 알 필요 없음.
  기관 홍보·보도자료성 기사(수상, 표창, 협약, 행사 개최, 기탁)와
  기업 홍보·마케팅 기사(신제품·매장·팝업·이벤트 소개, 할인 행사)는 1~2로 준다."""

RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "articles",
        "schema": {
            "type": "object",
            "properties": {
                "results": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "n": {"type": "integer"},
                            "category": {"type": "string", "enum": list(CATEGORIES)},
                            "object_en": {"type": "string"},
                            "object_type": {"type": "string", "enum": ["thing", "person", "place"]},
                            "object_candidates": {"type": "array", "items": {"type": "string"}},
                            "importance": {"type": "integer", "minimum": 1, "maximum": 5},
                        },
                        "required": [
                            "n",
                            "category",
                            "object_en",
                            "object_type",
                            "object_candidates",
                            "importance",
                        ],
                    },
                }
            },
            "required": ["results"],
        },
    },
}


def defaultResult() -> dict:
    """AI 응답에서 틀린 값을 대신 채우는 값."""
    return {
        "category": "etc",
        "object_en": "",
        "object_type": "thing",
        "object_candidates": [],
        "importance": AI_DEFAULT_IMPORTANCE,
    }


def requestBatch(articles: list[dict], key: str) -> dict[int, dict]:
    """기사 묶음 하나를 보내 {기사 번호: AI 결과}로. 번호가 확실한 항목만 담고, 호출 실패는 예외로 올린다."""
    # 16자 id는 AI가 틀리게 옮겨 적을 수 있어서 짧은 번호로 보낸다.
    lines = [
        json.dumps(
            {"n": n, "title": a["title"], "summary": a.get("summary", "")}, ensure_ascii=False
        )
        for n, a in enumerate(articles)
    ]
    response = httpx.post(
        AI_URL,
        headers={"Authorization": f"Bearer {key}"},
        json={
            "model": AI_MODEL,
            "messages": [
                {"role": "system", "content": INSTRUCTIONS},
                {"role": "user", "content": "\n".join(lines)},
            ],
            "response_format": RESPONSE_FORMAT,
        },
        timeout=AI_TIMEOUT_SEC,
    )
    response.raise_for_status()
    content = response.json()["choices"][0]["message"]["content"]
    items = json.loads(content)["results"]
    if not isinstance(items, list):
        raise TypeError("results가 목록이 아님")
    numbers = [item.get("n") if isinstance(item, dict) else None for item in items]
    # 주의: True == 1이라 겹침은 진짜 정수끼리만 센다.
    intNumbers = [n for n in numbers if type(n) is int]
    # 번호가 없거나, 정수가 아니거나(True는 1과 같은 키가 됨), 범위 밖이거나, 겹치면 어느 기사 것인지
    # 확실하지 않아 버린다. 그 기사만 다시 보내고 나머지 항목은 살린다.
    return {
        n: item
        for item, n in zip(items, numbers, strict=True)
        if type(n) is int and 0 <= n < len(articles) and intNumbers.count(n) == 1
    }


def cleanAnswer(articleId: str, answer: object) -> dict | None:
    """AI 결과 하나를 공통 스키마에 맞게 고쳐서. 카테고리부터 틀리면 쓸 수 없는 응답으로 보고 None.

    사물 이름이 규칙에 안 맞으면 빈칸, 후보는 틀린 이름·object_en과 같은 값·겹치는 값을 빼고 3개까지.
    """
    if not isinstance(answer, dict) or answer.get("category") not in CATEGORIES:
        return None
    result = defaultResult()
    result["category"] = answer["category"]
    objectEn = answer.get("object_en")
    if isinstance(objectEn, str) and OBJECT_NAME_PATTERN.match(objectEn):
        result["object_en"] = objectEn
    if answer.get("object_type") in ("thing", "person", "place"):
        result["object_type"] = answer["object_type"]
    candidates = answer.get("object_candidates")
    if isinstance(candidates, list):
        kept = []
        for name in candidates:
            isValid = isinstance(name, str) and OBJECT_NAME_PATTERN.match(name)
            if isValid and name != result["object_en"] and name not in kept:
                kept.append(name)
        result["object_candidates"] = kept[:3]
    importance = answer.get("importance")
    # bool은 int의 하위 형이라 True가 1로 들어오지 않게 따로 막는다
    if isinstance(importance, int) and not isinstance(importance, bool) and 1 <= importance <= 5:
        result["importance"] = importance
    try:
        NewsBase(id=articleId, **{k: v for k, v in result.items() if k != "importance"})
    except ValidationError:
        return None
    return result


def analyzeArticles(articles: list[dict]) -> dict[str, dict]:
    """규칙 필터에 안 걸린 기사를 AI로 분석해 {기사 id: 결과}로. 규칙에 걸린 기사는 결과에 없다.

    호출이 실패했거나 쓸 수 없는 응답을 받은 기사는 한 번 더 보내고, 그래도 안 되면 결과에서 뺀다.
    기본값으로 채우면 중요도로 거르지 못한 기사가 그대로 나가서, 다음 분석 때 다시 보내도록 비워 둔다.
    키가 없으면 호출 없이 빈 결과.
    """
    targets = [a for a in articles if ruleReason(a["title"]) is None]
    results = {}
    key = os.getenv("AI_API_KEY")
    if not key:
        logger.warning("AI_API_KEY가 없어 AI 분석을 하지 않음")
        return results
    pending = targets
    for attempt in range(2):
        if attempt:
            time.sleep(AI_RETRY_WAIT_SEC)
        failed = []
        for start in range(0, len(pending), AI_BATCH_SIZE):
            batch = pending[start : start + AI_BATCH_SIZE]
            try:
                answers = requestBatch(batch, key)
            except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as error:
                # 주의: 요청 헤더에 키가 있어서 예외 종류만 남긴다.
                logger.warning("AI 분석 실패, 기사 %d건: %s", len(batch), type(error).__name__)
                failed.extend(batch)
                continue
            for n, article in enumerate(batch):
                cleaned = cleanAnswer(article["id"], answers.get(n))
                if cleaned is None:
                    failed.append(article)
                else:
                    results[article["id"]] = cleaned
        pending = failed
        if not pending:
            break
    if pending:
        logger.warning("AI 분석을 다시 해도 안 된 기사 %d건은 다음에 다시", len(pending))
    return results
