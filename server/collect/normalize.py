"""수집한 기사의 URL 정규화, 기사 id, 시각 변환.

같은 기사가 추적용 값만 다른 주소로 들어와도 id가 같아야 INSERT OR IGNORE로 한 번만 저장된다.
"""

import hashlib
from datetime import datetime
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from server.db import KST, toDbTime


def normalizeUrl(url: str) -> str:
    """scheme·host 소문자, utm_* 와 fragment 제거, 쿼리 정렬, 끝 / 제거."""
    parts = urlsplit(url.strip())
    query = sorted(
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if not key.lower().startswith("utm_")
    )
    path = parts.path.rstrip("/")
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, urlencode(query), ""))


def articleId(url: str) -> str:
    """정규화한 URL의 SHA-1 앞 16자 (shared NewsBase.id 약속)."""
    return hashlib.sha1(normalizeUrl(url).encode()).hexdigest()[:16]


def parseTime(text: object) -> str | None:
    """RSS·네이버의 RFC 2822 시각을 DB 형식(KST)으로. 못 읽거나 문자열이 아니거나 미래면 None."""
    # 외부 응답이라 숫자·목록 같은 값이 올 수도 있다.
    if not isinstance(text, str) or not text:
        return None
    try:
        value = parsedate_to_datetime(text)
    except (TypeError, ValueError):
        try:
            value = datetime.fromisoformat(text)
        except ValueError:
            return None
    # 시간대가 없는 시각은 한국 기사라 KST로 본다.
    if value.tzinfo is None:
        value = value.replace(tzinfo=KST)
    # 한국 시각에 Z(UTC)를 붙이는 사이트가 있어(정책브리핑) 9시간 뒤로 읽힌다. 최신 기사로 앞서지 않게 버린다.
    if value > datetime.now(KST):
        return None
    return toDbTime(value)
