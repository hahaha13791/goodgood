"""목업 데이터가 공통 스키마(shared/schemas) 형식에 맞는지 확인한다.

스키마나 목업을 고친 사람은 커밋 전에 꼭 돌려 본다:  pytest tests/shared
"""

import json

import pytest
from pydantic import ValidationError

from shared.config import ROOT
from shared.mock import MOCK_DIR
from shared.schemas import FRAME_SIZE_PX, EventIn, FrameMeta, Health, NextItem, PipelineInput


def loadJson(name: str):
    return json.loads((MOCK_DIR / name).read_text(encoding="utf-8"))


def test_pipeline_inputs_match_schema():
    items = [PipelineInput.model_validate(row) for row in loadJson("pipeline_inputs.json")]
    assert items
    assert len({item.id for item in items}) == len(items)  # id 중복 없음


def test_local_photo_paths_exist():
    for row in loadJson("pipeline_inputs.json"):
        imageUrl = row["image_url"]
        if imageUrl and not imageUrl.startswith("http"):
            assert (ROOT / imageUrl).is_file(), imageUrl


def test_object_candidates_not_duplicate():
    for item in map(PipelineInput.model_validate, loadJson("pipeline_inputs.json")):
        assert item.object_en not in item.object_candidates  # 첫 후보와 겹치지 않게


def test_object_name_two_words_max():
    ok = {"id": "06a87cd6e52b2d42", "category": "life", "object_en": "soccer ball"}
    PipelineInput.model_validate(ok)
    for bad in ["red soccer ball", "Snowman", "눈사람"]:
        with pytest.raises(ValidationError):
            PipelineInput.model_validate({**ok, "object_en": bad})


def test_object_candidates_duplicate_rejected():
    base = {"id": "06a87cd6e52b2d42", "category": "life", "object_en": "snowman"}
    for candidates in [["snowman"], ["snow", "snow"]]:
        with pytest.raises(ValidationError):
            PipelineInput.model_validate({**base, "object_candidates": candidates})


def test_frame_folders_complete():
    frameDirs = [path for path in (MOCK_DIR / "frames").iterdir() if path.is_dir()]
    assert frameDirs
    for frameDir in frameDirs:
        meta = FrameMeta.model_validate_json((frameDir / "meta.json").read_text(encoding="utf-8"))
        assert meta.id == frameDir.name
        for fileName in meta.frameNames():
            assert (frameDir / fileName).is_file(), f"{frameDir.name}/{fileName}"


def test_frame_dir_and_url():
    meta = FrameMeta(id="06a87cd6e52b2d42", category="life", frame_dir="generated/frames/lib/snow")
    assert meta.framesUrl() == "/frames/lib/snow/"  # 재사용: 다른 폴더를 가리킬 수 있음
    for bad in ["other/frames/x", "generated/frames/../secret"]:
        with pytest.raises(ValidationError):
            FrameMeta(id="06a87cd6e52b2d42", category="life", frame_dir=bad)


def test_next_items_use_frame_dir_url():
    for row in loadJson("next_items.json"):
        item = NextItem.model_validate(row)
        meta = FrameMeta.model_validate_json(
            (MOCK_DIR / "frames" / item.id / "meta.json").read_text(encoding="utf-8")
        )
        assert item.frames_url == meta.framesUrl()
        assert item.category == meta.category


def test_frames_are_256_rgba():
    from PIL import Image

    for metaPath in (MOCK_DIR / "frames").glob("*/meta.json"):
        meta = FrameMeta.model_validate_json(metaPath.read_text(encoding="utf-8"))
        for fileName in meta.frameNames():
            with Image.open(metaPath.parent / fileName) as image:
                assert image.size == (FRAME_SIZE_PX, FRAME_SIZE_PX), fileName
                assert image.mode == "RGBA", fileName  # 투명 배경


def test_next_items_point_to_frames():
    for row in loadJson("next_items.json"):
        item = NextItem.model_validate(row)
        assert (MOCK_DIR / "frames" / item.id / "meta.json").is_file()


def test_events_and_health_examples():
    events = [EventIn.model_validate(row) for row in loadJson("events.json")]
    assert {event.event for event in events} == {"shown", "opened"}
    assert Health.model_validate(loadJson("health.json")).scheduler_running is True


def test_health_without_scheduler_field_still_valid():
    # 칸을 더하기 전 응답도 통과하고, 모르면 멈춘 것으로 본다.
    assert Health.model_validate({"ok": True}).scheduler_running is False
