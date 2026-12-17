"""데스크톱 앱의 개인 설정을 읽고 검사하고 저장한다."""

import json
import logging
import ntpath
import os
from dataclasses import dataclass, fields
from pathlib import Path
from string import ascii_lowercase
from tempfile import NamedTemporaryFile
from typing import Never

CONFIG_PATH = Path(__file__).resolve().parents[1] / "data" / "config.json"
ALLOWED_DISPLAY_INTERVALS = (15, 30, 60)
_APP_DISPLAY_ACTIONS = ("show", "hide")
_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class AppSettings:
    """데스크톱 앱의 개인 설정과 MVP 기본값."""

    display_enabled: bool = True
    display_interval_minutes: int = 30
    show_over_other_windows: bool = True
    toggle_hotkey: str = "Ctrl+Alt+N"
    unlisted_app_action: str = "show"
    app_display_rules: tuple[tuple[str, str], ...] = ()
    overlay_screen_id: str = ""
    idle_detection_enabled: bool = True


DEFAULT_SETTINGS = AppSettings()


def normalizeExecutablePath(path: str) -> str:
    """Windows의 절대 .exe 경로를 파일시스템 조회 없이 정규화한다."""
    if not isinstance(path, str):
        raise ValueError("실행 파일 경로는 문자열이어야 합니다.")
    path = ntpath.normcase(path)
    drive, root, executable = ntpath.splitroot(path)
    isDrivePath = len(drive) == 2 and drive[0] in ascii_lowercase and drive[1] == ":"
    shareParts = drive[2:].split("\\")
    isUncPath = (
        drive.startswith("\\\\")
        and len(shareParts) == 2
        and all(part not in ("", ".", "..") for part in shareParts)
    )
    parts = executable.split("\\")
    if isUncPath:
        parts = shareParts + parts
    if (
        not root
        or not (isDrivePath or isUncPath)
        or ntpath.splitext(executable)[1] != ".exe"
        or any(part not in (".", "..") and part.endswith((".", " ")) for part in parts)
        or any(char in '<>:"|?*' or ord(char) < 32 for part in parts for char in part)
    ):
        raise ValueError("Windows 드라이브 또는 UNC의 절대 .exe 경로여야 합니다.")
    return ntpath.normpath(path)


def appDisplayAction(settings: AppSettings, executablePath: str | None) -> str:
    """실행 파일에 맞는 표시 동작을 반환하고 식별할 수 없으면 기본 동작을 적용한다."""
    if executablePath is None:
        return settings.unlisted_app_action
    try:
        executable = normalizeExecutablePath(executablePath)
    except ValueError:
        return settings.unlisted_app_action
    for path, action in settings.app_display_rules:
        if normalizeExecutablePath(path) == executable:
            return action
    return settings.unlisted_app_action


def _rejectJsonConstant(token: str) -> Never:
    """JSON 표준에서 허용하지 않는 숫자 상수를 거부한다."""
    raise ValueError(f"JSON에서 허용하지 않는 숫자 상수 {token}")


def _normalizeAppDisplayRules(
    value: object, configPath: Path | None
) -> tuple[tuple[str, str], ...]:
    """규칙을 검사하고 파일에서 읽을 때는 정상 규칙만 순서대로 유지한다."""
    if configPath is not None and isinstance(value, list):
        value = tuple(tuple(rule) if isinstance(rule, list) else rule for rule in value)
    if not isinstance(value, tuple):
        raise ValueError("실행 파일 경로와 동작 쌍의 목록이어야 합니다.")

    rules: dict[str, str] = {}
    for index, rule in enumerate(value, start=1):
        try:
            if not isinstance(rule, tuple) or len(rule) != 2:
                raise ValueError("실행 파일 경로와 표시 동작이 한 쌍이어야 합니다.")
            path, action = rule
            path = normalizeExecutablePath(path)
            if not isinstance(action, str) or action not in _APP_DISPLAY_ACTIONS:
                raise ValueError("표시 동작은 show 또는 hide여야 합니다.")
            if path in rules:
                raise ValueError("같은 실행 파일에 대한 규칙이 이미 있습니다.")
        except ValueError as error:
            if configPath is None:
                raise
            _LOGGER.warning(
                "설정 파일 %s의 app_display_rules %d번째 규칙을 건너뜁니다. %s",
                configPath,
                index,
                error,
            )
        else:
            rules[path] = action
    return tuple(rules.items())


def _normalizeSettingValue(
    key: str, value: object, defaultValue: object, configPath: Path | None = None
) -> object:
    """설정 한 항목을 검사하고 저장 또는 적용할 값을 반환한다."""
    if key == "app_display_rules":
        return _normalizeAppDisplayRules(value, configPath)
    if key == "toggle_hotkey":
        if not isinstance(value, str):
            raise ValueError("str 자료형이어야 합니다.")
        if not value.strip():
            raise ValueError("빈 문자열이나 공백만 있는 값일 수 없습니다.")
        return value

    expectedType = type(defaultValue)
    # bool은 int의 서브클래스이므로 정확한 자료형을 비교한다.
    if type(value) is not expectedType:
        raise ValueError(f"{expectedType.__name__} 자료형이어야 합니다.")
    if key == "display_interval_minutes" and value not in ALLOWED_DISPLAY_INTERVALS:
        raise ValueError(f"{ALLOWED_DISPLAY_INTERVALS} 중 하나여야 합니다.")
    if key == "unlisted_app_action" and value not in _APP_DISPLAY_ACTIONS:
        raise ValueError("표시 동작은 show 또는 hide여야 합니다.")
    if key == "overlay_screen_id" and value and not value.strip():
        raise ValueError("화면 ID는 공백만 있는 값일 수 없습니다.")
    return value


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

    settingsValues: dict[str, object] = {}
    for settingField in fields(AppSettings):
        key = settingField.name
        defaultValue = settingField.default
        value = configData.get(key, defaultValue)
        try:
            settingsValues[key] = _normalizeSettingValue(key, value, defaultValue, configPath)
        except ValueError as error:
            _LOGGER.warning(
                "설정 파일 %s의 %s 항목 오류. %s 기본값을 사용합니다.", configPath, key, error
            )
            settingsValues[key] = defaultValue

    return AppSettings(**settingsValues)


def validateSettings(settings: AppSettings) -> None:
    """개인 설정 객체를 검사하고 잘못된 항목이 있으면 ValueError를 발생시킨다."""
    _validatedSettingsValues(settings)


def _validatedSettingsValues(settings: AppSettings) -> dict[str, object]:
    """설정 전체를 검사하고 저장할 값으로 정규화한다."""
    if not isinstance(settings, AppSettings):
        raise TypeError("설정은 AppSettings 객체여야 합니다.")

    settingsValues: dict[str, object] = {}
    for settingField in fields(AppSettings):
        key = settingField.name
        try:
            settingsValues[key] = _normalizeSettingValue(
                key, getattr(settings, key), settingField.default
            )
        except ValueError as error:
            raise ValueError(f"{key} 항목은 {error}") from error
    return settingsValues


def saveSettings(settings: AppSettings, configPath: Path = CONFIG_PATH) -> None:
    """설정을 검사한 뒤 파일을 교체하고 실패하면 검사 또는 저장 예외를 전달한다."""
    settingsValues = _validatedSettingsValues(settings)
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
