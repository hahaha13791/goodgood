"""③ 인물 실루엣(cutout.makeSilhouette). 진짜 모델 테스트는 이 PC에 모델 파일이 있을 때만 돈다."""

import cv2
import numpy as np
import pytest
from PIL import Image, ImageColor, ImageDraw

from image_pipeline import generate
from image_pipeline.context import StageError
from image_pipeline.processors import cutout
from shared.mock import MOCK_DIR
from shared.schemas import PipelineInput

PERSON_INPUT = PipelineInput(
    id="26ceebc646eede96",
    category="politics",
    object_en="speaker",
    object_type="person",
    image_url="shared/mock/photos/person_speech.jpg",
)
THING_INPUT = PipelineInput(
    id="06a87cd6e52b2d42",
    category="life",
    object_type="thing",
    image_url="shared/mock/photos/snowman.jpg",
)


def silhouetteColor() -> tuple[int, int, int]:
    return ImageColor.getrgb(cutout.loadStyle()["silhouette_color"])[:3]


def makePerson(size: int = 300) -> Image.Image:
    """정리 단계를 거친 것 같은 인물 그림: 투명한 바탕에 머리·눈·입·몸."""
    person = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(person)
    draw.rounded_rectangle((70, 140, 230, 290), radius=40, fill=(40, 60, 120, 255))  # 몸
    draw.ellipse((110, 30, 190, 130), fill=(230, 190, 160, 255))  # 머리
    draw.ellipse((130, 65, 142, 77), fill=(20, 20, 20, 255))  # 눈
    draw.ellipse((158, 65, 170, 77), fill=(20, 20, 20, 255))
    draw.rectangle((135, 100, 165, 108), fill=(180, 60, 60, 255))  # 입
    return person


def opaqueMask(image: Image.Image) -> np.ndarray:
    return np.asarray(image.getchannel("A")) == 255


def opaqueColors(image: Image.Image) -> set[tuple[int, int, int]]:
    pixels = np.asarray(image.convert("RGBA"))
    return {tuple(int(v) for v in color) for color in pixels[pixels[..., 3] == 255][:, :3]}


# ── 한 가지 색으로 채우기 (#71)


def test_silhouette_has_one_color_and_no_face_details():
    person = makePerson()
    assert len(opaqueColors(person)) > 1  # 원래는 얼굴 세부가 있음

    silhouette = cutout.makeSilhouette(person)

    assert opaqueColors(silhouette) == {silhouetteColor()}


def test_silhouette_keeps_outline():
    person = makePerson()

    silhouette = cutout.makeSilhouette(person)

    before, after = opaqueMask(person), opaqueMask(silhouette)
    assert silhouette.size == person.size
    assert abs(int(after.sum()) - int(before.sum())) < before.sum() * 0.03
    assert set(np.unique(np.asarray(silhouette.getchannel("A")))) <= {0, 255}


def test_transparent_area_is_fully_clear():
    # 투명한 곳에 색이 남아 있으면 투명도를 버리는 단계(엣지 등)에서 그림이 통째로 한 색이 된다
    pixels = np.asarray(cutout.makeSilhouette(makePerson()))

    assert (pixels[pixels[..., 3] == 0] == 0).all()


@pytest.mark.parametrize("colorText", ["not-a-color", "", None])
def test_bad_color_setting_is_internal(colorText, monkeypatch):
    monkeypatch.setattr(cutout, "loadStyle", lambda: {"silhouette_color": colorText})

    with pytest.raises(StageError) as errorInfo:
        cutout.makeSilhouette(makePerson())

    assert errorInfo.value.reason == "internal"


def test_generate_makes_silhouette_for_person(tmp_path):
    meta = generate(PERSON_INPUT, framesDir=tmp_path / "frames", debugDir=tmp_path / "debug")

    debugDir = tmp_path / "debug" / meta.id
    with Image.open(debugDir / "04_silhouette.png") as silhouette:
        assert opaqueColors(silhouette) == {silhouetteColor()}


def test_generate_skips_silhouette_for_thing(tmp_path):
    meta = generate(THING_INPUT, framesDir=tmp_path / "frames", debugDir=tmp_path / "debug")

    debugDir = tmp_path / "debug" / meta.id
    assert (debugDir / "03_clean.png").is_file()
    assert not list(debugDir.glob("*_silhouette.png"))


def test_real_person_photo_becomes_silhouette(realRembg):
    photo = Image.open(MOCK_DIR / "photos" / "person_speech.jpg").convert("RGB")
    cleaned = cutout.cleanCutout(cutout.removeBackground(photo))
    assert len(opaqueColors(cleaned)) > 1  # 얼굴·옷 색이 있음

    silhouette = cutout.makeSilhouette(cleaned)

    assert opaqueColors(silhouette) == {silhouetteColor()}
    # 64px로 줄여도 한 덩어리이고, 사람처럼 세로로 길다
    small = (np.asarray(silhouette.resize((64, 64)).getchannel("A")) >= 128).astype(np.uint8)
    count, _, stats, _ = cv2.connectedComponentsWithStats(small, connectivity=8)
    assert count - 1 == 1
    assert stats[1, cv2.CC_STAT_HEIGHT] > stats[1, cv2.CC_STAT_WIDTH]
