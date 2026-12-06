"""③ 인물 실루엣(cutout.makeSilhouette). 진짜 모델 테스트는 이 PC에 모델 파일이 있을 때만 돈다."""

import time

import cv2
import numpy as np
import pytest
from PIL import Image, ImageColor, ImageDraw

from image_pipeline import generate, generator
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


def maskImage(mask: np.ndarray) -> Image.Image:
    """마스크(0/1)를 정리 단계 결과 모양의 RGBA로."""
    image = Image.new("RGBA", (mask.shape[1], mask.shape[0]), (200, 60, 40, 255))
    image.putalpha(Image.fromarray(mask.astype(np.uint8) * 255, "L"))
    return image


def outlineLength(mask: np.ndarray) -> float:
    contours, _ = cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    return sum(cv2.arcLength(contour, True) for contour in contours)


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


@pytest.fixture
def silhouetteOn(monkeypatch):
    """pipeline.json의 person_silhouette을 켠 것처럼 한다."""
    turnedOn = {**generator.loadPipelineConfig(), "person_silhouette": True}
    monkeypatch.setattr(generator, "loadPipelineConfig", lambda: turnedOn)


def test_generate_draws_person_with_lines_by_default(tmp_path):
    # 실루엣은 무슨 장면인지(옷·연단·마이크)도 지워서, 기본은 인물도 사물처럼 안쪽 선까지 그린다
    meta = generate(PERSON_INPUT, framesDir=tmp_path / "frames", debugDir=tmp_path / "debug")

    debugDir = tmp_path / "debug" / meta.id
    assert not list(debugDir.glob("*_silhouette.png"))
    lineSvg = next(debugDir.glob("*_line.svg")).read_text(encoding="utf-8")
    assert '<g class="lines"' in lineSvg and "<path" in lineSvg.split('<g class="lines"')[1]


def test_generate_makes_silhouette_for_person(tmp_path, silhouetteOn):
    meta = generate(PERSON_INPUT, framesDir=tmp_path / "frames", debugDir=tmp_path / "debug")

    debugDir = tmp_path / "debug" / meta.id
    with Image.open(debugDir / "04_silhouette.png") as silhouette:
        assert opaqueColors(silhouette) == {silhouetteColor()}


def test_generate_skips_silhouette_for_thing(tmp_path, silhouetteOn):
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


# ── 가장자리 다듬기 (#72)


def makeJaggedMask() -> np.ndarray:
    """사각형 대상의 오른쪽에 1px 잔털, 옆에 떨어진 점 몇 개."""
    mask = np.zeros((400, 400), np.uint8)
    mask[50:350, 100:300] = 1
    for row in range(60, 340, 10):
        mask[row, 300:306] = 1  # 잔털: 1px 두께, 6px 길이
    mask[20:22, 320:322] = 1  # 떨어진 점
    mask[380:382, 50:52] = 1
    return mask


def test_smoothing_removes_spurs_and_specks():
    silhouette = opaqueMask(cutout.makeSilhouette(maskImage(makeJaggedMask())))

    assert silhouette[:, 303:].sum() == 0  # 잔털과 오른쪽 점이 사라짐
    assert silhouette[370:, :].sum() == 0  # 아래쪽 점도 사라짐


def test_smoothing_keeps_area_and_shortens_outline():
    jagged = makeJaggedMask()

    silhouette = opaqueMask(cutout.makeSilhouette(maskImage(jagged)))

    rectArea = 300 * 200
    assert abs(int(silhouette.sum()) - rectArea) < rectArea * 0.03
    assert outlineLength(silhouette) < outlineLength(jagged)


def test_head_on_thin_neck_is_kept():
    mask = np.zeros((300, 300), np.uint8)
    mask[150:290, 70:230] = 1  # 몸
    mask[40:130, 110:190] = 1  # 머리
    mask[130:150, 149:152] = 1  # 3px 목: 다듬으면 끊긴다

    silhouette = opaqueMask(cutout.makeSilhouette(maskImage(mask)))

    assert silhouette[40:130, 110:190].mean() > 0.9  # 머리가 남음
    assert silhouette[150:290, 70:230].mean() > 0.9  # 몸도 남음


