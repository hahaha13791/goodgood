"""공통 규격의 로컬 PNG 프레임을 한 세트로 읽는다."""

from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, QSize
from PySide6.QtGui import QImage, QImageReader

from shared.schemas import FRAME_COUNT, FRAME_SIZE_PX


def loadFrames(directory: str | Path) -> tuple[QImage, ...]:
    """로컬 프레임을 파일명 순서로 읽고 모든 검증이 끝난 뒤 반환한다.

    파일을 읽지 못하면 OSError, 이미지 디코딩이나 규격 검증에 실패하면
    ValueError를 발생시킨다.
    """
    frameDir = Path(directory)
    frames: list[QImage] = []
    for index in range(FRAME_COUNT):
        framePath = frameDir / f"frame_{index:02d}.png"
        buffer = QBuffer()
        buffer.setData(framePath.read_bytes())
        buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        reader = QImageReader(buffer, b"png")
        if not reader.canRead():
            raise ValueError(f"PNG 프레임을 읽을 수 없습니다: {framePath}")
        if reader.size() != QSize(FRAME_SIZE_PX, FRAME_SIZE_PX):
            raise ValueError(
                f"프레임 크기는 {FRAME_SIZE_PX}×{FRAME_SIZE_PX}px이어야 합니다: {framePath}"
            )
        image = reader.read()
        if image.isNull():
            raise ValueError(f"PNG 프레임을 읽을 수 없습니다: {framePath}")
        if not image.hasAlphaChannel():
            raise ValueError(f"프레임에 알파 채널이 없습니다: {framePath}")
        frames.append(image)

    return tuple(frames)
