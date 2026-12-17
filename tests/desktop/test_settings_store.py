"""데스크톱 설정의 기본값, 읽기, 검사 및 저장을 확인한다."""

import json
import logging
from collections.abc import Iterator
from dataclasses import FrozenInstanceError, asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Never, TextIO

import pytest

from desktop.settings import settings_store
from desktop.settings.settings_store import (
    DEFAULT_SETTINGS,
    AppSettings,
    appDisplayAction,
    loadSettings,
    normalizeExecutablePath,
    saveSettings,
    validateSettings,
)

EXPECTED_DEFAULTS = {
    "display_enabled": True,
    "display_interval_minutes": 30,
    "show_over_other_windows": True,
    "toggle_hotkey": "Ctrl+Alt+N",
    "unlisted_app_action": "show",
    "app_display_rules": (),
    "overlay_screen_id": "",
    "idle_detection_enabled": True,
}
CUSTOM_SETTINGS = AppSettings(
    display_enabled=False,
    display_interval_minutes=60,
    show_over_other_windows=False,
    toggle_hotkey="Ctrl+Shift+한글",
    unlisted_app_action="hide",
    app_display_rules=((r"c:\tools\editor.exe", "show"), (r"d:\tools\player.exe", "hide")),
    overlay_screen_id="stored-screen-id",
    idle_detection_enabled=False,
)
CUSTOM_CONFIG = asdict(CUSTOM_SETTINGS) | {
    "app_display_rules": [list(rule) for rule in CUSTOM_SETTINGS.app_display_rules]
}
ORIGINAL_CONFIG = b'{"display_enabled": true}\n'
INVALID_FIELD_VALUES = (
    pytest.param("display_enabled", 0, id="display-enabled-int"),
    pytest.param("show_over_other_windows", 1, id="show-over-windows-int"),
    pytest.param("display_interval_minutes", 30.0, id="interval-float"),
    pytest.param("display_interval_minutes", True, id="interval-bool"),
    pytest.param("display_interval_minutes", 45, id="interval-out-of-range"),
    pytest.param("toggle_hotkey", 1, id="hotkey-int"),
    pytest.param("toggle_hotkey", "", id="hotkey-empty"),
    pytest.param("toggle_hotkey", " \t\n", id="hotkey-whitespace"),
    pytest.param("unlisted_app_action", "invalid", id="default-app-action"),
    pytest.param("unlisted_app_action", True, id="default-app-action-bool"),
    pytest.param("app_display_rules", None, id="null-app-rules"),
    pytest.param("app_display_rules", {}, id="object-app-rules"),
    pytest.param("overlay_screen_id", None, id="screen-id-null"),
    pytest.param("overlay_screen_id", " \t", id="screen-id-whitespace"),
    pytest.param("idle_detection_enabled", "false", id="idle-detection-string"),
)


@pytest.fixture
def configPath(tmp_path: Path) -> Iterator[Path]:
    """테스트별 설정 경로를 제공하고 설정 파일을 실행 후 정리한다."""
    with TemporaryDirectory(dir=tmp_path) as configDirectory:
        yield Path(configDirectory) / "config.json"


def _assertSettingsWarning(caplog: pytest.LogCaptureFixture, *details: str) -> None:
    """설정 모듈이 지정한 내용을 경고로 기록했는지 확인한다."""
    assert any(
        name == settings_store.__name__
        and level == logging.WARNING
        and all(detail in message for detail in details)
        for name, level, message in caplog.record_tuples
    ), caplog.text


@pytest.mark.parametrize("settings", (DEFAULT_SETTINGS, AppSettings()), ids=("constant", "new"))
def test_settings_defaults(settings: AppSettings) -> None:
    """상수와 새 설정 객체에 MVP 기본값이 정확한 자료형으로 들어 있는지 확인한다."""
    values = asdict(settings)
    assert values == EXPECTED_DEFAULTS
    for key, expectedValue in EXPECTED_DEFAULTS.items():
        assert type(values[key]) is type(expectedValue)


def test_settings_are_immutable() -> None:
    """생성된 설정 객체의 필드를 바꿀 수 없는지 확인한다."""
    settings = AppSettings()
    with pytest.raises(FrozenInstanceError):
        settings.display_enabled = False
    assert settings.display_enabled is True


