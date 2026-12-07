"""발표용 GIF 뽑기 (앱에는 안 씀, 앱은 PNG 6장을 플립북으로 재생).

프레임 폴더는 한 번 만들면 고치지 않는 규칙이라, GIF는 프레임 폴더가 아니라
generated/debug/{폴더 이름}/preview.gif(또는 --out)에 쓴다. 이미 있는 파일은 덮어쓰지 않는다.

실행: python -m image_pipeline.export_gif generated/frames/{폴더}
"""

import argparse
import io
from itertools import pairwise
from pathlib import Path

from PIL import Image

from image_pipeline.record import DEBUG_DIR
from shared.schemas import FRAME_COUNT, FRAME_FPS

# GIF는 시간을 10ms 단위로만 저장한다
GIF_TIME_STEP_MS = 10


def exportGif(frameDir: Path, gifPath: Path | None = None) -> Path:
    """frameDir의 frame_00.png~frame_05.png를 8fps GIF 하나로 묶는다.

    프레임 폴더 안에는 쓰지 않고(ValueError), 이미 있는 파일은 덮어쓰지 않는다(FileExistsError).
    """
    gifPath = gifPath or DEBUG_DIR / frameDir.name / "preview.gif"
    if gifPath.resolve().is_relative_to(frameDir.resolve()):
        raise ValueError(f"프레임 폴더 안에는 쓸 수 없음: {gifPath}")
    frames = []
    for index in range(FRAME_COUNT):
        # 주의: 파일을 바로 닫는다. Windows에서는 열어 둔 PNG를 앱이나 다른 명령이 지우지 못한다
        with Image.open(frameDir / f"frame_{index:02d}.png") as frame:
            frames.append(frame.convert("RGBA"))
    gifData = io.BytesIO()
    frames[0].save(
        gifData,
        format="GIF",  # --out의 확장자가 달라도 GIF로 쓴다
        save_all=True,
        append_images=frames[1:],
        duration=_frameDurationsMs(),
        loop=0,
        disposal=2,  # 투명 배경에서 이전 장이 남지 않게
    )
    gifPath.parent.mkdir(parents=True, exist_ok=True)
    try:
        # 주의: --out에 다른 기사의 프레임 PNG를 적으면 그 기사가 재생되지 않는다. 새 파일로만 연다("x")
        with gifPath.open("xb") as gifFile:
            gifFile.write(gifData.getbuffer())
    except FileExistsError as error:
        raise FileExistsError(f"이미 있는 파일은 덮어쓰지 않음: {gifPath}") from error
    return gifPath


def _frameDurationsMs() -> list[int]:
    """장마다 보여 줄 시간. 10ms 단위로 맞추면서 전체 길이는 FRAME_COUNT ÷ FRAME_FPS초가 되게 나눈다.

    주의: 모두 125ms로 주면 Pillow가 120ms로 버려서 GIF가 앱보다 빨라진다. 그래서 120·130ms를 번갈아 쓴다.
    """
    stepsPerSec = 1000 // GIF_TIME_STEP_MS
    endTimesMs = [
        index * stepsPerSec // FRAME_FPS * GIF_TIME_STEP_MS for index in range(FRAME_COUNT + 1)
    ]
    return [end - start for start, end in pairwise(endTimesMs)]


def main() -> None:
    """명령줄에서 받은 프레임 폴더를 GIF로 묶고 GIF 경로를 출력한다."""
    parser = argparse.ArgumentParser(description="프레임 폴더를 발표용 GIF로")
    parser.add_argument("frame_dir", help="예: generated/frames/06a87cd6e52b2d42")
    parser.add_argument("--out", help="GIF 파일 경로 (기본: generated/debug/{폴더}/preview.gif)")
    args = parser.parse_args()
    try:
        print(exportGif(Path(args.frame_dir), Path(args.out) if args.out else None))
    except (ValueError, FileExistsError) as error:
        parser.exit(1, f"{error}\n")  # 쓸 수 없는 경로면 이유만 알려 주고 끝낸다


if __name__ == "__main__":
    main()
