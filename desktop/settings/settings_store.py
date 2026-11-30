"""데스크톱 앱의 개인 설정을 읽고 검사하고 저장한다."""

import json
import logging
import os
from dataclasses import dataclass, fields
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Never

CONFIG_PATH = Path(__file__).resolve().parents[1] / "data" / "config.json"
_ALLOWED_DISPLAY_INTERVALS = (15, 30, 60)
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


def _getSettingError(key: str, value: object, defaultValue: object) -> str | None:
    """설정 한 항목을 검사하고 오류가 있으면 이유를 반환한다."""
    if key == "toggle_hotkey":
        if not isinstance(value, str):
            return "str 자료형이어야 합니다."
        if not value.strip():
            return "빈 문자열이나 공백만 있는 값일 수 없습니다."
        return None

    expectedType = type(defaultValue)
    # bool은 int의 서브클래스이므로 정확한 자료형을 비교한다.
    if type(value) is not expectedType:
        return f"{expectedType.__name__} 자료형이어야 합니다."
    if key == "display_interval_minutes" and value not in _ALLOWED_DISPLAY_INTERVALS:
        return f"{_ALLOWED_DISPLAY_INTERVALS} 중 하나여야 합니다."
    return None


def loadSettings(configPath: Path = CONFIG_PATH) -> AppSettings:
    """개인 설정 파일을 읽고 누락, 읽기 및 유효성 오류에 기본값을 적용한다."""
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
        error = _getSettingError(key, value, defaultValue)
        if error is not None:
            _LOGGER.warning(
                "설정 파일 %s의 %s 항목 오류. %s 기본값을 사용합니다.", configPath, key, error
            )
            value = defaultValue
        settingsValues[key] = value

    return AppSettings(**settingsValues)


def validateSettings(settings: AppSettings) -> None:
    """개인 설정 객체를 검사하고 잘못된 항목이 있으면 ValueError를 발생시킨다."""
    if not isinstance(settings, AppSettings):
        raise TypeError("설정은 AppSettings 객체여야 합니다.")

    for settingField in fields(AppSettings):
        key = settingField.name
        error = _getSettingError(key, getattr(settings, key), settingField.default)
        if error is not None:
            raise ValueError(f"{key} 항목은 {error}")


def saveSettings(settings: AppSettings, configPath: Path = CONFIG_PATH) -> None:
    """설정을 검사한 뒤 파일을 교체하고 실패하면 검사 또는 저장 예외를 전달한다."""
    validateSettings(settings)
    settingsValues = {
        settingField.name: getattr(settings, settingField.name)
        for settingField in fields(AppSettings)
    }
    configPath.parent.mkdir(parents=True, exist_ok=True)

    tempPath: Path | None = None
    try:
        # 같은 파일 시스템에서 교체할 수 있도록 대상 디렉터리에 임시 파일을 둔다.
        with NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            errors="backslashreplace",  # 이전 JSON에서 읽은 서로게이트는 이스케이프로 보존한다.
            newline="\n",
            dir=configPath.parent,
            prefix=f".{configPath.name}.",
            suffix=".tmp",
            delete=False,
        ) as tempFile:
            tempPath = Path(tempFile.name)
            json.dump(settingsValues, tempFile, ensure_ascii=False, indent=4)
            tempFile.write("\n")
            tempFile.flush()
            os.fsync(tempFile.fileno())

        # Windows에서는 임시 파일의 핸들을 닫은 뒤 교체한다.
        tempPath.replace(configPath)
        tempPath = None
    finally:
        if tempPath is not None:
            try:
                tempPath.unlink(missing_ok=True)
            except OSError as error:
                _LOGGER.warning("설정 임시 파일 %s 정리 실패. %s", tempPath, error)