@pytest.mark.parametrize("encoding", ("utf-8", "utf-8-sig"))
def test_load_complete_config(configPath: Path, encoding: str) -> None:
    """정상 JSON은 UTF-8 BOM 유무에 관계없이 저장된 값을 반환한다."""
    configPath.write_text(
        json.dumps(asdict(CUSTOM_SETTINGS), ensure_ascii=False), encoding=encoding
    )
    assert loadSettings(configPath) == CUSTOM_SETTINGS


def test_load_missing_config_uses_defaults(configPath: Path) -> None:
    """파일이 없으면 파일을 생성하지 않고 기본값을 반환한다."""
    assert loadSettings(configPath) == DEFAULT_SETTINGS
    assert not configPath.exists()


def test_load_partial_config_fills_missing_fields(configPath: Path) -> None:
    """저장된 값은 유지하고 누락된 항목만 기본값으로 보완한다."""
    configPath.write_text(
        '{"display_enabled": false, "display_interval_minutes": 15}', encoding="utf-8"
    )

    assert loadSettings(configPath) == replace(
        DEFAULT_SETTINGS, display_enabled=False, display_interval_minutes=15
    )


def test_load_previous_settings_with_default_app_rules(configPath: Path) -> None:
    """앱 규칙이 없는 이전 버전 설정의 기존 값을 유지한다."""
    values = CUSTOM_CONFIG.copy()
    del values["unlisted_app_action"], values["app_display_rules"]
    configPath.write_text(json.dumps(values), encoding="utf-8")

    assert loadSettings(configPath) == replace(
        CUSTOM_SETTINGS, unlisted_app_action="show", app_display_rules=()
    )


def test_load_previous_settings_uses_automatic_screen(configPath: Path) -> None:
    """화면 설정이 없던 파일은 자동 표시를 사용하고 다른 값은 유지한다."""
    values = CUSTOM_CONFIG.copy()
    del values["overlay_screen_id"]
    configPath.write_text(json.dumps(values), encoding="utf-8")

    assert loadSettings(configPath) == replace(CUSTOM_SETTINGS, overlay_screen_id="")


def test_load_previous_settings_enables_idle_detection(configPath: Path) -> None:
    """자리 비움 감지 값이 없는 이전 설정에서는 감지를 기본으로 켠다."""
    values = CUSTOM_CONFIG.copy()
    del values["idle_detection_enabled"]
    configPath.write_text(json.dumps(values), encoding="utf-8")

    assert loadSettings(configPath) == replace(CUSTOM_SETTINGS, idle_detection_enabled=True)


def test_load_ignores_unknown_keys(configPath: Path) -> None:
    """개인 설정에 없는 JSON 키는 결과에서 제외한다."""
    values = asdict(CUSTOM_SETTINGS)
    values["server_url"] = "http://127.0.0.1:8001"
    configPath.write_text(json.dumps(values), encoding="utf-8")

    assert asdict(loadSettings(configPath)) == asdict(CUSTOM_SETTINGS)


@pytest.mark.parametrize(
    "sourceBytes",
    (
        pytest.param(b"[]", id="non-object"),
        pytest.param(b'{"display_enabled": false,}', id="malformed-json"),
        pytest.param(b'{"display_enabled": false, "unknown": NaN}', id="nan"),
        pytest.param(b'{"display_enabled": false, "unknown": Infinity}', id="positive-infinity"),
        pytest.param(b'{"display_enabled": false, "unknown": -Infinity}', id="negative-infinity"),
        pytest.param(b'{"toggle_hotkey": "\xff"}', id="invalid-utf8"),
    ),
)
def test_load_invalid_config_preserves_file_and_uses_defaults(
    configPath: Path, sourceBytes: bytes, caplog: pytest.LogCaptureFixture
) -> None:
    """해석할 수 없는 파일은 경고하고 원본을 보존한 채 기본값을 반환한다."""
    configPath.write_bytes(sourceBytes)

    assert loadSettings(configPath) == DEFAULT_SETTINGS
    _assertSettingsWarning(caplog, str(configPath))
    assert configPath.read_bytes() == sourceBytes


