# 뉴스 시각화

## A·B·C 통합 테스트

[Windows 통합 테스트 체크리스트](docs/abc-integration-verification.md)를 따라 API 키를 준비하고 실제 기사, 이미지, 데스크톱 이벤트를 확인합니다.

## A 파트 Windows 개발환경

Windows용 Python 3.12와 Python Launcher(`py`)가 필요합니다. 저장소 루트의 PowerShell에서 실행합니다.
PySide6와 개발 도구는 루트의 `requirements.txt`에 정의되어 있습니다.

```powershell
py -3.12 -m venv .venv
$venvPython = '.\.venv\Scripts\python.exe'
& $venvPython --version
& $venvPython -m pip install -r requirements.txt
& $venvPython -m pip check
& $venvPython -c "import desktop; from PySide6 import QtWidgets; print(QtWidgets.__name__)"
& $venvPython -m pytest
& $venvPython -m ruff check .
```

- `desktop/`에 데스크톱 앱 코드를 둡니다.
- `desktop/settings/`에 앱 설정 관리 코드를 둡니다.
- `tests/desktop/`에 데스크톱 테스트를 둡니다.
- `desktop/data/`는 Git에서 제외되는 개인 설정 및 임시 데이터 경로입니다.

## A 파트 앱 실행

```powershell
.\.venv\Scripts\python.exe -m desktop.main
```

[팀 코드 컨벤션](https://github.com/hahaha13791/goodgood/discussions/11)
