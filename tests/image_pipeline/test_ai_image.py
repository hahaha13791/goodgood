"""사진을 못 쓸 때 Claude가 그린 그림(ai_image.py): 요청 모양, 실패 이유, 다시 쓰기, 프레임까지 잇기.

진짜 API는 부르지 않는다. 내 컴퓨터(127.0.0.1)에 띄운 가짜 서버가 Claude처럼 답한다.
"""

import builtins
import json
import logging
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np
import pytest
from PIL import Image

from image_pipeline import generate, generator
from image_pipeline.config import loadPipelineConfig
from image_pipeline.context import StageError
from image_pipeline.processors import ai_image
from shared.mock import MOCK_DIR
from shared.schemas import FRAME_COUNT, PipelineInput

TEST_KEY = "sk-ant-test-0123456789"
TIMEOUT_SEC = 10
# 몸통(짙은 네모)과 창문(밝은 네모), 몸통에서 떨어진 머리(네모). 512칸 그림판 기준
SHAPES = [
    {"d": "M100 200 H400 V460 H100 Z", "fill": "#223344"},
    {"d": "M160 260 H340 V400 H160 Z", "fill": "#eeeeee"},
    {"d": "M200 60 H300 V160 H200 Z", "fill": "#884422"},
]


class FakeClaude:
    """가짜 서버가 할 답과 받은 요청."""

    def __init__(self):
        self.requests: list[dict] = []
        self.status: int | None = 200
        self.delaySec = 0.0
        self.stopReason = "end_turn"
        self.text = json.dumps({"shapes": SHAPES})
        self.firstTexts: list[str] = []  # text보다 먼저 하나씩 보낼 답

    def answer(self) -> dict:
        if self.status != 200:
            # 진짜 API처럼 오류 설명에 민감한 글자가 섞여 와도 로그에 남기지 않는지 본다
            message = f"problem with {TEST_KEY}"
            return {"type": "error", "error": {"type": "authentication_error", "message": message}}
        text = self.firstTexts.pop(0) if self.firstTexts else self.text
        return {
            "id": "msg_test",
            "type": "message",
            "role": "assistant",
            "model": "test",
            "content": [
                {"type": "thinking", "thinking": "", "signature": "test"},
                {"type": "text", "text": text},
            ],
            "stop_reason": self.stopReason,
            "stop_sequence": None,
            "usage": {"input_tokens": 1, "output_tokens": 1},
        }


@pytest.fixture
def fakeClaude(monkeypatch):
    """Claude 대신 답하는 127.0.0.1 서버. 키도 가짜로 넣는다."""
    import anthropic  # noqa: F401  처음 불러오는 몇 초가 시간을 재는 테스트에 섞이지 않게 미리 부른다

    fake = FakeClaude()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            fake.requests.append(json.loads(body))
            time.sleep(fake.delaySec)
            if fake.status is None:
                return  # 답하지 않고 연결을 끊는다
            answer = json.dumps(fake.answer()).encode()
            try:
                self.send_response(fake.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(answer)))
                self.end_headers()
                self.wfile.write(answer)
            except OSError:
                pass  # 받는 쪽이 먼저 끊음

        def log_message(self, format, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("ANTHROPIC_BASE_URL", f"http://127.0.0.1:{server.server_address[1]}")
    monkeypatch.setenv(ai_image.KEY_NAME, TEST_KEY)
    yield fake
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)


def loadInput(articleId: str) -> PipelineInput:
    rows = json.loads((MOCK_DIR / "pipeline_inputs.json").read_text(encoding="utf-8"))
    return next(PipelineInput.model_validate(row) for row in rows if row["id"] == articleId)


def runGenerate(pipelineInput: PipelineInput, tmp_path) -> tuple[dict, list[Image.Image]]:
    """generate()를 돌려 (내부 기록, 프레임 6장)."""
    meta = generate(pipelineInput, framesDir=tmp_path / "frames", debugDir=tmp_path / "debug")
    folderName = meta.frame_dir.removeprefix("generated/frames/")
    record = json.loads((tmp_path / "debug" / folderName / "result.json").read_text("utf-8"))
    frames = []
    for fileName in meta.frameNames():
        with Image.open(tmp_path / "frames" / folderName / fileName) as frame:
            frames.append(frame.copy())
    return record, frames


