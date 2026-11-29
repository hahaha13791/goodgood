"""목업 키트. 상대 파트가 아직 없을 때 대신 쓰는 가짜 데이터와 가짜 서버.

공통 경로(shared/config.py)와 분리해 둔다.
"""

from pathlib import Path

MOCK_DIR = Path(__file__).resolve().parent

# 목업 서버 주소. 실제 서버(8000)와 포트를 나눠, 개발 중 둘을 바꿔 가며 붙을 수 있게 한다.
MOCK_SERVER_PORT = 8001
MOCK_SERVER_URL = f"http://127.0.0.1:{MOCK_SERVER_PORT}"
