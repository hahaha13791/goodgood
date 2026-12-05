"""style.json 읽기(config.readStyle): 없거나 깨지거나 틀린 값은 기본값으로 채운다."""

import json
import logging
from pathlib import Path

import pytest

from image_pipeline import config
from image_pipeline.config import DEFAULT_STYLE, MAX_STYLE_PX, STYLE_PATH, readStyle
from shared.schemas import CATEGORIES


def writeStyle(tmp_path, content) -> Path:
    """content를 JSON으로 적은 style.json 경로."""
    stylePath = tmp_path / "style.json"
    stylePath.write_text(json.dumps(content, ensure_ascii=False), encoding="utf-8")
    return stylePath


def test_repo_style_file_is_used_as_written(caplog):
    with caplog.at_level(logging.WARNING):
        style = readStyle(STYLE_PATH)

    assert style == json.loads(STYLE_PATH.read_text(encoding="utf-8"))
    assert set(style["category_colors"]) == set(CATEGORIES)
    assert not caplog.records  # 기본값으로 바꾼 값이 하나도 없음


def test_default_style_matches_repo_file():
    # 색을 확정하며 style.json만 고치면, 나중에 오타 난 값이 옛 기본값으로 돌아가 새 색과 겹칠 수 있다
    assert json.loads(STYLE_PATH.read_text(encoding="utf-8")) == DEFAULT_STYLE


def test_file_with_bom_is_read(tmp_path, caplog):
    stylePath = tmp_path / "style.json"
    stylePath.write_text(json.dumps({**DEFAULT_STYLE, "line_width_px": 3}), encoding="utf-8-sig")

    with caplog.at_level(logging.WARNING):
        style = readStyle(stylePath)

    assert style["line_width_px"] == 3
    assert not caplog.records


@pytest.mark.parametrize(
    "brokenFile", ["missing", "broken-json", "not-object", "not-utf8", "folder"]
)
def test_unreadable_file_uses_default_style(tmp_path, caplog, brokenFile):
    stylePath = tmp_path / "style.json"
    if brokenFile == "broken-json":
        stylePath.write_text("{ 깨진", encoding="utf-8")
    elif brokenFile == "not-object":
        stylePath.write_text('["#ffffff"]', encoding="utf-8")
    elif brokenFile == "not-utf8":
        stylePath.write_bytes(b"\xff\xfe{")
    elif brokenFile == "folder":
        stylePath.mkdir()

    with caplog.at_level(logging.WARNING):
        style = readStyle(stylePath)

    assert style == DEFAULT_STYLE
    assert caplog.records


def test_only_wrong_values_fall_back(tmp_path, caplog):
    stylePath = writeStyle(
        tmp_path,
        {
            "line_width_px": 3,
            "border_width_px": "굵게",
            "padding_px": True,  # True도 int라서 걸러야 함
            "border_color": "#FFF",  # 세 자리 색은 받지 않음
            "silhouette_color": "#123456",
            "category_colors": {"life": "#FF0000", "tech": "파랑", "food": "#00ff00"},
        },
    )

    with caplog.at_level(logging.WARNING):
        style = readStyle(stylePath)

    assert style["line_width_px"] == 3
    assert style["border_width_px"] == DEFAULT_STYLE["border_width_px"]
    assert style["padding_px"] == DEFAULT_STYLE["padding_px"]
    assert style["border_color"] == DEFAULT_STYLE["border_color"]
    assert style["silhouette_color"] == "#123456"
    assert style["category_colors"]["life"] == "#FF0000"
    assert style["category_colors"]["tech"] == DEFAULT_STYLE["category_colors"]["tech"]
    # 적지 않은 카테고리는 기본값, 모르는 카테고리는 버림
    assert style["category_colors"]["etc"] == DEFAULT_STYLE["category_colors"]["etc"]
    assert set(style["category_colors"]) == set(CATEGORIES)
    # 기본값으로 바꾼 값만 경고 로그에 남김
    warnings = " ".join(record.getMessage() for record in caplog.records)
    for name in ("border_width_px", "padding_px", "border_color", "category_colors.tech"):
        assert name in warnings
    for name in ("line_width_px", "silhouette_color", "category_colors.life"):
        assert name not in warnings
    # 읽은 값을 기본값에 덮어쓰지 않음
    assert DEFAULT_STYLE["category_colors"]["life"] != "#FF0000"


@pytest.mark.parametrize(
    ("widthPx", "isUsed"), [(0, True), (MAX_STYLE_PX, True), (-1, False), (MAX_STYLE_PX + 1, False)]
)
def test_px_value_range(tmp_path, widthPx, isUsed):
    style = readStyle(writeStyle(tmp_path, {"border_width_px": widthPx}))

    expected = widthPx if isUsed else DEFAULT_STYLE["border_width_px"]
    assert style["border_width_px"] == expected


def test_category_colors_not_object_uses_default_colors(tmp_path):
    style = readStyle(writeStyle(tmp_path, {"category_colors": ["#ff0000"]}))

    assert style["category_colors"] == DEFAULT_STYLE["category_colors"]


@pytest.fixture
def freshLoadStyle():
    """loadStyle이 다시 파일을 읽게 한다. 끝나면 다른 테스트를 위해 한 번 더 비운다."""
    config.loadStyle.cache_clear()
    yield config.loadStyle
    config.loadStyle.cache_clear()


def test_load_style_uses_defaults_when_file_is_broken(tmp_path, monkeypatch, freshLoadStyle):
    stylePath = tmp_path / "style.json"
    stylePath.write_text("{ 깨진", encoding="utf-8")
    monkeypatch.setattr(config, "STYLE_PATH", stylePath)

    assert freshLoadStyle() == DEFAULT_STYLE
