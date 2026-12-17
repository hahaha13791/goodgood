# 뉴스 시각화 (goodgood)

오늘의 주요 뉴스를 **바탕화면 위를 돌아다니는 작은 움직이는 그림**으로 보여 주는 Windows 데스크톱 앱입니다.
그림 위에 마우스를 올리면 기사 제목과 요약 카드가 열리고, 바로 원문으로 갈 수 있습니다.

![화면 위를 움직이는 뉴스 그림](desktop/docs/p16-overlay-motion.gif)

## 어떻게 동작하나

| 파트 | 폴더 | 하는 일 |
| --- | --- | --- |
| A 데스크톱 앱 | `desktop/` | 서버에서 다음 기사를 받아 그림 6장을 플립북으로 띄움. 전체화면·자리 비움일 때는 숨김 |
| B 서버 | `server/` | 30분마다 트렌드 RSS·네이버 뉴스를 모으고, Gemini로 분류·중요도를 매겨 SQLite에 저장. `127.0.0.1:8000`에서 API 제공 |
| C 그림 만들기 | `image_pipeline/` | 기사 사진의 배경을 지워 선화로 바꿈. 사진을 못 쓰면 Claude로 그리고, 그것도 안 되면 카테고리 기본 그림을 씀 |

파트끼리 주고받는 데이터 모양은 `shared/schemas/`에 있습니다.

## 실행 요건

- **Windows 10/11** (전체화면 감지 등 Windows API를 씀)
- **Python 3.12**와 Python Launcher(`py`)
- **API 키** (`.env`에 넣음)

  | 이름 | 꼭 필요? | 없으면 | 받는 곳 |
  | --- | --- | --- | --- |
  | `AI_API_KEY` | 필요 | 기사 분석을 안 해서 화면에 아무것도 안 나옴 | [Google AI Studio](https://aistudio.google.com/apikey) |
  | `NAVER_CLIENT_ID`, `NAVER_CLIENT_SECRET` | 선택 | RSS 기사만 모음 | [NAVER API HUB](https://guide.ncloud-docs.com/docs/apihub-use) (뉴스 검색) |
  | `ANTHROPIC_API_KEY` | 선택 | 사진을 못 쓰는 기사는 기본 그림으로 나옴 | [Claude Console](https://platform.claude.com/settings/keys) |

  키가 하나도 없으면 아래 [오프라인 데모](#오프라인-데모)로 실행할 수 있습니다.

## 설치 (처음 한 번)

저장소 루트에서 PowerShell로 실행합니다.

```powershell
git clone https://github.com/hahaha13791/goodgood.git
cd goodgood
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m image_pipeline.download_models   # 배경 지우기 모델(약 170MB)
Copy-Item .env.example .env                                     # 그다음 .env를 열어 키를 채움
```

## 실행

창 두 개를 씁니다. 모든 명령은 저장소 루트에서 실행합니다.

```powershell
# 창 1: 서버 (켜 두기)
.\.venv\Scripts\python.exe -m server.api

# 창 2: 앱
.\.venv\Scripts\python.exe -m desktop.main
```

- 서버를 처음 켜면 수집 → 분석 → 그림 만들기까지 몇 분 걸립니다. 그동안 앱에는 그림이 나오지 않습니다.
- 서버가 켜졌는지는 브라우저에서 <http://127.0.0.1:8000/health>로 확인합니다.
- 앱은 작업 표시줄 트레이 아이콘의 메뉴로 다룹니다: **지금 뉴스 보기**, 최근 본 뉴스, 뉴스 표시 일시정지, 설정 등.
- `Ctrl+Alt+N`으로 그림을 보이거나 숨깁니다. 단축키는 설정에서 바꿀 수 있습니다.
- Windows PowerShell 5.1에서는 서버 로그가 빨간 글씨(`NativeCommandError`)로 보일 수 있는데, 오류가 아닙니다.

## 오프라인 데모

인터넷이나 API 키 없이, 저장소에 들어 있는 기사 묶음(`demo_data/`)만으로 실행합니다.

```powershell
$env:DEMO = "1"; .\.venv\Scripts\python.exe -m server.api   # 창 1
.\.venv\Scripts\python.exe -m desktop.main                    # 창 2
```

데모 묶음을 지금 DB의 기사로 다시 만들려면 서버를 일반 모드로 돌린 뒤 `python -m server.demo export`를 실행합니다.

## 개발

```powershell
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\ruff.exe check .
```

- 다른 파트 없이 작업할 때는 목업 서버(`python -m shared.mock.mock_server`, 포트 8001)를 씁니다. 자세한 내용은 [shared/mock/README.md](shared/mock/README.md)
- A·B·C를 함께 실제 키로 확인하는 절차: [통합 테스트 체크리스트](docs/abc-integration-verification.md)
- 팀 규칙(이름 규칙, 브랜치, 커밋): [코드 컨벤션 Discussion #11](https://github.com/hahaha13791/goodgood/discussions/11)
