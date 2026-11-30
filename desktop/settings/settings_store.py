"""데스크톱 앱의 개인 설정을 읽고 빠진 값에 기본값을 적용한다."""

import json
import logging
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Never

CONFIG_PATH = Path(__file__).resolve().parents[1] / "data" / "config.json"
_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class AppSettings:
    """데스크톱 앱의 개인 설정과 MVP 기본값."""

    display_enabled: bool = True
    display_interval_minutes: int = 30
    show_over_other_windows: bool = True
    toggle_hotkey: str = "Ctrl+Alt+N"


DEFAULT_SETTINGS = AppSettings()


def _rejectJsonConstant(token: str) -> Never:
    """JSON 표준에서 허용하지 않는 숫자 상수를 거부한다."""
    raise ValueError(f"JSON에서 허용하지 않는 숫자 상수 {token}")


def loadSettings(configPath: Path = CONFIG_PATH) -> AppSettings:
    """개인 설정 파일을 읽고 누락 항목과 읽기 오류에 기본값을 적용한다."""
    try:
        with configPath.open(encoding="utf-8-sig") as configFile:
            configData = json.load(configFile, parse_constant=_rejectJsonConstant)
    except FileNotFoundError:
        return DEFAULT_SETTINGS
    except (OSError, ValueError, RecursionError) as error:
        _LOGGER.warning("설정 파일 %s 읽기 실패. 기본값을 사용합니다. %s", configPath, error)
        return DEFAULT_SETTINGS

    if not isinstance(configData, dict):
        _LOGGER.warning(
            "설정 파일 %s의 최상위 값이 JSON 객체여야 합니다. 기본값을 사용합니다.", configPath
        )
        return DEFAULT_SETTINGS

    settingsValues: dict[str, bool | int | str] = {}
    for settingField in fields(AppSettings):
        key = settingField.name
        defaultValue = settingField.default
        value = configData.get(key, defaultValue)
        # bool은 int의 서브클래스이므로 정확한 자료형을 비교한다.
        if type(value) is not type(defaultValue):
            _LOGGER.warning(
                "설정 파일 %s의 %s 항목 자료형 오류. 기본값을 사용합니다.", configPath, key
            )
            value = defaultValue
        settingsValues[key] = value

    return AppSettings(**settingsValues)
