"""⑧ 플립북 프레임 효과(frames.py): 좌우로 살랑임."""

import json

import numpy as np
import pytest
from PIL import Image

from image_pipeline import generate, generator
from image_pipeline.config import loadPipelineConfig
from image_pipeline.context import Deadline, StageContext, StageError
from image_pipeline.processors import frames, render
from shared.mock import MOCK_DIR
from shared.schemas import FRAME_COUNT, FRAME_SIZE_PX, PipelineInput

WORK_PX = 512
# 작업 크기 좌표에서 가장 크게 움직이는 양
MAX_MOVE_PX = loadPipelineConfig()["sway_px"] * WORK_PX / FRAME_SIZE_PX


def box(left: float, top: float, right: float, bottom: float) -> np.ndarray:
    """simplifyLines가 돌려주는 모양((점 수, 2), float32)의 네모 윤곽선."""
    return np.array([[left, top], [right, top], [right, bottom], [left, bottom]], np.float32)


OUTLINE = [box(150, 60, 350, 450)]
# 바깥 선 위의 점(150, 250)에서 시작하는 안쪽 선
LINES = [np.array([[150, 250], [250, 250], [250, 400]], np.float32)]
# 세로로 긴 것, 옆으로 넓은 것, 작은 것, 떨어진 두 조각
OUTLINES = {
    "tall": [box(230, 45, 280, 467)],
    "wide": [box(45, 200, 467, 300)],
    "small": [box(240, 240, 270, 270)],
    "two_pieces": [box(60, 60, 200, 300), box(300, 200, 450, 450)],
}


def outlineFrames(outline: list[np.ndarray]) -> list[np.ndarray]:
    """프레임마다 바깥 윤곽선의 점을 모두 이어 붙인 것."""
    return [np.concatenate(parts) for parts, _ in frames.swayFrames(outline, [], WORK_PX)]


@pytest.mark.parametrize("name", OUTLINES)
def test_shape_does_not_change(name):
    # 점마다 따로 옮기면 그림이 울렁거려 보인다. 점 사이 거리가 6장 모두 그대로여야 한다
    original = np.concatenate(OUTLINES[name])
    distances = np.linalg.norm(original[:, None] - original[None], axis=-1)

    for points in outlineFrames(OUTLINES[name]):
        moved = np.linalg.norm(points[:, None] - points[None], axis=-1)
        np.testing.assert_allclose(moved, distances, atol=1e-3)


@pytest.mark.parametrize("name", OUTLINES)
def test_farthest_point_moves_about_sway_px(name):
    original = np.concatenate(OUTLINES[name])
    moves = [
        np.linalg.norm(points - original, axis=1).max() for points in outlineFrames(OUTLINES[name])
    ]

    # 그림 크기와 상관없이 sway_px를 넘지 않고(float32라 조금 여유), 거의 그만큼은 움직인다
    assert max(moves) <= MAX_MOVE_PX + 1e-3
    assert max(moves) > MAX_MOVE_PX * 0.9


def test_bottom_center_stays_and_top_goes_both_ways():
    bottomCenter = np.array([[250, 450]], np.float32)  # 바깥 네모의 맨 아래 가운데
    topShifts = []
    for (outline,), (marker,) in frames.swayFrames(OUTLINE, [bottomCenter], WORK_PX):
        np.testing.assert_allclose(marker, bottomCenter, atol=1e-3)
        topShifts.append(float((outline[:2] - OUTLINE[0][:2])[:, 0].mean()))

    # 왼쪽과 오른쪽으로 같은 만큼 기운다
    assert max(topShifts) > 1
    assert min(topShifts) == pytest.approx(-max(topShifts), abs=1e-3)


def test_pivot_is_middle_of_width_even_when_points_gather_on_one_side():
    # 점이 왼쪽에 몰린 윤곽선. 점의 평균을 붙박으면 그림 가운데가 아니라 왼쪽으로 치우친다
    leftPoints = [[150, y] for y in range(440, 60, -20)]
    outline = [np.array([[150, 60], [350, 60], [350, 450], [150, 450], *leftPoints], np.float32)]
    bottomCenter = np.array([[250, 450]], np.float32)

    for _, (marker,) in frames.swayFrames(outline, [bottomCenter], WORK_PX):
        np.testing.assert_allclose(marker, bottomCenter, atol=1e-3)


def test_six_frames_all_differ():
    outlines = outlineFrames(OUTLINE)

    assert len(outlines) == FRAME_COUNT
    for index, points in enumerate(outlines):
        for other in outlines[index + 1 :]:
            # 프레임으로 줄여도 달라 보일 만큼(작업 크기 1px 넘게) 다르다
            assert np.abs(points - other).max() > 1