# ── 그림 받기 ──


def test_request_asks_for_the_object(fakeClaude):
    ai_image.drawObject("soccer ball", TIMEOUT_SEC)

    config = loadPipelineConfig()
    (request,) = fakeClaude.requests
    assert request["model"] == config["ai_model"]
    assert request["output_config"]["effort"] == config["ai_effort"]
    assert request["output_config"]["format"]["type"] == "json_schema"
    assert "soccer ball" in request["messages"][0]["content"]
    assert "fallbacks" not in request  # pipeline.json에 적은 모델만 부른다


def test_drawing_has_shapes_on_transparent_background(fakeClaude):
    drawing = ai_image.drawObject("robot", TIMEOUT_SEC)

    assert drawing.size == (ai_image.DRAWING_PX, ai_image.DRAWING_PX)
    scale = ai_image.DRAWING_PX // ai_image.CANVAS_UNITS
    assert drawing.getpixel((10, 10))[3] == 0
    assert drawing.getpixel((120 * scale, 220 * scale)) == (0x22, 0x33, 0x44, 255)
    assert drawing.getpixel((250 * scale, 330 * scale)) == (0xEE, 0xEE, 0xEE, 255)  # 앞 도형이 위에


def test_no_key_does_not_call(fakeClaude, monkeypatch):
    for key in (None, "", "  "):
        if key is None:
            monkeypatch.delenv(ai_image.KEY_NAME)
        else:
            monkeypatch.setenv(ai_image.KEY_NAME, key)
        with pytest.raises(StageError) as errorInfo:
            ai_image.drawObject("robot", TIMEOUT_SEC)
        assert errorInfo.value.reason == "no_image"
    assert fakeClaude.requests == []


@pytest.mark.parametrize("stopReason", ["refusal", "max_tokens"])
def test_unfinished_drawing_is_no_image(fakeClaude, stopReason):
    fakeClaude.stopReason = stopReason

    with pytest.raises(StageError) as errorInfo:
        ai_image.drawObject("virus", TIMEOUT_SEC)

    assert errorInfo.value.reason == "no_image"
    assert len(fakeClaude.requests) == 1  # 거절이나 잘림은 다시 불러도 같아서 한 번만 부른다


@pytest.mark.parametrize(
    "text",
    [
        "",
        "not json",
        '{"shapes": []}',
        '{"shapes": [{"d": "M0 0 H9", "fill": "red"}]}',
        '{"shapes": [{"d": "", "fill": "#112233"}]}',
        # 글자 태그가 그려지면 Qt가 프로세스째 죽는다(render.renderSvg의 주의)
        json.dumps({"shapes": [{"d": 'M0 0"/><text>hi</text><path d="M0 0', "fill": "#112233"}]}),
        json.dumps({"shapes": [{"d": "M0 0 H9", "fill": '#112233"/><text>hi</text>'}]}),
    ],
)
def test_wrong_drawing_is_bad_image(fakeClaude, text):
    fakeClaude.text = text

    with pytest.raises(StageError) as errorInfo:
        ai_image.drawObject("robot", TIMEOUT_SEC)

    assert errorInfo.value.reason == "bad_image"


def test_wrong_drawing_says_where(fakeClaude):
    fakeClaude.text = json.dumps({"shapes": [*SHAPES, {"d": "M0 0 H9", "fill": "red"}]})

    with pytest.raises(StageError, match=r"shapes\.3\.fill = 'red'"):
        ai_image.drawObject("robot", TIMEOUT_SEC)


def test_total_time_is_limited(fakeClaude):
    fakeClaude.delaySec = 3
    startTime = time.monotonic()

    with pytest.raises(StageError) as errorInfo:
        ai_image.drawObject("robot", 0.5)

    assert errorInfo.value.reason == "timeout"
    assert time.monotonic() - startTime < 2


