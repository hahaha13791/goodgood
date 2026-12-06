"""단계들이 같이 쓰는 것: 단계 실패(StageError), 남은 시간, 중간 이미지 저장.

중간 이미지는 generated/debug/{프레임 폴더 이름}/01_input.png, 02_cutout.png … 처럼 남겨서
어느 단계에서 망가졌는지 눈으로 바로 찾는다.
"""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image

from image_pipeline.record import FailReason
from shared.schemas import PipelineInput

logger = logging.getLogger(__name__)


class StageError(Exception):
    """단계가 실패했을 때. reason은 내부 기록에 남길 실패 이유."""

    def __init__(self, reason: FailReason, detail: str = "") -> None:
        super().__init__(detail or reason)
        self.reason = reason


@dataclass
class Deadline:
    """generate() 한 건의 시간 예산."""

    seconds: float
    startTime: float = field(default_factory=time.monotonic)

    def remaining(self) -> float:
        """남은 시간(초). 시간을 넘겼으면 음수."""
        return self.seconds - (time.monotonic() - self.startTime)

    def expired(self) -> bool:
        """시간 예산을 다 썼는지."""
        return self.remaining() <= 0


@dataclass
class StageContext:
    """단계들이 함께 받는 것: 입력, 남은 시간, 중간 이미지 폴더, 품질 점수."""

    pipelineInput: PipelineInput
    deadline: Deadline
    debugDir: Path
    stepCount: int = 0
    # 사진 경로가 매긴 품질 점수(0~1). generate()가 C 내부 기록(result.json)으로 옮긴다
    quality: float | None = None

    def checkTime(self) -> None:
        """시간 예산을 넘겼으면 StageError(timeout)로 멈춘다. 단계 사이마다 부른다.

        주의: 파이썬 스레드는 밖에서 강제로 끝낼 수 없다. 그래서 시간이 넘은 작업은
        다음 확인 지점에서 스스로 멈추게 한다.
        """
        if self.deadline.expired():
            raise StageError("timeout", "시간 예산을 넘김")

    def saveDebugText(self, stepName: str, text: str, suffix: str) -> Path:
        """글자로 된 중간 결과(SVG 등)를 순번을 붙여 저장한다. 예: 06_line.svg

        saveDebug처럼 시간을 확인하고, 못 써도 단계는 계속 간다.
        """
        return self._saveDebugFile(
            f"{stepName}{suffix}", lambda path: path.write_text(text, encoding="utf-8")
        )

    def saveDebug(self, stepName: str, image: Image.Image) -> Path:
        """중간 이미지를 순번을 붙여 저장한다. 예: 01_input.png

        단계가 끝날 때마다 부르므로 여기서 시간도 확인한다. 시간이 넘은 뒤에는 저장하지 않는다.
        """
        return self._saveDebugFile(f"{stepName}.png", image.save)

    def _saveDebugFile(self, fileName: str, writeFile: Callable[[Path], object]) -> Path:
        """시간을 확인하고 순번을 붙인 경로(예: 01_input.png)를 만들어 writeFile로 쓴다."""
        self.checkTime()
        self.stepCount += 1
        filePath = self.debugDir / f"{self.stepCount:02d}_{fileName}"
        try:
            self.debugDir.mkdir(parents=True, exist_ok=True)
            writeFile(filePath)
        except OSError:
            # 주의: 중간 결과는 확인용이다. 못 써도 그림 만드는 단계는 계속 간다.
            logger.warning("중간 결과 저장 실패: %s", filePath, exc_info=True)
        return filePath