def test_last_frame_leads_back_to_first():
    # 6장을 이어 돌릴 때 마지막 장 → 첫 장도 다른 장 사이보다 크게 튀지 않는다
    outlines = outlineFrames(OUTLINE)
    steps = [
        np.linalg.norm(outlines[(index + 1) % FRAME_COUNT] - outlines[index], axis=1).max()
        for index in range(FRAME_COUNT)
    ]

    assert steps[-1] <= max(steps[:-1]) + 1e-3
    # 사인 곡선을 6등분하면 한 걸음은 가장 크게 움직이는 양을 넘지 않는다
    assert max(steps) <= MAX_MOVE_PX + 1e-3


def test_line_touching_outline_moves_with_it():
    outlineWithJoint = [np.insert(OUTLINE[0], 4, [150, 250], axis=0)]

    for (outline,), (line,) in frames.swayFrames(outlineWithJoint, LINES, WORK_PX):
        np.testing.assert_array_equal(outline[4], line[0])


def test_keeps_input_and_point_array_shape_and_type():
    before = [OUTLINE[0].copy(), LINES[0].copy()]

    for (outline,), (line,) in frames.swayFrames(OUTLINE, LINES, WORK_PX):
        assert outline.shape == OUTLINE[0].shape and outline.dtype == np.float32
        assert line.shape == LINES[0].shape and line.dtype == np.float32
    np.testing.assert_array_equal(OUTLINE[0], before[0])
    np.testing.assert_array_equal(LINES[0], before[1])


def test_zero_sway_keeps_lines(monkeypatch):
    stillConfig = {**loadPipelineConfig(), "sway_px": 0}
    monkeypatch.setattr(frames, "loadPipelineConfig", lambda: stillConfig)

    for (outline,), (line,) in frames.swayFrames(OUTLINE, LINES, WORK_PX):
        np.testing.assert_array_equal(outline, OUTLINE[0])
        np.testing.assert_array_equal(line, LINES[0])


# ── generate()에 연결


def loadMockInput(photoName: str) -> PipelineInput:
    rows = json.loads((MOCK_DIR / "pipeline_inputs.json").read_text(encoding="utf-8"))
    row = next(row for row in rows if (row["image_url"] or "").endswith(f"/{photoName}.jpg"))
    return PipelineInput.model_validate(row)


def readFrames(tmp_path, pipelineInput: PipelineInput) -> list[np.ndarray]:
    meta = generate(pipelineInput, framesDir=tmp_path / "frames", debugDir=tmp_path / "debug")
    frameDir = tmp_path / "frames" / meta.frame_dir.removeprefix("generated/frames/")
    images = []
    for fileName in meta.frameNames():
        with Image.open(frameDir / fileName) as image:
            images.append(np.asarray(image.convert("RGBA")))
    return images


@pytest.mark.parametrize("photoName", ["snowman", "person_speech"])
def test_generate_same_input_twice_gives_same_pixels(tmp_path, photoName):
    pipelineInput = loadMockInput(photoName)

    first = readFrames(tmp_path / "first", pipelineInput)
    second = readFrames(tmp_path / "second", pipelineInput)

    assert len(first) == FRAME_COUNT
    for frameA, frameB in zip(first, second, strict=True):
        np.testing.assert_array_equal(frameA, frameB)
    assert len({frame.tobytes() for frame in first}) == FRAME_COUNT  # 6장은 서로 다름


def test_generate_real_photo_frames_change_only_a_little(samplePhotoName, realRembg, tmp_path):
    # 진짜 모델로 만든 그림도 장마다 조금만 달라야 한다(살랑임이지 다른 그림이 아님)
    images = readFrames(tmp_path, loadMockInput(samplePhotoName))

    first = images[0][..., 3] > 0
    for image in images[1:]:
        drawn = image[..., 3] > 0
        changedRatio = (drawn != first).sum() / first.sum()
        assert 0 < changedRatio < 0.15


def test_stops_drawing_frames_when_time_runs_out(tmp_path, monkeypatch):
    # 작업 스레드는 하나뿐이라, 시간이 넘은 기사가 남은 장을 계속 그리면 다음 기사가 기다린다
    context = StageContext(loadMockInput("snowman"), Deadline(seconds=60), tmp_path)
    renderSvg = render.renderSvg
    drawnCount = 0

    def renderUntilTimeIsUp(svgText: str) -> Image.Image:
        nonlocal drawnCount
        drawnCount += 1
        if drawnCount == 3:  # 기울이기 전 그림 1장 + 프레임 2장
            context.deadline.seconds = 0
        return renderSvg(svgText)

    monkeypatch.setattr(render, "renderSvg", renderUntilTimeIsUp)

    with pytest.raises(StageError) as caught:
        generator._makeFromPhoto(context)

    assert caught.value.reason == "timeout"
    assert drawnCount == 3
