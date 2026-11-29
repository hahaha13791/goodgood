"""파트끼리 같이 쓰는 경로와 주소.

개발 중에는 각자 편한 경로를 써도 되고, 최종 통합 때 이 값으로 맞춘다.
한 파트만 쓰는 경로(DB, 디버그 폴더, 앱 설정 파일)는 각자 폴더에서 정한다.
목업 경로는 shared/mock/에 따로 있다.
"""

from pathlib import Path

# 저장소 맨 위 폴더
ROOT = Path(__file__).resolve().parent.parent

# C가 쓰고 B가 앱에 내보내는 프레임 (git 제외): frames/{id}/frame_00.png … + meta.json
FRAMES_DIR = ROOT / "generated" / "frames"

# 실제 B 서버 주소. 목업 서버는 다른 포트(shared/mock의 MOCK_SERVER_URL)를 써서 둘을 동시에 띄울 수 있다.
SERVER_URL = "http://127.0.0.1:8000"
