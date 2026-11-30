"""단계들이 같이 쓰는 것: 남은 시간, 중간 이미지 저장.

중간 이미지는 generated/debug/{프레임 폴더 이름}/01_input.png, 02_cutout.png … 처럼 남겨서
어느 단계에서 망가졌는지 눈으로 바로 찾는다.
"""

import time
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image

from shared.schemas import PipelineInput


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
    """단계들이 함께 받는 것: 입력, 남은 시간, 중간 이미지 폴더."""

    pipelineInput: PipelineInput
    deadline: Deadline
    debugDir: Path
    stepCount: int = 0

    def saveDebug(self, stepName: str, image: Image.Image) -> Path:
        """중간 이미지를 순번을 붙여 저장한다. 예: 01_input.png"""
        self.stepCount += 1
        self.debugDir.mkdir(parents=True, exist_ok=True)
        imagePath = self.debugDir / f"{self.stepCount:02d}_{stepName}.png"
        image.save(imagePath)
        return imagePath
