"""기사 한 건의 공통 뼈대와 B → C 입력.

- NewsBase      : 공통 뼈대. PipelineInput(B→C)과 NextItem(B→A)이 같이 물려받는다.
- PipelineInput : C의 image_pipeline.generate()에 넣는 입력 = NewsBase + image_url.

B 내부 DB 형식은 공통이 아니라 B 폴더에서 정한다.
"""

import re
from typing import Literal, get_args

from pydantic import BaseModel, Field, field_validator, model_validator

# 카테고리 10개 (MVP 고정). B가 정하고, C(이미지 재사용)와 A(표시) 둘 다 쓴다.
Category = Literal[
    "politics",
    "economy",
    "society",
    "world",
    "tech",
    "entertainment",
    "sports",
    "life",
    "disaster",
    "etc",
]
CATEGORIES: tuple[str, ...] = get_args(Category)

# 대표 사물 이름 규칙: 영어 소문자, 두 단어까지 (예: "snowman", "soccer ball").
# 한 단어로 줄이면 뜻이 달라질 수 있어서(ball ≠ soccer ball) 두 단어를 허용한다.
OBJECT_NAME_PATTERN = re.compile(r"^[a-z]+( [a-z]+)?$")


def checkObjectName(name: str) -> str:
    if name and not OBJECT_NAME_PATTERN.match(name):
        raise ValueError(f"영어 소문자 두 단어까지만: {name!r}")
    return name


# 대표 사물의 종류.
ObjectType = Literal["thing", "person", "place"]


class NewsBase(BaseModel):
    """기사 한 건의 공통 뼈대. B→C, B→A 양쪽에서 재사용한다."""

    id: str = Field(pattern=r"^[0-9a-f]{16}$", description="정규화한 원문 URL의 SHA-1 앞 16자")
    category: Category
    object_en: str = Field(default="", description="대표 사물, 영어 소문자 명사")
    object_type: ObjectType = "thing"
    object_candidates: list[str] = Field(
        default_factory=list, max_length=3, description="object_en 다음 후보"
    )

    @field_validator("object_en")
    @classmethod
    def _checkObjectEn(cls, value: str) -> str:
        return checkObjectName(value)

    @field_validator("object_candidates")
    @classmethod
    def _checkCandidates(cls, value: list[str]) -> list[str]:
        return [checkObjectName(name) for name in value]

    @model_validator(mode="after")
    def _checkNoDuplicate(self) -> "NewsBase":
        if self.object_en and self.object_en in self.object_candidates:
            raise ValueError("object_candidates에 object_en과 같은 값이 있음")
        if len(set(self.object_candidates)) != len(self.object_candidates):
            raise ValueError("object_candidates끼리 겹침")
        return self


# B → C 호출 약속
# B는 generate()를 한 번에 한 건씩 부른다(동시 호출 없음).
GENERATE_TIMEOUT_SEC = 60  # generate() 한 건 최대 시간. 넘으면 C가 그 안에서 끝내고 결과를 돌려준다
# 같은 id로 다시 불러도 기존 폴더는 고치지 않는다. 새로 만들면 새 폴더의 frame_dir을 돌려준다.


class PipelineInput(NewsBase):
    """B → C: image_pipeline.generate()의 입력."""

    image_url: str | None = Field(
        default=None,
        description="기사 원본 사진. http(s) 주소 또는 저장소 루트 기준 로컬 경로. 없으면 None",
    )