def makeRaisedArms(sizePx: int) -> np.ndarray:
    """두 팔을 든 사람 모양. 팔 두께는 그림 한 변의 4%."""
    mask = np.zeros((sizePx, sizePx), np.uint8)
    unit = sizePx / 100
    cv2.rectangle(mask, (int(35 * unit), int(40 * unit)), (int(65 * unit), int(95 * unit)), 1, -1)
    cv2.circle(mask, (int(50 * unit), int(28 * unit)), int(10 * unit), 1, -1)
    armPx = max(1, round(4 * unit))
    cv2.line(mask, (int(36 * unit), int(45 * unit)), (int(15 * unit), int(10 * unit)), 1, armPx)
    cv2.line(mask, (int(64 * unit), int(45 * unit)), (int(85 * unit), int(10 * unit)), 1, armPx)
    return mask


@pytest.mark.parametrize("sizePx", [96, 240, 960])
def test_thin_arms_survive_at_any_photo_size(sizePx):
    """다듬는 크기는 프레임(256px) 기준이라, 사진 크기가 달라도 같은 자세는 같은 모양으로 남는다."""
    mask = makeRaisedArms(sizePx)
    armArea = mask[: int(sizePx * 0.3), :].astype(bool)  # 머리 위쪽: 팔 끝부분

    silhouette = opaqueMask(cutout.makeSilhouette(maskImage(mask)))

    assert silhouette[: int(sizePx * 0.3), :][armArea[: int(sizePx * 0.3), :]].mean() > 0.9


def test_small_head_on_thin_neck_is_kept():
    """PR #76 리뷰: 머리가 전체의 2%보다 작아도, 가는 목이 끊겨 떨어졌다고 버리면 안 된다."""
    mask = np.zeros((300, 300), np.uint8)
    mask[140:280, 70:230] = 1  # 몸
    mask[100:120, 140:160] = 1  # 작은 머리: 전체의 약 1.7%
    mask[120:140, 149:152] = 1  # 3px 목

    silhouette = opaqueMask(cutout.makeSilhouette(maskImage(mask)))

    assert silhouette[100:120, 140:160].mean() > 0.9  # 머리가 남음
    assert silhouette[120:140, 149:152].mean() > 0.9  # 목도 남아서 몸과 이어짐
    count, _ = cv2.connectedComponents(silhouette.astype(np.uint8), connectivity=8)
    assert count - 1 == 1


def test_thin_arm_is_kept():
    """끝이 막힌 가는 팔은 잔털처럼 한 곳에만 붙어 있지만, 길어서 지킨다."""
    mask = np.zeros((300, 300), np.uint8)
    mask[100:280, 90:210] = 1  # 몸
    mask[150:153, 10:90] = 1  # 3px 두께, 80px 길이 팔

    silhouette = opaqueMask(cutout.makeSilhouette(maskImage(mask)))

    assert silhouette[150:153, 10:90].mean() > 0.9


def test_many_spurs_are_removed_quickly():
    # 큰 사진의 털 많은 가장자리처럼 잔털이 수천 개
    mask = np.zeros((1000, 1000), np.uint8)
    mask[100:900, 100:900] = 1
    mask[100:900:2, 900:904] = 1  # 오른쪽 잔털 400개
    mask[100:900:2, 96:100] = 1  # 왼쪽 잔털 400개
    mask[96:100, 100:900:2] = 1  # 위쪽 잔털 400개
    startTime = time.monotonic()

    silhouette = opaqueMask(cutout.makeSilhouette(maskImage(mask)))

    assert time.monotonic() - startTime < 3
    assert silhouette[:, 905:].sum() == 0 and silhouette[:, :95].sum() == 0


def test_thin_subject_is_not_erased():
    mask = np.zeros((300, 300), np.uint8)
    mask[50:250, 148:151] = 1  # 3px 두께 막대: 다듬기 크기보다 가늘다

    silhouette = opaqueMask(cutout.makeSilhouette(maskImage(mask)))

    assert silhouette.sum() == mask.sum()  # 다 지워지는 대신 원래 모양을 그대로 씀


def test_smoothing_can_be_turned_off(monkeypatch):
    config = {**cutout.loadPipelineConfig(), "silhouette_smooth_px": 0}
    monkeypatch.setattr(cutout, "loadPipelineConfig", lambda: config)
    jagged = makeJaggedMask()

    silhouette = opaqueMask(cutout.makeSilhouette(maskImage(jagged)))

    assert (silhouette == jagged.astype(bool)).all()
