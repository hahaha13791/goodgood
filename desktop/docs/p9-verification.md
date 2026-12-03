# P9 Windows 통합 검증

## Windows 실행 결과

Windows 11에서 Python 3.12와 PySide6로 앱을 실행했습니다. 8001 목업에서 시스템 트레이로 메인 창 열기, 다른 프로세스가 전면에 있는 상태에서 전역 단축키로 이미지 숨기기, 전체화면 중 숨김과 해제 후 복구를 확인했습니다. 단축키 검증에는 테스트 설정의 `Ctrl+Alt+Shift+F11`을 사용했습니다.

뉴스 이미지는 PNG 6장을 8 FPS로 재생했습니다. 원문 열기를 요청한 기사에서 `opened`, 별도 기사의 20초 노출과 퇴장이 끝난 뒤 `shown`이 각각 HTTP 204를 받았습니다. 다음 기사를 가져오는 간격은 검증 중에만 앞당겼습니다. 설정에서 서버 상태 `정상`을 확인하고 15분 간격을 저장했습니다.

8000에서는 실제 B HTTP 핸들러를 준비된 기사와 임시 SQLite로 실행했습니다. 원문 열기 버튼으로 Windows 기본 브라우저가 로컬 검증 페이지를 열었습니다. 두 이벤트가 SQLite에 저장되고, 기사 소진 뒤 `/next`의 HTTP 204를 받으면 다음 조회를 기다리는 것도 확인했습니다.

![Windows에서 뉴스 이미지 표시, 전체화면 숨김, 해제 후 복구 및 설정 화면](p9-windows-verification.png)

## Windows에서 재현하기

저장소 루트에서 Python 3.12 가상환경을 활성화합니다. 터미널을 두 개 열고 목업 서버와 데스크톱 앱을 각각 실행합니다.

```powershell
python -m shared.mock.mock_server
```

```powershell
python -m desktop.main --server-url http://127.0.0.1:8001
```

1. 일반 창 위에 움직이는 이미지가 나오는지 확인합니다. 이미지에 마우스를 올려 뉴스 카드를 확인하고 **원문 열기**를 눌러 서버에 `opened`가 기록되는지 확인합니다.
2. 다른 노출에서는 마우스를 이미지와 카드 밖에 둡니다. 약 20초 뒤 이미지가 사라지고 서버에 `shown`이 기록됩니다.
3. 이미지가 떠 있을 때 다른 앱을 전체화면으로 전환한 뒤 해제합니다. 전체화면에서 이미지가 숨고, 해제하면 기존 이미지가 남은 노출 시간만큼 다시 표시됩니다.
4. 시스템 트레이 메뉴에서 표시를 숨겼다가 복구합니다. 설정의 단축키로도 확인합니다. 기본 단축키는 `Ctrl+Alt+N`입니다.
5. 트레이에서 설정을 열고 서버 상태가 `정상`인지 확인합니다. 표시 간격을 변경하고 저장한 뒤 설정을 다시 열어 값이 유지되는지 확인합니다. 트레이 메뉴에서 앱을 종료합니다.

## 서버 오류 재현하기

실행 중인 목업 서버를 종료합니다. 목업을 실행할 터미널에서 `MOCK_SCENARIO`를 설정하고 다시 실행하면 앱의 요청에도 같은 오류가 적용됩니다.

```powershell
$env:MOCK_SCENARIO = 'corrupt_frame'
python -m shared.mock.mock_server
```

| 시나리오 | 확인할 결과 |
| --- | --- |
| `empty` | HTTP 204를 받은 뒤 다음 조회를 기다립니다. |
| `server_error`, `slow` | 요청 실패 또는 시간 초과를 기록하고 다음 조회를 예약합니다. |
| `bad_json`, `next_title_missing` | 잘못된 기사로 이미지를 띄우지 않고 다음 조회를 예약합니다. |
| `missing_frame`, `corrupt_frame` | 불완전한 프레임으로 이미지를 띄우지 않고 다음 조회를 예약합니다. |
| `events_error` | 이벤트 요청 실패를 기록하고 다음 기사 조회를 계속합니다. |

정상 응답으로 되돌릴 때는 서버를 종료하고 `Remove-Item Env:MOCK_SCENARIO`를 실행한 뒤 서버를 다시 시작합니다. 다음 설정 주기에 복구를 확인하거나 앱을 다시 실행해 즉시 조회할 수 있습니다.

## 자동 검증

```powershell
python -m pytest -q
ruff check .
ruff format --check .
git diff --check
```

목업과 B의 `/health`, `/next`, `/frames`, `/events`를 확인하는 통합 테스트만 실행하려면 아래 명령을 사용합니다. B 테스트는 준비된 기사와 임시 SQLite를 사용하며 외부 수집을 비활성화합니다.

```powershell
python -m pytest -q tests/desktop/test_feed_integration.py
```

