"""광고·홍보·사진 위주 기사를 AI 없이 미리 거르는 규칙 필터.

언론사가 제목에 붙이는 [광고], [포토] 같은 대괄호 표시만 본다. 기사 성격을 언론사가 직접 밝힌 것이라 잘못 거를 일이 적다.
"""

import re

from server.config import RULE_TAGS

# [광고], 【포토】, [ AD ] 처럼 괄호 모양·띄어쓰기·대소문자가 달라도 잡는다.
TAG_RE = re.compile(
    r"[\[【〔]\s*(" + "|".join(re.escape(tag) for tag in RULE_TAGS) + r")\s*[\]】〕]",
    re.IGNORECASE,
)


def ruleReason(title: str) -> str | None:
    """규칙에 걸리면 걸린 표시(예: "[포토]"), 아니면 None."""
    match = TAG_RE.search(title)
    return f"[{match.group(1)}]" if match else None
