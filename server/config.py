"""B 서버에서만 쓰는 경로와 숫자 상수.

파트끼리 같이 쓰는 값(프레임 폴더, 서버 주소)은 shared.config에 있다.
"""

from shared.config import ROOT

# DB는 다른 파트가 읽지 않는 B 전용이라 shared가 아니라 여기서 정한다. generated/는 git 제외.
DB_PATH = ROOT / "generated" / "server" / "news.db"

# 표 구조를 바꾸면 1 올린다. db.initDb가 PRAGMA user_version으로 비교한다.
SCHEMA_VERSION = 1