def test_retries_stay_inside_total_time(fakeClaude):
    fakeClaude.status = 529  # 서버가 바쁨: SDK가 스스로 다시 부른다
    fakeClaude.delaySec = 0.3
    startTime = time.monotonic()

    with pytest.raises(StageError) as errorInfo:
        ai_image.drawObject("robot", 0.6)

    assert errorInfo.value.reason == "timeout"
    assert time.monotonic() - startTime < 2


def test_loading_library_counts_toward_total_time(fakeClaude, monkeypatch):
    """anthropic을 처음 불러오는 데 몇 초 걸리면 그만큼 덜 기다린다."""
    realImport = builtins.__import__

    def slowImport(name, *args, **kwargs):
        if name == "anthropic":
            time.sleep(0.5)
        return realImport(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", slowImport)

    with pytest.raises(StageError) as errorInfo:
        ai_image.drawObject("robot", 0.4)

    assert errorInfo.value.reason == "timeout"
    assert fakeClaude.requests == []


def test_missing_library_is_warned(fakeClaude, monkeypatch, caplog):
    monkeypatch.setitem(sys.modules, "anthropic", None)  # 설치하지 않은 PC처럼 import가 실패한다

    with pytest.raises(StageError) as errorInfo:
        ai_image.drawObject("robot", TIMEOUT_SEC)

    assert errorInfo.value.reason == "internal"
    assert "pip install -r requirements.txt" in caplog.text


def test_wrong_key_is_warned_without_showing_key(fakeClaude, caplog):
    fakeClaude.status = 401

    with caplog.at_level(logging.DEBUG), pytest.raises(StageError) as errorInfo:
        ai_image.drawObject("robot", TIMEOUT_SEC)

    assert errorInfo.value.reason == "no_image"
    warnings = [row.getMessage() for row in caplog.records if row.levelno == logging.WARNING]
    assert any("401 authentication_error" in message for message in warnings)
    assert TEST_KEY not in caplog.text + str(errorInfo.value)


@pytest.mark.parametrize("badKey", [f"{TEST_KEY}\nX-Other: 1", f"{TEST_KEY}가"])
def test_broken_key_does_not_call_or_show_key(fakeClaude, monkeypatch, caplog, badKey):
    monkeypatch.setenv(ai_image.KEY_NAME, badKey)

    with caplog.at_level(logging.DEBUG), pytest.raises(StageError) as errorInfo:
        ai_image.drawObject("robot", TIMEOUT_SEC)

    assert errorInfo.value.reason == "no_image"
    assert fakeClaude.requests == []
    assert TEST_KEY not in caplog.text + str(errorInfo.value)


def test_cut_connection_is_no_image(fakeClaude):
    fakeClaude.status = None

    with pytest.raises(StageError) as errorInfo:
        ai_image.drawObject("robot", TIMEOUT_SEC)

    assert errorInfo.value.reason == "no_image"


@pytest.mark.parametrize(
    ("path", "reason"),
    [
        ("M0 0 H9", "cutout_too_small"),  # 넓이가 없음
        ("M600 600 H900 V900 H600 Z", "cutout_too_small"),  # 그림판 밖
        ("M0 0 H512 V512 H0 Z", "low_quality"),  # 배경까지 칠함
    ],
)
def test_unusable_drawing_is_rejected(fakeClaude, path, reason):
    fakeClaude.text = json.dumps({"shapes": [{"d": path, "fill": "#223344"}]})

    with pytest.raises(StageError) as errorInfo:
        ai_image.drawObject("robot", TIMEOUT_SEC)

    assert errorInfo.value.reason == reason


@pytest.mark.parametrize("path", ["L", "M0 0 H9", "M0 0 H512 V512 H0 Z"])
def test_unusable_drawing_is_drawn_once_more(fakeClaude, caplog, path):
    """Claude의 답은 매번 달라서, 한 번 잘못 그려도 다시 그리면 대개 쓸 수 있다."""
    fakeClaude.firstTexts = [json.dumps({"shapes": [{"d": path, "fill": "#223344"}]})]

    drawing = ai_image.drawObject("robot", TIMEOUT_SEC)

    assert drawing.getpixel((250, 450)) == (0x22, 0x33, 0x44, 255)
    assert len(fakeClaude.requests) == 2
    assert "한 번 더 그림" in caplog.text


def test_unusable_drawing_is_retried_only_once(fakeClaude):
    fakeClaude.text = "not json"

    with pytest.raises(StageError) as errorInfo:
        ai_image.drawObject("robot", TIMEOUT_SEC)

    assert errorInfo.value.reason == "bad_image"
    assert len(fakeClaude.requests) == 2


def test_second_drawing_stays_inside_total_time(fakeClaude):
    fakeClaude.text = "not json"
    fakeClaude.delaySec = 0.6
    startTime = time.monotonic()

    with pytest.raises(StageError) as errorInfo:
        ai_image.drawObject("robot", 1.0)

    assert errorInfo.value.reason == "timeout"
    assert time.monotonic() - startTime < 2


# ── 다시 쓰기 ──


def test_same_object_is_drawn_once(fakeClaude, monkeypatch):
    first = ai_image.drawObject("soccer ball", TIMEOUT_SEC)
    monkeypatch.delenv(ai_image.KEY_NAME)  # 저장해 둔 그림은 키가 없어도 쓴다

    second = ai_image.drawObject("soccer ball", TIMEOUT_SEC)

    assert len(fakeClaude.requests) == 1
    assert second.tobytes() == first.tobytes()
    assert [path.name for path in ai_image.SAVE_DIR.iterdir()] == ["soccer_ball.svg"]


def test_other_object_is_drawn_again(fakeClaude):
    ai_image.drawObject("ball", TIMEOUT_SEC)
    ai_image.drawObject("soccer ball", TIMEOUT_SEC)

    assert len(fakeClaude.requests) == 2


@pytest.mark.parametrize("path", ["M0 0 H9", "M0 0 H512 V512 H0 Z", "L"])
def test_failed_drawing_is_not_saved(fakeClaude, path):
    """못 쓸 그림을 저장하면 그 사물은 파일을 지울 때까지 계속 기본 그림이 된다."""
    wrongText = json.dumps({"shapes": [{"d": path, "fill": "#223344"}]})
    fakeClaude.firstTexts = [wrongText, wrongText]
    with pytest.raises(StageError):
        ai_image.drawObject("robot", TIMEOUT_SEC)

    ai_image.drawObject("robot", TIMEOUT_SEC)

    assert len(fakeClaude.requests) == 3


@pytest.mark.parametrize(
    "broken",
    [
        b"",
        b"<svg",
        b"\xff\xfe",
        b"<svg><text>hi</text></svg>",
        b'<svg xmlns="http://www.w3.org/2000/svg"></svg>',  # 읽히지만 아무것도 없음
    ],
)
def test_broken_saved_drawing_is_replaced(fakeClaude, broken):
    ai_image.SAVE_DIR.mkdir()
    (ai_image.SAVE_DIR / "robot.svg").write_bytes(broken)

    ai_image.drawObject("robot", TIMEOUT_SEC)
    ai_image.drawObject("robot", TIMEOUT_SEC)

    assert len(fakeClaude.requests) == 1


def test_drawing_is_used_even_if_it_cannot_be_saved(fakeClaude):
    ai_image.SAVE_DIR.write_bytes(b"")  # 폴더 자리에 파일이 있어 저장할 수 없다

    drawing = ai_image.drawObject("robot", TIMEOUT_SEC)

    assert drawing.getbbox() is not None


def test_failed_save_leaves_no_temp_file(fakeClaude):
    (ai_image.SAVE_DIR / "robot.svg").mkdir(parents=True)  # 파일 자리에 폴더가 있어 옮길 수 없다

    ai_image.drawObject("robot", TIMEOUT_SEC)

    assert [path.name for path in ai_image.SAVE_DIR.iterdir()] == ["robot.svg"]


# ── 프레임까지 ──


def test_article_without_photo_becomes_six_drawn_frames(fakeClaude, tmp_path):
    record, frames = runGenerate(loadInput("9ccf09229f5bec78"), tmp_path)

    assert (record["source"], record["photo_error"], record["ai_error"]) == ("ai", "no_image", None)
    assert record["quality"] is None  # 기사 사진 점수 자리라 AI 그림은 매기지 않는다
    assert "seismograph" in fakeClaude.requests[0]["messages"][0]["content"]
    assert len({frame.tobytes() for frame in frames}) == FRAME_COUNT  # 사진 그림처럼 살랑인다


def test_separate_piece_is_kept(fakeClaude, tmp_path):
    """몸통에서 떨어진 머리도 남는다. 사진처럼 가장 큰 덩어리만 남기면 사람 머리가 사라진다."""
    _, frames = runGenerate(loadInput("9ccf09229f5bec78"), tmp_path)

    alpha = np.asarray(frames[0])[..., 3]
    rows = np.flatnonzero(alpha.any(axis=1))
    topWidth = np.count_nonzero(alpha[rows[0] + 20])
    middleWidth = np.count_nonzero(alpha[rows[-1] - 20])
    assert topWidth < middleWidth / 2  # 맨 위는 좁은 머리, 아래는 넓은 몸통


def test_wide_object_is_not_dropped_by_photo_quality(fakeClaude, tmp_path):
    fakeClaude.text = json.dumps({"shapes": [{"d": "M20 220 H492 V300 H20 Z", "fill": "#223344"}]})

    record, _ = runGenerate(loadInput("d26c62d2f0b18474"), tmp_path)  # subway train

    assert record["source"] == "ai"


def test_first_filled_candidate_is_used_when_object_is_empty(fakeClaude, tmp_path):
    pipelineInput = PipelineInput(
        id="9ccf09229f5bec78", category="disaster", object_candidates=["", "house", "road"]
    )

    record, _ = runGenerate(pipelineInput, tmp_path)

    assert record["source"] == "ai"
    assert "house" in fakeClaude.requests[0]["messages"][0]["content"]


def test_no_object_name_does_not_call(fakeClaude, tmp_path):
    record, frames = runGenerate(PipelineInput(id="9ccf09229f5bec78", category="etc"), tmp_path)

    assert (record["source"], record["ai_error"]) == ("default", "no_image")
    assert len(frames) == FRAME_COUNT
    assert fakeClaude.requests == []


def test_good_photo_does_not_call(fakeClaude, tmp_path):
    record, _ = runGenerate(loadInput("06a87cd6e52b2d42"), tmp_path)

    assert record["source"] == "photo"
    assert fakeClaude.requests == []


def test_second_article_with_same_object_reuses_drawing(fakeClaude, tmp_path):
    first = loadInput("9ccf09229f5bec78")
    second = first.model_copy(update={"id": "0" * 16, "category": "life"})

    records = [runGenerate(item, tmp_path)[0] for item in (first, second)]

    assert [record["source"] for record in records] == ["ai", "ai"]
    assert len(fakeClaude.requests) == 1


def test_slow_claude_ends_with_default_in_time(fakeClaude, tmp_path, monkeypatch):
    fakeClaude.delaySec = 5
    monkeypatch.setattr(generator, "GENERATE_TIMEOUT_SEC", 2.0)
    monkeypatch.setattr(generator, "SAVE_RESERVE_SEC", 0.5)
    startTime = time.monotonic()

    record, frames = runGenerate(loadInput("9ccf09229f5bec78"), tmp_path)

    assert time.monotonic() - startTime < 4
    assert (record["source"], record["ai_error"]) == ("default", "timeout")
    assert len(frames) == FRAME_COUNT


def test_failed_claude_ends_with_default(fakeClaude, tmp_path):
    fakeClaude.status = 401

    record, frames = runGenerate(loadInput("9ccf09229f5bec78"), tmp_path)

    assert (record["source"], record["ai_error"]) == ("default", "no_image")
    assert len(frames) == FRAME_COUNT
