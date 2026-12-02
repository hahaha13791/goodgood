"""기사 묶음을 AI에 보내 카테고리·대표 사물·중요도를 받는다.

OpenAI 형식 API를 httpx로 직접 부른다(기본 Gemini). 응답은 json_schema로 모양을 정해 받는다.
"""

import json
import logging
import os

import httpx

from server.analyze.rules import ruleReason
from server.config import (
    AI_BATCH_SIZE,
    AI_DEFAULT_IMPORTANCE,
    AI_MODEL,
    AI_TIMEOUT_SEC,
    AI_URL,
)
from shared.schemas.article import CATEGORIES

logger = logging.getLogger(__name__)

INSTRUCTIONS = """한국 뉴스 기사 목록을 받아 기사마다 아래를 정한다. 기사 번호 n은 받은 그대로 돌려준다.
- category: 기사 분야 하나.
- object_en: 기사를 한 장 그림으로 그릴 때 대표 사물. 영어 소문자 명사, 두 단어까지 (예: snowman, soccer ball).
- object_type: object_en이 사물이면 thing, 사람이면 person, 장소면 place.
- object_candidates: object_en 다음으로 어울리는 사물 최대 3개. object_en과 같은 값은 넣지 않고, 서로 겹치지 않게.
- importance: 많은 사람이 알아야 할 정도 1~5. 5는 재난·큰 사건처럼 모두에게 중요한 뉴스, 3은 보통, 1은 거의 알 필요 없음.
  기관 홍보·보도자료성 기사(수상, 표창, 협약, 행사 개최, 기탁)는 1~2로 준다."""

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
    """AI 결과가 없을 때 쓰는 값."""
    return {
        "category": "etc",
        "object_en": "",
        "object_type": "thing",
        "object_candidates": [],
        "importance": AI_DEFAULT_IMPORTANCE,
    }


def requestBatch(articles: list[dict], key: str) -> dict[int, dict]:
    """기사 묶음 하나를 보내 {기사 번호: AI 결과}로. 실패하면 예외를 그대로 올린다."""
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
    return {item["n"]: item for item in json.loads(content)["results"]}


def analyzeArticles(articles: list[dict]) -> dict[str, dict]:
    """규칙 필터에 안 걸린 기사를 AI로 분석해 {기사 id: 결과}로. 규칙에 걸린 기사는 결과에 없다.

    키가 없거나 묶음 호출이 실패하면 그 기사들은 기본값을 쓴다.
    """
    targets = [a for a in articles if ruleReason(a["title"]) is None]
    results = {a["id"]: defaultResult() for a in targets}
    key = os.getenv("AI_API_KEY")
    if not key:
        logger.warning("AI_API_KEY가 없어 AI 분석 없이 기본값을 씀")
        return results
    for start in range(0, len(targets), AI_BATCH_SIZE):
        batch = targets[start : start + AI_BATCH_SIZE]
        try:
            answers = requestBatch(batch, key)
        except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as error:
            # 주의: 오류 문구에 키가 섞일 수 있는 요청 헤더는 남기지 않는다. 예외 종류와 메시지만.
            logger.warning("AI 분석 실패, 기사 %d건 기본값: %s", len(batch), type(error).__name__)
            continue
        for n, article in enumerate(batch):
            if isinstance(answers.get(n), dict):
                # TODO(#97): 응답 값 검사(카테고리·사물 이름·후보 겹침)와 한 번 다시 시도
                results[article["id"]] = {**defaultResult(), **answers[n]}
                results[article["id"]].pop("n", None)
    return results
