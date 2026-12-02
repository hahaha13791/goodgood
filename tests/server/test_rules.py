"""server.analyzers.rules: 대괄호 표시로 광고·사진·부고 기사 거르기."""

import pytest

from server.analyzers.rules import ruleReason


@pytest.mark.parametrize(
    ("title", "reason"),
    [
        ("[광고] 겨울 패딩 최대 70% 할인", "[광고]"),
        ("[포토] 첫눈 내린 광화문", "[포토]"),
        ("[포토뉴스]소원 보내면 AI 답장", "[포토뉴스]"),
        ("【사진】 출근길 풍경", "[사진]"),
        ("[ ad ] 신제품 출시", "[ad]"),
        ("〔부고〕 홍길동씨 별세", "[부고]"),
        ("[인사] 행정안전부", "[인사]"),
        ("삼성전자 [PR] 보도자료", "[PR]"),
    ],
)
def test_tagged_titles_are_filtered(title, reason):
    assert ruleReason(title) == reason


@pytest.mark.parametrize(
    "title",
    [
        "정부, 전기요금 할인 확대",
        "전도연, 뉴욕비평가협회 여우주연상 수상",
        "[단독] 한화생명 개인정보 288명 유출",
        "[속보] 서울 첫눈",
        "광고 업계 불황 이어져",
        "포토라인에 선 전 장관",
        "[ADHD 치료제] 품귀 계속",
    ],
)
def test_real_news_is_not_filtered(title):
    assert ruleReason(title) is None
