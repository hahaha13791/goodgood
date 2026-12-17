# goodgood A·B·C 통합 테스트 체크리스트

Windows PC 한 대에서 실제 기사 수집부터 오버레이와 노출 기록까지 확인합니다. B 서버가 기사를 수집·분석해 C 이미지 생성을 호출하고, A 앱은 B에서 기사와 이미지를 받습니다.

## 1. 테스트 폴더 준비

- [ ] [A P16 PR #230](https://github.com/hahaha13791/goodgood/pull/230)에 **Merged** 표시가 있습니다.
- [ ] 기존 A 앱은 트레이 → **앱 종료**, 기존 B 서버는 실행 창에서 **Ctrl+C**로 종료했습니다.

VS Code의 PowerShell에서 한 줄씩 실행합니다. 어떤 줄이 실패하면 그 단계부터 해결합니다. `goodgood-test`가 이미 있으면 새 폴더 이름을 정하고 이후 명령에도 같은 경로를 사용합니다.

~~~powershell
Set-Location $env:USERPROFILE
git clone https://github.com/hahaha13791/goodgood.git goodgood-test
Set-Location "$env:USERPROFILE\goodgood-test"
git switch main
git pull --ff-only
git rev-parse --short HEAD

py -3.12 -V
py -3.12 -m venv .venv
$env:PYTHONUTF8 = '1'
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
& .\.venv\Scripts\python.exe -m pip check
& .\.venv\Scripts\python.exe -m image_pipeline.download_models
~~~

- [ ] 커밋 SHA를 기록했습니다.
- [ ] `pip check`에 `No broken requirements found.`가 표시됐습니다.
- [ ] 모델 준비가 끝나고 `받음: u2net`이 표시됐습니다.

`PYTHONUTF8=1`은 일부 한국어 Windows에서 pip가 `requirements.txt`의 한글 주석을 CP949로 읽어 실패하는 경우를 막습니다. 새 복제본에는 DB·프레임·디버그 파일이 따로 생성됩니다. 배경 제거 모델은 이미 받았다면 사용자 캐시에서 재사용됩니다.

## 2. API 키 발급과 입력

| 환경변수 | 언제 필요한가 | 발급 위치 |
| --- | --- | --- |
| `AI_API_KEY` | **실제 통합 필수.** B가 새 기사를 Gemini로 분석할 때 사용합니다. | Google AI Studio에서 프로젝트를 선택하고 키를 생성합니다. [API 키 페이지](https://aistudio.google.com/apikey) |
| `NAVER_CLIENT_ID`, `NAVER_CLIENT_SECRET` | RSS 수집량이 부족할 때 동작하는 NAVER 뉴스 검색까지 확인하려면 두 값이 필요합니다. | NAVER Cloud 콘솔의 **Application Services → NAVER API HUB → Application**에서 **NAVER 검색 → 뉴스**를 등록하고 인증정보를 확인합니다. [Application 가이드](https://guide.ncloud-docs.com/docs/apihub-application) |
| `ANTHROPIC_API_KEY` | 사진을 쓸 수 없을 때 C가 Claude로 그림을 만드는 경로를 확인하려면 필요합니다. | Claude Console에서 워크스페이스를 선택하고 키를 생성합니다. [API 키 페이지](https://platform.claude.com/settings/keys) |

~~~powershell
if (-not (Test-Path -LiteralPath '.env')) {
    Copy-Item -LiteralPath '.env.example' -Destination '.env'
}
notepad.exe .env
~~~

`.env`의 각 `이름=` 뒤에 발급받은 값을 붙여 넣고 저장합니다. 사용하지 않는 선택 키는 빈 값으로 둡니다. 키는 채팅, 캡처, 팀 문서, 커밋에 넣지 않습니다. 아래 명령은 설정 여부만 출력합니다. 같은 이름의 환경변수가 이미 설정되어 있으면 B는 그 값을 먼저 사용합니다.

~~~powershell
@'
import os
from dotenv import load_dotenv

load_dotenv(".env")
for key in ("AI_API_KEY", "NAVER_CLIENT_ID", "NAVER_CLIENT_SECRET", "ANTHROPIC_API_KEY"):
    print(key, "OK" if os.getenv(key, "").strip() else "EMPTY")
'@ | & .\.venv\Scripts\python.exe -
git check-ignore .env
~~~

- [ ] `AI_API_KEY OK`를 확인했고 선택 키의 설정 여부를 기록했습니다.
- [ ] `git check-ignore .env`에 `.env`가 표시됐습니다.

## 3. B 실행과 실제 기사 확인

**터미널 1**에서 서버를 시작합니다. 테스트가 끝날 때까지 이 창을 그대로 둡니다.

~~~powershell
Set-Location "$env:USERPROFILE\goodgood-test"
New-Item -ItemType Directory -Force -Path 'generated\server' | Out-Null
$env:PYTHONUTF8 = '1'
$env:PYTHONUNBUFFERED = '1'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
& .\.venv\Scripts\python.exe -m server.api 2>&1 |
    Tee-Object -FilePath 'generated\server\integration.log'
~~~

**터미널 2**에서 아래 명령을 실행합니다. 이후 파일·로그·DB 조회에도 이 창을 씁니다.

~~~powershell
Set-Location "$env:USERPROFILE\goodgood-test"
$baseUrl = 'http://127.0.0.1:8000'
# 응답에 charset이 없어 PowerShell 5.1이 한글을 깨뜨리므로 UTF-8로 직접 읽습니다. 204는 $null입니다.
function Get-ApiJson($path) {
    $response = Invoke-WebRequest -UseBasicParsing "$baseUrl$path"
    if ($response.StatusCode -eq 204) { return $null }
    [System.Text.Encoding]::UTF8.GetString($response.RawContentStream.ToArray()) | ConvertFrom-Json
}
Get-ApiJson '/health'
(Get-ApiJson '/feed').items |
    Select-Object id, title, frames_url | Format-Table -Wrap
$nextItem = Get-ApiJson '/next'
if ($nextItem) { $nextItem | Select-Object id, title, frames_url } else { '/next 204: no eligible article' }
~~~

- [ ] `/health`의 `ok`가 `True`이고 이번 실행의 `last_collected_at`이 표시됩니다.
- [ ] `/feed`에서 그림이 준비된 기사를 확인했습니다. 이벤트 검증에는 새 기사 두 건이 필요합니다.
- [ ] `/next`가 200이고 `id`·`title`·`frames_url`이 표시됩니다. 조회해도 노출 기록은 생기지 않습니다.

`/feed`가 비어 있으면 1~2분 뒤 다시 조회합니다. 계속 비면 수집·분석·프레임 중 마지막 성공 지점을 확인합니다. Gemini 키 없음 경고가 나오면 `.env`를 고치고 서버를 다시 켭니다. `/feed`에 기사가 있어도 최근 60분 안에 본 기사, 원문을 연 기사, 세 번 본 기사, 수집 후 24시간이 지난 기사, 프레임이 온전하지 않은 기사는 `/next`에서 빠질 수 있습니다.

~~~powershell
Select-String -Path 'generated\server\integration.log' -Pattern '수집 끝|분석 끝|AI_API_KEY|AI 분석 실패|RSS 수집 실패|네이버 검색 실패|프레임'
~~~

## 4. C 이미지와 생성 기록 대조

터미널 2에서 `/next`가 200을 반환한 뒤 실행합니다. `/frames/library/default_life/`를 받았다면 실제 폴더는 `generated/frames/library/default_life`입니다. 같은 기사에 재생성 기록이 여러 개 있으면 기사 ID와 프레임 경로가 모두 일치하는 최신 `result.json`을 찾습니다.

먼저 A가 받을 주소에서 프레임 여섯 장을 요청합니다.

~~~powershell
$framePrefix = $nextItem.frames_url
0..5 | ForEach-Object {
    $frameUrl = "{0}{1}frame_{2:D2}.png" -f $baseUrl, $framePrefix, $_
    (Invoke-WebRequest -UseBasicParsing -Uri $frameUrl).StatusCode
}
~~~

여섯 번 모두 HTTP 200인지 확인한 뒤, 로컬 파일 규격과 생성 기록을 대조합니다.

~~~powershell
@'
import json
import sys
from pathlib import Path
from PIL import Image

article_id, frames_url = sys.argv[1:3]
frame_dir = "generated" + frames_url.rstrip("/")
frames = Path(frame_dir)
expected = {f"frame_{index:02d}.png" for index in range(6)}
actual_names = {path.name for path in frames.glob("frame_*.png") if path.is_file()}
if actual_names != expected:
    raise SystemExit(f"Expected frame_00.png through frame_05.png in {frames}")
for name in sorted(expected):
    with Image.open(frames / name) as image:
        image.load()
        if image.format != "PNG" or image.size != (256, 256):
            raise SystemExit(f"Invalid PNG: {name}")
        if image.convert("RGBA").getchannel("A").getextrema()[0] == 255:
            raise SystemExit(f"No transparency: {name}")

records = Path("generated/debug").glob(f"{article_id}*/result.json")
for path in sorted(records, key=lambda p: p.stat().st_mtime_ns, reverse=True):
    record = json.loads(path.read_text(encoding="utf-8"))
    actual_dir = record.get("frame_dir", "").replace(chr(92), "/").rstrip("/")
    if record.get("id") == article_id and actual_dir == frame_dir:
        print(path)
        for key in ("source", "frame_dir", "photo_error", "ai_error", "quality"):
            print(f"{key} = {record.get(key)}")
        break
else:
    raise SystemExit("No result.json matched the article ID and frame directory.")
'@ | & .\.venv\Scripts\python.exe - $nextItem.id $nextItem.frames_url
~~~

- [ ] `frame_00.png`부터 `frame_05.png`까지 256×256 투명 PNG 6장을 읽고 HTTP 200을 확인했습니다.
- [ ] 같은 ID·경로의 `result.json`을 찾았습니다. `source`는 `photo`(기사 사진), `ai`(AI 그림), `default`(기본 그림) 중 확인한 값을 기록합니다. `ai`에는 이전에 저장된 그림을 재사용한 경우도 포함됩니다.

## 5. A 실행과 화면 확인

**터미널 3**에서 A 앱을 시작합니다. 터미널 2는 조회용으로 비워 둡니다.

~~~powershell
Set-Location "$env:USERPROFILE\goodgood-test"
& .\.venv\Scripts\python.exe -m desktop.main
~~~

작업표시줄 오른쪽 아래 트레이 아이콘을 확인합니다. 시작할 때 뜬 기사가 있으면 끝날 때까지 기다립니다. 다음 테스트는 트레이의 **지금 뉴스 보기**가 활성화됐을 때 시작합니다.

- [ ] 선택한 모니터 안에서 그림이 가로·세로로 움직입니다.
- [ ] 그림에 마우스를 올리면 기사 카드가 열리고 움직임이 멈춥니다.
- [ ] 영상을 전체화면으로 바꾸면 그림이 숨고, 해제하면 같은 위치에서 이어집니다.
- [ ] 모니터가 두 대 이상이면 설정에서 표시 화면을 바꿔 다음 그림이 그 모니터에 뜨는지 확인합니다. 한 대면 이 항목은 미검증으로 적습니다.

## 6. 첫 기사에서 자동 숨김과 직접 닫기 구분

터미널 2에서 앱이 다음에 받을 기사 ID와 제목을 조회합니다. 조회만 하면 표시 기록은 생기지 않습니다. 아래 블록으로 기사 ID별 원본 로그와 A 앱이 사용하는 전체화면 판정을 0.5초마다 확인합니다. 창 제목과 무관하게 판단합니다.

~~~powershell
$first = Get-ApiJson '/next'
if (-not $first.id) { throw 'No eligible article.' }
$first | Select-Object id, title
$logPath = (Resolve-Path -LiteralPath 'generated\server\integration.log').Path

$sample = Start-Job -ArgumentList (Get-Location).Path,$logPath,$first.id -ScriptBlock {
    param($repoPath, $logPath, $articleId)
    Set-Location -LiteralPath $repoPath
    $env:PYTHONUNBUFFERED = '1'
@'
import re
import sys
from datetime import datetime
from pathlib import Path
from time import sleep

from desktop.system.do_not_disturb import isForegroundFullscreen

path = Path(sys.argv[1])
event = re.compile(r"\uc774\ubca4\ud2b8 (shown|opened) " + re.escape(sys.argv[2]) + r"\s*$", re.M)
previous = None
while True:
    before = isForegroundFullscreen()
    raw = path.read_bytes()
    encoding = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    events = event.findall(raw.decode(encoding, errors="replace"))
    after = isForegroundFullscreen()
    if before == after:
        current = (after, events.count("shown"), events.count("opened"))
        if current != previous:
            time = datetime.now().strftime("%H:%M:%S")
            print(f"{time} fullscreen={after} shown={current[1]} opened={current[2]}")
            previous = current
    sleep(0.5)
'@ | & .\.venv\Scripts\python.exe - $logPath $articleId
    if ($LASTEXITCODE -ne 0) { throw 'Event sampling failed.' }
}
~~~

1. `Receive-Job $sample -Keep`로 `fullscreen=False shown=0 opened=0`이 나온 뒤 시작합니다.
2. **지금 뉴스 보기**로 그림을 띄워 카드 제목이 미리 조회한 제목과 같은지 확인합니다. 제목이 다르면 작업을 중지하고 새 기사로 다시 시작합니다.
3. 동영상을 전체화면으로 바꿔 그림이 숨는 상태를 **5초 이상** 유지합니다. 이때는 터미널을 클릭하지 않습니다.
4. 전체화면을 풀고 그림이 이어지는 것을 확인합니다. 그림이 여전히 보일 때 트레이의 **오버레이 숨기기** 또는 설정된 단축키(기본 `Ctrl+Alt+N`)로 닫습니다. 총 20초 동안 보이면 자동 종료도 `shown`을 보내므로, 그림이 먼저 사라진 경우 새 기사로 다시 확인합니다.
5. 터미널 2로 돌아와 아래 명령으로 결과를 확인하고 수집 작업을 끝냅니다.

~~~powershell
Receive-Job $sample -Keep
Select-String -LiteralPath $logPath -Pattern "이벤트 (shown|opened) $($first.id)\s*$"
Stop-Job $sample
Remove-Job $sample
~~~

- [ ] 표시 전 `shown=0 opened=0`, 전체화면 중 `shown=0 opened=0`, 직접 닫은 뒤 `shown=1 opened=0`입니다. 적어도 한 번은 `fullscreen=True`가 나와야 합니다.
- [ ] 전체화면 동안 `shown`이 늘지 않았고, 원본 로그에는 첫 기사 ID의 `shown`이 정확히 한 줄 있습니다.

## 7. 둘째 기사에서 원문 열기와 중복 확인

터미널 2에서 다음 기사 ID와 제목을 미리 확인합니다. 첫 기사와 다른 ID이고, 시작 전 그 ID의 이벤트가 없는지 확인합니다.

~~~powershell
$second = Get-ApiJson '/next'
if (-not $second.id -or $second.id -eq $first.id) { throw 'A different eligible article is needed.' }
$second | Select-Object id, title
$secondPattern = "이벤트 (shown|opened) $($second.id)\s*$"
Select-String -LiteralPath $logPath -Pattern $secondPattern
~~~

1. **지금 뉴스 보기**로 그림을 띄워 카드 제목을 대조하고 **원문 열기**를 누릅니다. 기본 브라우저에서 실제 기사 원문이 열리는지 봅니다.
2. 터미널 2에서 `Select-String -LiteralPath $logPath -Pattern $secondPattern`을 실행합니다. 요청이 비동기로 들어오므로 필요하면 다시 조회합니다. 그림이 여전히 보일 때 `shown`과 `opened`가 한 줄씩 기록된 것을 확인합니다.
3. 보이는 그림을 **오버레이 숨기기**로 닫고 같은 명령을 다시 실행합니다. 그림이 먼저 자동 종료됐다면 새 기사로 다시 시험합니다.

- [ ] 원문을 연 뒤와 오버레이를 직접 닫은 뒤 모두 `shown`·`opened`가 각 1회입니다. 로그에 찍히는 순서는 달라질 수 있습니다.

전송 횟수는 기사 ID별 로그로 확인합니다. B의 SQLite에서는 60분 이내 중복 `shown`이 합쳐집니다.

## 8. DB 확인과 팀 공유

~~~powershell
@'
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

uri = Path("generated/server/news.db").resolve().as_uri() + "?mode=ro"
with closing(sqlite3.connect(uri, uri=True, timeout=3)) as db:
    for article_id in sys.argv[1:]:
        row = db.execute(
            "SELECT id, shown_count, last_shown_at, opened_at FROM article_views WHERE id = ?",
            (article_id,),
        ).fetchone()
        print(article_id, row)
'@ | & .\.venv\Scripts\python.exe - $first.id $second.id
~~~

- [ ] 첫 기사 `shown_count=1`, `last_shown_at` 값 있음, `opened_at=None`입니다.
- [ ] 둘째 기사 `shown_count=1`이며 `last_shown_at`과 `opened_at`에 값이 있습니다.

팀에 테스트 일시, 커밋 SHA, Windows 버전, 선택 API 설정 여부와 아래 표를 공유합니다. 결과는 **통과 / 실패 / 미검증** 중 하나로 적고, 샘플이나 목업을 썼다면 그 범위를 덧붙입니다.

| 확인 항목 | 결과 | 기사 ID / 증거 |
| --- | --- | --- |
| B 연결과 실제 RSS 수집 |  | `/health`, 수집 로그 |
| B Gemini 분석 후 `/feed`·`/next` |  | 기사 ID |
| C PNG 6장과 사진·AI·기본 그림 경로 |  | `frames_url`, `result.json` |
| A 이동·호버·전체화면 복구·모니터 선택 |  | 캡처 |
| A·B 자동 숨김 0회, 직접 닫기 `shown` 1회 |  | 단계별 로그, DB |
| A·B 원문 열기 `shown`·`opened` 각 1회, 직접 닫을 때 추가 0회 |  | 원문 URL, 로그, DB |

앱은 트레이 → **앱 종료**, 서버는 터미널 1에서 **Ctrl+C**로 종료합니다.
