"""발표용 GIF: 6장, 8fps, 투명 배경, 프레임 폴더는 그대로."""

import json
import shutil
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from image_pipeline import export_gif, generate
from image_pipeline.export_gif import exportGif
from shared.mock import MOCK_DIR
from shared.schemas import FRAME_COUNT, FRAME_FPS, PipelineInput

FRAME_DIR = MOCK_DIR / "frames" / "06a87cd6e52b2d42"
TOTAL_MS = 1000 * FRAME_COUNT / FRAME_FPS


@pytest.fixture
def swayingFrameDir(tmp_path) -> Path:
    """generate()가 만든, 살랑임으로 6장이 모두 다른 프레임 폴더."""
    rows = json.loads((MOCK_DIR / "pipeline_inputs.json").read_text(encoding="utf-8"))
    row = next(row for row in rows if (row["image_url"] or "").endswith("/snowman.jpg"))
    meta = generate(
        PipelineInput.model_validate(row),
        framesDir=tmp_path / "frames",
        debugDir=tmp_path / "debug",
    )
    return tmp_path / "frames" / meta.frame_dir.removeprefix("generated/frames/")


def readGif(gifPath: Path) -> tuple[list[int], list[np.ndarray]]:
    """GIF의 장마다 (보여 주는 시간 ms, 투명도)."""
    durations, alphas = [], []
    with Image.open(gifPath) as gif:
        assert gif.format == "GIF"
        assert gif.info["loop"] == 0  # 끝없이 되풀이
        for index in range(gif.n_frames):
            gif.seek(index)
            durations.append(gif.info["duration"])
            alphas.append(np.asarray(gif.convert("RGBA"))[..., 3])
    return durations, alphas


def readFolder(frameDir: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in frameDir.iterdir()}


def test_gif_plays_six_frames_at_app_speed(swayingFrameDir, tmp_path):
    before = readFolder(swayingFrameDir)

    durations, alphas = readGif(exportGif(swayingFrameDir, tmp_path / "preview.gif"))

    assert len(durations) == FRAME_COUNT  # 6장이 모두 달라서 합쳐지지 않는다
    assert sum(durations) == TOTAL_MS
    assert max(durations) - min(durations) <= export_gif.GIF_TIME_STEP_MS
    for index, alpha in enumerate(alphas):
        # 장 순서가 같고, 배경은 투명하고, 앞 장이 남지 않는다
        with Image.open(swayingFrameDir / f"frame_{index:02d}.png") as frame:
            original = np.asarray(frame.convert("RGBA"))[..., 3]
        np.testing.assert_array_equal(alpha == 0, original == 0)
    assert readFolder(swayingFrameDir) == before  # 프레임 폴더는 고치지 않는다


def test_same_frames_keep_total_time(tmp_path):
    # Pillow는 똑같은 장이 이어지면 한 장으로 합치고 시간을 더한다
    durations, _ = readGif(exportGif(FRAME_DIR, tmp_path / "preview.gif"))

    assert sum(durations) == TOTAL_MS


def test_refuses_to_write_into_frame_folder(swayingFrameDir):
    before = readFolder(swayingFrameDir)

    with pytest.raises(ValueError, match="프레임 폴더"):
        exportGif(swayingFrameDir, swayingFrameDir / "preview.gif")

    assert readFolder(swayingFrameDir) == before


def test_refuses_to_overwrite_existing_file(swayingFrameDir, tmp_path, monkeypatch, capsys):
    # 다른 기사의 프레임을 --out에 잘못 적어도 그 기사가 앱에서 그대로 재생돼야 한다
    otherDir = tmp_path / "other_article"
    shutil.copytree(FRAME_DIR, otherDir)
    before = readFolder(otherDir)
    outPath = otherDir / "frame_02.png"
    monkeypatch.setattr(sys, "argv", ["export_gif", str(swayingFrameDir), "--out", str(outPath)])

    with pytest.raises(SystemExit) as exitInfo:
        export_gif.main()

    assert exitInfo.value.code == 1
    assert str(outPath) in capsys.readouterr().err  # 어느 파일 때문인지 알려 준다
    assert readFolder(otherDir) == before


def test_default_path_is_debug_folder(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(export_gif, "DEBUG_DIR", tmp_path / "debug")
    monkeypatch.setattr(sys, "argv", ["export_gif", str(FRAME_DIR)])

    export_gif.main()

    gifPath = tmp_path / "debug" / FRAME_DIR.name / "preview.gif"
    assert gifPath.is_file()
    assert str(gifPath) in capsys.readouterr().out


def test_out_option_chooses_path_and_still_writes_gif(tmp_path, monkeypatch):
    monkeypatch.setattr(export_gif, "DEBUG_DIR", tmp_path / "debug")
    outPath = tmp_path / "slides" / "snowman.png"  # 확장자를 잘못 적어도 GIF로 쓴다
    monkeypatch.setattr(sys, "argv", ["export_gif", str(FRAME_DIR), "--out", str(outPath)])

    export_gif.main()

    durations, _ = readGif(outPath)
    assert sum(durations) == TOTAL_MS
    assert not (tmp_path / "debug").exists()