def test_load_read_error_uses_defaults(
    configPath: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """읽기 권한 오류는 경고한 뒤 파일을 보존하고 기본값을 반환한다."""
    configPath.write_bytes(ORIGINAL_CONFIG)

    def failOpen(path: Path, **_options: object) -> Never:
        """임시 설정 파일을 여는 작업에 권한 오류를 주입한다."""
        assert path == configPath
        raise PermissionError("설정 파일 읽기 권한 오류")

    with monkeypatch.context() as scopedPatch:
        scopedPatch.setattr(Path, "open", failOpen)
        assert loadSettings(configPath) == DEFAULT_SETTINGS

    _assertSettingsWarning(caplog, str(configPath), "설정 파일 읽기 권한 오류")
    assert configPath.read_bytes() == ORIGINAL_CONFIG


@pytest.mark.parametrize(("fieldName", "invalidValue"), INVALID_FIELD_VALUES)
def test_load_invalid_field_keeps_other_values(
    configPath: Path, fieldName: str, invalidValue: object, caplog: pytest.LogCaptureFixture
) -> None:
    """잘못된 항목만 경고하고 기본값으로 바꾸며 나머지 항목을 유지한다."""
    values = asdict(CUSTOM_SETTINGS)
    values[fieldName] = invalidValue
    sourceBytes = json.dumps(values).encode("utf-8")
    configPath.write_bytes(sourceBytes)

    result = loadSettings(configPath)
    defaultValue = getattr(DEFAULT_SETTINGS, fieldName)
    assert result == replace(CUSTOM_SETTINGS, **{fieldName: defaultValue})
    assert type(getattr(result, fieldName)) is type(defaultValue)
    _assertSettingsWarning(caplog, str(configPath), fieldName)
    assert configPath.read_bytes() == sourceBytes


@pytest.mark.parametrize(
    ("path", "expected"),
    (
        ("C:/Program Files/Team/../Editor.EXE", r"c:\program files\editor.exe"),
        (r"D:\한글\Tools\.\Player.exe", r"d:\한글\tools\player.exe"),
        ("//OFFICE/Media/Tools/Player.ExE", r"\\office\media\tools\player.exe"),
    ),
)
def test_normalize_executable_path(path: str, expected: str) -> None:
    """드라이브와 UNC 실행 파일 경로를 같은 형식으로 맞춘다."""
    assert normalizeExecutablePath(path) == expected
    assert normalizeExecutablePath(expected) == expected


@pytest.mark.parametrize(
    "path",
    (
        "",
        "editor.exe",
        "C:editor.exe",
        r"\Tools\editor.exe",
        "/usr/bin/editor.exe",
        "C:/editor.dll",
        "C:/editor.exe/",
        "C:/Tools /editor.exe",
        "C:/Tools/editor.exe:stream.exe",
        "C:/Tools/*.exe",
        "C:/Tools/editor\x00.exe",
        r"\\server\editor.exe",
        r"\\.\C:\Tools\editor.exe",
        '"C:/Tools/editor.exe"',
    ),
)
def test_rejects_invalid_executable_path(path: str) -> None:
    """상대 경로, 장치 경로, 실행 파일 이외의 값은 식별자로 쓰지 않는다."""
    with pytest.raises(ValueError, match=r"\.exe"):
        normalizeExecutablePath(path)


def test_app_display_action_matches_full_path_and_uses_default() -> None:
    """경로를 확인할 수 없거나 규칙에 없으면 미등록 앱 동작을 적용한다."""
    settings = replace(
        CUSTOM_SETTINGS,
        app_display_rules=((r"C:\Tools\Editor.EXE", "show"), (r"C:\Other\editor.exe", "hide")),
    )
    assert appDisplayAction(settings, "c:/tools/./editor.exe") == "show"
    assert appDisplayAction(settings, r"C:\OTHER\EDITOR.EXE") == "hide"
    assert appDisplayAction(settings, r"D:\Tools\Editor.EXE") == "hide"
    assert appDisplayAction(settings, "editor.exe") == "hide"
    assert appDisplayAction(settings, None) == "hide"
    assert appDisplayAction(DEFAULT_SETTINGS, None) == "show"


def test_load_keeps_valid_app_rules_and_skips_bad_or_duplicate_rules(
    configPath: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """잘못된 규칙 하나 때문에 정상 규칙이나 이전 설정값을 버리지 않는다."""
    rules = [
        ["C:/Tools/Editor.EXE", "show"],
        [r"c:\tools\other\..\editor.exe", "hide"],
        [r"c:\tools\missing-action.exe"],
        [r"c:\tools\bad-action.exe", "invalid"],
        ["relative.exe", "hide"],
        None,
        [r"D:\Tools\Player.EXE", "hide"],
    ]
    source = json.dumps(CUSTOM_CONFIG | {"app_display_rules": rules})
    configPath.write_text(source, encoding="utf-8")

    assert loadSettings(configPath) == CUSTOM_SETTINGS
    _assertSettingsWarning(caplog, str(configPath), "app_display_rules", "2번째", "같은 실행 파일")
    _assertSettingsWarning(caplog, str(configPath), "app_display_rules", "6번째")
    assert configPath.read_text(encoding="utf-8") == source


@pytest.mark.parametrize("intervalMinutes", (15, 30, 60))
def test_validate_accepts_supported_intervals(intervalMinutes: int) -> None:
    """허용되는 세 표시 간격으로 만든 설정을 검사할 수 있다."""
    settings = replace(CUSTOM_SETTINGS, display_interval_minutes=intervalMinutes)
    assert validateSettings(settings) is None


def test_validate_rejects_non_settings_object() -> None:
    """일반 딕셔너리를 설정 객체로 전달하면 자료형 오류를 발생시킨다."""
    with pytest.raises(TypeError, match="AppSettings"):
        validateSettings({})


@pytest.mark.parametrize(("fieldName", "invalidValue"), INVALID_FIELD_VALUES)
def test_validate_reports_invalid_field(fieldName: str, invalidValue: object) -> None:
    """유효하지 않은 값에는 해당 필드명이 포함된 오류를 발생시킨다."""
    settings = replace(CUSTOM_SETTINGS, **{fieldName: invalidValue})
    with pytest.raises(ValueError, match=fieldName):
        validateSettings(settings)


@pytest.mark.parametrize(
    "rules",
    (
        [(r"c:\tools\editor.exe", "hide")],
        ([r"c:\tools\editor.exe", "hide"],),
        ((r"c:\tools\editor.exe",),),
        ((42, "hide"),),
        (("editor.exe", "hide"),),
        ((r"c:\tools\editor.exe", True),),
        ((r"c:\tools\editor.exe", "SHOW"),),
    ),
)
def test_validate_rejects_invalid_app_rules(rules: object) -> None:
    """설정 객체에 잘못된 경로나 동작, 바꿀 수 있는 규칙을 받지 않는다."""
    settings = replace(CUSTOM_SETTINGS, app_display_rules=rules)
    with pytest.raises(ValueError, match="app_display_rules"):
        validateSettings(settings)


def test_save_rejects_duplicate_normalized_app_paths(configPath: Path) -> None:
    """같은 실행 파일과 충돌하는 규칙을 저장하지 않고 원본을 유지한다."""
    configPath.write_bytes(ORIGINAL_CONFIG)
    settings = replace(
        CUSTOM_SETTINGS,
        app_display_rules=(("C:/Tools/Editor.EXE", "show"), (r"c:\tools\.\editor.exe", "hide")),
    )

    with pytest.raises(ValueError, match="app_display_rules"):
        saveSettings(settings, configPath)
    assert configPath.read_bytes() == ORIGINAL_CONFIG
    assert list(configPath.parent.iterdir()) == [configPath]


def test_save_keeps_rule_edits_and_default_action_after_reload(configPath: Path) -> None:
    """규칙의 추가·변경·삭제와 미등록 앱 설정을 다시 열어도 유지한다."""
    newRules = (("C:/Tools/Editor.EXE", "show"), (r"D:\Tools\Player.EXE", "hide"))
    saveSettings(replace(CUSTOM_SETTINGS, app_display_rules=newRules), configPath)
    loaded = loadSettings(configPath)
    assert loaded == CUSTOM_SETTINGS

    editor, _player = loaded.app_display_rules
    edited = replace(loaded, unlisted_app_action="show", app_display_rules=((editor[0], "hide"),))
    saveSettings(edited, configPath)
    assert loadSettings(configPath) == edited


def test_save_creates_directory_and_round_trips(configPath: Path) -> None:
    """새 디렉터리에 올바른 자료형과 UTF-8 들여쓰기로 저장하고 다시 읽는다."""
    nestedPath = configPath.parent / "nested" / "data" / configPath.name
    saveSettings(CUSTOM_SETTINGS, nestedPath)

    savedText = nestedPath.read_bytes().decode("utf-8")
    values = json.loads(savedText)
    assert values == CUSTOM_CONFIG
    for key, expectedValue in CUSTOM_CONFIG.items():
        assert type(values[key]) is type(expectedValue)
        assert f'\n    "{key}": ' in savedText
    assert "한글" in savedText
    assert loadSettings(nestedPath) == CUSTOM_SETTINGS
    assert list(nestedPath.parent.iterdir()) == [nestedPath]


def test_save_replaces_existing_config(configPath: Path) -> None:
    """기존 설정 파일을 새 설정으로 교체하고 임시 파일을 남기지 않는다."""
    configPath.write_bytes(ORIGINAL_CONFIG)
    saveSettings(CUSTOM_SETTINGS, configPath)

    assert configPath.read_bytes() != ORIGINAL_CONFIG
    assert loadSettings(configPath) == CUSTOM_SETTINGS
    assert list(configPath.parent.iterdir()) == [configPath]


@pytest.mark.parametrize("original", (None, ORIGINAL_CONFIG), ids=("missing", "existing"))
def test_save_invalid_settings_leaves_file_untouched(
    configPath: Path, original: bytes | None
) -> None:
    """검사에서 실패하면 새 파일을 만들지 않고 기존 파일은 보존한다."""
    if original is not None:
        configPath.write_bytes(original)

    with pytest.raises(ValueError, match="display_interval_minutes"):
        saveSettings(replace(CUSTOM_SETTINGS, display_interval_minutes=45), configPath)

    actual = configPath.read_bytes() if configPath.exists() else None
    assert actual == original
    assert list(configPath.parent.iterdir()) == ([] if original is None else [configPath])


def test_save_write_failure_preserves_config_and_cleans_temp(
    configPath: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """임시 파일에 일부만 쓰고 실패해도 기존 파일을 보존하고 임시 파일을 지운다."""
    configPath.write_bytes(ORIGINAL_CONFIG)

    def failDump(_values: object, output: TextIO, **_options: object) -> Never:
        """일부 JSON을 쓴 직후 쓰기 실패를 재현한다."""
        output.write('{"display_enabled":')
        raise OSError("설정 쓰기 실패")

    with monkeypatch.context() as scopedPatch:
        scopedPatch.setattr(settings_store.json, "dump", failDump)
        with pytest.raises(OSError, match="설정 쓰기 실패"):
            saveSettings(CUSTOM_SETTINGS, configPath)

    assert configPath.read_bytes() == ORIGINAL_CONFIG
    assert list(configPath.parent.iterdir()) == [configPath]


def test_save_fsync_failure_preserves_config_and_cleans_temp(
    configPath: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """동기화 실패 시 원본을 보존하고 임시 파일을 정리하며 원래 예외를 전달한다."""
    configPath.write_bytes(ORIGINAL_CONFIG)
    syncError = OSError("설정 파일 동기화 실패")

    def failSync(_fileDescriptor: int) -> Never:
        """임시 파일 동기화에 지정한 오류를 주입한다."""
        raise syncError

    with monkeypatch.context() as scopedPatch:
        scopedPatch.setattr(settings_store.os, "fsync", failSync)
        with pytest.raises(OSError) as raised:
            saveSettings(CUSTOM_SETTINGS, configPath)

    assert raised.value is syncError
    assert configPath.read_bytes() == ORIGINAL_CONFIG
    assert list(configPath.parent.iterdir()) == [configPath]


def test_save_replace_failure_preserves_config_and_cleans_temp(
    configPath: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """교체에 실패하면 기존 파일을 보존하고 이미 쓴 임시 파일을 지운다."""
    configPath.write_bytes(ORIGINAL_CONFIG)

    def failReplace(tempPath: Path, targetPath: Path) -> Never:
        """같은 디렉터리의 임시 JSON을 확인한 뒤 교체 실패를 재현한다."""
        assert targetPath == configPath
        assert tempPath != configPath and tempPath.parent == configPath.parent
        assert json.loads(tempPath.read_text(encoding="utf-8")) == CUSTOM_CONFIG
        raise PermissionError("설정 교체 실패")

    with monkeypatch.context() as scopedPatch:
        scopedPatch.setattr(Path, "replace", failReplace)
        with pytest.raises(PermissionError, match="설정 교체 실패"):
            saveSettings(CUSTOM_SETTINGS, configPath)

    assert configPath.read_bytes() == ORIGINAL_CONFIG
    assert list(configPath.parent.iterdir()) == [configPath]
