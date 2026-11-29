"""C → B 호출 규칙: generate()의 반환값.

받는 쪽은 만드는 과정을 몰라도 된다. 재사용성을 높이려고, C는 이미 만든 프레임 폴더를
다른 기사에도 가리킬 수 있다. 그래서 프레임 위치는 id가 아니라 frame_dir로 찾는다.

- 한 번 만든 프레임 폴더는 고치지 않는다. 다시 만들면 새 폴더 + 새 frame_dir.
- MVP에서는 프레임 폴더를 지우지 않는다(나중에 정리가 필요하면 C만).
"""

from pydantic import BaseModel, Field, field_validator

from shared.schemas.article import Category

# 프레임 규격은 고정이라 데이터 칸으로 주고받지 않고 이 상수를 같이 쓴다: 256×256 투명 PNG 6장, 8fps
FRAME_COUNT = 6
FRAME_FPS = 8
FRAME_SIZE_PX = 256

# 프레임 폴더는 모두 이 아래 (shared.config.FRAMES_DIR과 같은 곳)
FRAMES_PREFIX = "generated/frames/"


class FrameMeta(BaseModel):
    """플립북 한 세트의 정보. 프레임 장수·속도·크기는 위 상수로 고정."""

    id: str = Field(pattern=r"^[0-9a-f]{16}$", description="기사 id")
    category: Category = Field(
        description="입력(PipelineInput)으로 받은 값 그대로. A가 결과를 띄울 때 사용"
    )
    frame_dir: str = Field(
        description="프레임이 있는 폴더, 저장소 루트 기준. 늘 generated/frames/ 아래. "
        "재사용하면 다른 기사나 공용 폴더를 가리킬 수 있다. 예: generated/frames/06a87cd6e52b2d42"
    )

    @field_validator("frame_dir")
    @classmethod
    def _checkFrameDir(cls, value: str) -> str:
        value = value.replace("\\", "/").rstrip("/")
        if not value.startswith(FRAMES_PREFIX) or ".." in value.split("/"):
            raise ValueError(f"frame_dir은 {FRAMES_PREFIX} 아래여야 함: {value!r}")
        return value

    def framesUrl(self) -> str:
        """서버가 내보낼 주소. NextItem.frames_url에 그대로 쓴다. 예: /frames/06a87cd6e52b2d42/"""
        return "/frames/" + self.frame_dir.removeprefix(FRAMES_PREFIX) + "/"

    def frameNames(self) -> list[str]:
        """frame_00.png, frame_01.png … 파일 이름 목록."""
        return [f"frame_{i:02d}.png" for i in range(FRAME_COUNT)]
