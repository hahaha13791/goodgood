"""B 서버에서만 쓰는 경로와 숫자 상수.

파트끼리 같이 쓰는 값(프레임 폴더, 서버 주소)은 shared.config에 있다.
"""

import os

from shared.config import ROOT

# 오프라인 데모(DEMO=1): 수집·분석·C 호출 없이 demo_data/ 묶음의 기사만 내보낸다.
# 주의: 이 파일을 import할 때 읽으므로 .env가 아니라 서버를 켜는 셸에서 정한다.
DEMO_MODE = os.getenv("DEMO") == "1"

# DB는 다른 파트가 읽지 않는 B 전용이라 shared가 아니라 여기서 정한다. generated/는 git 제외.
# 데모 DB는 켤 때마다 새로 만들어서, 평소 수집한 DB를 덮지 않게 파일을 나눈다.
DB_PATH = ROOT / "generated" / "server" / ("demo.db" if DEMO_MODE else "news.db")

# 오프라인 데모 묶음. 발표 PC에서도 같은 기사가 나오게 git에 올린다(B 전용).
DEMO_DIR = ROOT / "demo_data"
# 데모 프레임을 둘 generated/frames/ 아래 폴더. 일반 기사와 같은 경로에 덮어쓰지 않으려고 나눈다.
DEMO_FRAMES_SUBDIR = "demo"
# 내보낼 기사 수. 시연 몇 분 동안 돌아가기에 넉넉하고, 저장소가 커지지 않을 만큼만 둔다.
DEMO_ARTICLE_LIMIT = 20

# 표 구조를 바꾸면 1 올린다. db.initDb가 PRAGMA user_version으로 비교한다.
SCHEMA_VERSION = 1

# 수집한 지 이만큼 지난 기사는 지운다. /next는 24시간 안의 기사만 내보내지만, 너무 일찍 지우면
# 같은 기사가 다시 수집되어 이미 열어본 기사가 또 나올 수 있어서 넉넉히 둔다.
ARTICLE_KEEP_DAYS = 30

# /next 후보 조건. 처음 정한 값이고 써 보면서 조정한다.
FRESH_HOURS = 24  # 이보다 오래전에 모은 기사는 내보내지 않는다
SHOWN_COOLDOWN_MIN = 60  # 보여준 기사는 이 시간 동안 다시 내보내지 않는다
SHOWN_MAX = 3  # 이만큼 보여준 기사는 더 내보내지 않는다

# 수집. 처음 정한 값이고 써 보면서 조정한다.
TRENDS_RSS_URL = "https://trends.google.com/trending/rss?geo=KR"
TOP_KEYWORDS = 20  # 인기 검색어 상위 몇 개까지 볼지 (RSS가 이보다 적게 주면 있는 만큼)
# 키워드 하나에서 가져올 기사 수. 2건이면 같은 사건이 두 번 나온다(2026-12-03 실제 수집 10개 키워드 중 여럿).
ARTICLES_PER_KEYWORD = 1
HTTP_TIMEOUT_SEC = 10  # 수집 HTTP 요청 하나의 제한 시간
# 네이버 검색은 NAVER API HUB 주소. 한도는 하루 25,000회·한 달 775,000회, 어느 쪽이든 넘으면 429로 막힌다.
NAVER_NEWS_URL = "https://naverapihub.apigw.ntruss.com/search/v1/news"
NAVER_MIN_INTERVAL_SEC = 0.05  # 키 하나당 초당 호출 한도(50rps)를 넘지 않게 호출 사이에 두는 간격
NAVER_DISPLAY = 10  # 키워드 하나로 검색해 볼 네이버 기사 수
# 수집 한 번에 모을 기사 수. 트렌드 기사가 이보다 적으면 네이버로 채운다.
# RSS가 키워드를 10개 준다. 더 크게 두면 네이버가 같은 키워드에 기사를 얹어 같은 사건이 다시 늘어난다.
COLLECT_TARGET = 10
# 키워드에 붙은 기사 제목이 모두 이 한글 비율보다 낮으면 해외 키워드로 보고 버린다.
# 오늘 RSS 기준 외국어 기사 0%, 한국 기사 47~96%.
HANGUL_MIN_RATIO = 0.3
OG_PAGE_MAX_BYTES = 512 * 1024  # og:image는 <head>에 있어서 기사 페이지는 앞부분만 읽는다
# og:image 주소에 이 말이 있으면 기사 사진이 아니라 언론사 로고·기본 그림으로 보고 버린다
OG_IMAGE_SKIP_WORDS = ("logo", "default", "noimage", "no_image", "no-image", "blank")
# 사진 없는 네이버 기사의 기본 그림(NEWS 아이콘). 파일 이름 날짜가 바뀌어도 걸리게 폴더까지만 보고,
# 다른 사이트 사진이 걸리지 않게 호스트까지 맞춘다
OG_IMAGE_SKIP_PREFIXES = ("ssl.pstatic.net/static.news/image/news/ogtag/",)
COLLECT_INTERVAL_MIN = 30  # 수집 주기

# 분석. 제목에 이 표시가 대괄호로 붙은 기사는 뉴스가 아니라고 보고 AI 없이 거른다.
# 대괄호 표시만 쓴다. "할인"·"수상" 같은 낱말은 진짜 뉴스에도 나와서 AI 중요도에 맡긴다.
RULE_TAGS = ("광고", "AD", "PR", "포토", "포토뉴스", "사진", "부고", "인사", "게시판")

# AI 분석. OpenAI 형식 주소라 다른 회사 모델로 바꿀 때는 주소·모델·키만 바꾼다.
AI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
AI_MODEL = "gemini-3.5-flash-lite"
# 한 번에 보내는 기사 수. 크면 호출이 줄지만 응답 하나가 깨질 때 같이 기본값이 되는 기사가 늘어난다.
AI_BATCH_SIZE = 10
AI_TIMEOUT_SEC = 30  # 기사 10건 응답은 보통 몇 초. 무료 등급이 느릴 때를 넉넉히 본다
AI_RETRY_WAIT_SEC = 5  # 한도 초과·서버 혼잡은 잠깐 뒤에 풀리는 일이 많아 바로 다시 보내지 않는다
AI_DEFAULT_IMPORTANCE = (
    3  # AI 응답의 중요도 값이 틀렸을 때 쓰는 값. 보통으로 두어 숨기지도 앞세우지도 않는다
)
HIDE_IMPORTANCE_MAX = (
    2  # 중요도가 이 값 이하인 기사는 hidden으로 두어 그림도 만들지 않고 앱에도 보내지 않는다
)

# C 호출. 프레임을 못 받은 기사는 이만큼 시도하고 failed로 둔다.
GENERATE_MAX_ATTEMPTS = 3
GENERATE_INTERVAL_SEC = 30  # 그림이 필요한 기사가 없을 때 C 호출 작업이 다시 확인하는 간격
