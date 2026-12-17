"""오류·엣지케이스 목업(shared/mock/edge/)과 목업 서버 오류 시나리오를 확인한다.

pytest tests/shared
"""

import hashlib
import io
import json

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pydantic import ValidationError

from shared.mock import MOCK_DIR
from shared.mock.mock_server import BAD_HEALTH, BAD_NEXT, FRAME_FAULTS, NEXT_FAULTS, app
from shared.schemas import (
    FRAME_COUNT,
    FRAME_SIZE_PX,
    EventIn,
    FrameMeta,
    Health,
    NextItem,
    PipelineInput,
)

EDGE_DIR = MOCK_DIR / "edge"
MODELS = {m.__name__: m for m in (PipelineInput, FrameMeta, NextItem, EventIn, Health)}


def loadEdge(name: str):
    return json.loads((EDGE_DIR / name).read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as testClient:
        yield testClient


# ---------- 데이터 분류: 공식 스키마와 맞는지 ----------


@pytest.mark.parametrize("case", loadEdge("invalid_cases.json"), ids=lambda c: c["case"])
def test_invalid_cases_rejected(case):
    with pytest.raises(ValidationError):
        MODELS[case["model"]].model_validate(case["payload"])


@pytest.mark.parametrize("case", loadEdge("schema_gap_cases.json"), ids=lambda c: c["case"])
def test_schema_gap_cases_pass_schema(case):
    # 공식 스키마는 아직 통과시킨다. 받는 쪽이 직접 막아야 하는 값.
    # 팀이 스키마를 보강하면 이 테스트가 실패한다 → 해당 항목을 invalid_cases.json으로 옮긴다.
    MODELS[case["model"]].model_validate(case["payload"])


@pytest.mark.parametrize("case", loadEdge("valid_edge_cases.json"), ids=lambda c: c["case"])
def test_valid_edge_cases_pass(case):
    MODELS[case["model"]].model_validate(case["payload"])


def test_case_names_unique():
    names = [
        row["case"]
        for name in (
            "invalid_cases.json",
            "schema_gap_cases.json",
            "valid_edge_cases.json",
            "integration_cases.json",
        )
        for row in loadEdge(name)
    ]
    assert len(names) == len(set(names))


def test_frame_dir_is_normalized():
    row = next(
        r for r in loadEdge("valid_edge_cases.json") if r["case"] == "frame_dir_windows_slash"
    )
    meta = FrameMeta.model_validate(row["payload"])
    assert "\\" not in meta.frame_dir and not meta.frame_dir.endswith("/")


def test_pipeline_minimal_defaults():
    row = next(r for r in loadEdge("valid_edge_cases.json") if r["case"] == "pipeline_minimal")
    item = PipelineInput.model_validate(row["payload"])
    assert (item.object_en, item.object_type, item.object_candidates, item.image_url) == (
        "",
        "thing",
        [],
        None,
    )


def test_integration_cases_are_each_valid_but_broken_together():
    cases = {c["case"]: c for c in loadEdge("integration_cases.json")}
    for name, key in (("category_changed_by_c", "category"), ("id_changed_by_c", "id")):
        sent = PipelineInput.model_validate(cases[name]["pipeline_input"])
        got = FrameMeta.model_validate(cases[name]["frame_meta"])
        assert getattr(sent, key) != getattr(got, key)
    case = cases["frames_url_guessed_from_id"]
    meta = FrameMeta.model_validate(case["frame_meta"])
    item = NextItem.model_validate(case["next_item"])
    assert item.frames_url != meta.framesUrl()
    case = cases["next_object_differs"]
    assert (
        case["pipeline_input"]["object_en"] != NextItem.model_validate(case["next_item"]).object_en
    )
    case = cases["regenerated_overwrites"]
    assert case["old_frame_meta"]["frame_dir"] == case["new_frame_meta"]["frame_dir"]
    case = cases["frames_missing_one"]
    assert len(case["files"]) == FRAME_COUNT - 1


def test_id_not_url_hash_case():
    row = next(r for r in loadEdge("schema_gap_cases.json") if r["case"] == "id_not_url_hash")
    payload = row["payload"]
    assert payload["id"] != hashlib.sha1(payload["url"].encode()).hexdigest()[:16]


# ---------- 기존 목업 동작은 그대로 ----------


def test_normal_next_and_empty(client):
    items = json.loads((MOCK_DIR / "next_items.json").read_text(encoding="utf-8"))
    assert client.get("/next").json()["id"] in {row["id"] for row in items}
    assert client.get("/next?empty=1").status_code == 204
    assert set(client.get("/feed").json()) == {"items"}
    Health.model_validate(client.get("/health").json())


# ---------- 서버 오류 시나리오 ----------


def test_next_faults(client):
    assert client.get("/next?case=empty").status_code == 204
    assert client.get("/next?case=server_error").status_code == 503
    assert client.get("/health?case=server_error").status_code == 503
    assert client.get("/next?case=not_found").status_code == 404
    with pytest.raises(ValueError):
        client.get("/next?case=bad_json").json()
    assert client.get("/next?case=html_body").headers["content-type"].startswith("text/html")
    assert client.get("/next?case=empty_body_200").content == b""
    assert isinstance(client.get("/next?case=json_list").json(), list)
    assert client.get("/next?case=json_null").json() is None
    assert set(NEXT_FAULTS) >= {"slow"}  # slow는 15초라 여기서 부르지 않음


@pytest.mark.parametrize("name", BAD_NEXT)
def test_bad_next_payloads_served(client, name):
    response = client.get("/next", params={"case": name})
    assert response.status_code == 200
    assert response.json() == next(
        row["payload"]
        for row in loadEdge("invalid_cases.json") + loadEdge("schema_gap_cases.json")
        if row["case"] == name
    )


@pytest.mark.parametrize("name", BAD_HEALTH)
def test_bad_health_payloads_served(client, name):
    assert client.get("/health", params={"case": name}).status_code == 200


def test_health_faults(client):
    assert client.get("/health?case=health_degraded").json()["ok"] is False
    assert client.get("/health?case=health_uncollected").json()["last_collected_at"] is None
    stopped = client.get("/health?case=health_scheduler_stopped").json()
    assert stopped["ok"] is True and stopped["scheduler_running"] is False
    assert client.get("/health").json()["scheduler_running"] is True


@pytest.mark.parametrize("mode", sorted(FRAME_FAULTS))
def test_frame_faults(client, mode):
    framesUrl = client.get("/next", params={"case": mode}).json()["frames_url"]
    for i in range(FRAME_COUNT):
        response = client.get(f"{framesUrl}frame_{i:02d}.png")
        broken = mode == "all_frames_missing" or i == 3
        if not broken:
            assert response.status_code == 200
            with Image.open(io.BytesIO(response.content)) as image:
                assert image.size == (FRAME_SIZE_PX, FRAME_SIZE_PX) and image.mode == "RGBA"
            continue
        if mode in ("missing_frame", "all_frames_missing"):
            assert response.status_code == 404
        elif mode in ("corrupt_frame", "empty_frame"):
            with pytest.raises(OSError):
                Image.open(io.BytesIO(response.content))
        else:
            with Image.open(io.BytesIO(response.content)) as image:
                if mode == "wrong_size_frame":
                    assert image.size != (FRAME_SIZE_PX, FRAME_SIZE_PX)
                else:
                    assert image.mode == "RGB"


def test_frame_path_traversal_blocked(client):
    assert client.get("/frames/../schemas/article.py").status_code == 404
    assert client.get("/frames/%2e%2e/next_items.json").status_code == 404


def test_events(client):
    assert (
        client.post("/events", json={"id": "06a87cd6e52b2d42", "event": "shown"}).status_code == 204
    )
    assert (
        client.post("/events", json={"id": "ffffffffffffffff", "event": "opened"}).status_code
        == 204
    )
    for row in (r for r in loadEdge("invalid_cases.json") if r["model"] == "EventIn"):
        assert client.post("/events", json=row["payload"]).status_code == 422
    assert client.post("/events", content=b"{broken").status_code == 422
    assert (
        client.post(
            "/events?case=events_error", json={"id": "06a87cd6e52b2d42", "event": "shown"}
        ).status_code
        == 500
    )


def test_scenarios_listed(client):
    body = client.get("/scenarios").json()
    assert set(body) == {"next", "frames", "health", "events"}
    assert set(body["frames"]) == set(FRAME_FAULTS)
