"""server.selector: /next 후보 조건과 순서."""

import struct
import zlib
from datetime import datetime, timedelta

import pytest
from PIL import Image

from server import db, selector
from server.db import KST, toDbTime
from server.selector import pickNext
from server.services import image_jobs
from shared.schemas import FRAME_COUNT, FRAME_SIZE_PX

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=KST)


def ago(**delta) -> str:
    return toDbTime(NOW - timedelta(**delta))


@pytest.fixture
def connection(tmp_path, monkeypatch):
    # 후보 조건과 순서만 보는 시험은 프레임 파일 없이 한다. 프레임 확인은 아래에서 따로 본다.
    monkeypatch.setattr(selector, "hasFrames", lambda meta: True)
    return db.connect(tmp_path / "news.db")


def addArticle(connection, articleId: str, **values) -> None:
    row = {
        "id": articleId,
        "url": f"https://example.com/{articleId}",
        "title": "제목",
        "collected_at": ago(hours=1),
        "status": "ready",
        "category": "society",
        "object_en": "snow",
        "importance": 3,
        "frame_dir": f"generated/frames/{articleId}",
        **values,
    }
    columns = ", ".join(row)
    marks = ", ".join("?" * len(row))
    with connection:
        connection.execute(f"INSERT INTO articles ({columns}) VALUES ({marks})", list(row.values()))


def addView(connection, articleId: str, shownCount=0, lastShownAt=None, openedAt=None) -> None:
    with connection:
        connection.execute(
            "INSERT INTO article_views VALUES (?, ?, ?, ?)",
            (articleId, shownCount, lastShownAt, openedAt),
        )


def test_returns_next_item(connection):
    addArticle(connection, "06a87cd6e52b2d42", object_candidates='["road"]')
    item = pickNext(connection, NOW)
    assert item.id == "06a87cd6e52b2d42"
    assert item.frames_url == "/frames/06a87cd6e52b2d42/"
    assert item.object_candidates == ["road"]


def test_published_after_collected_is_unknown(connection):
    addArticle(connection, "0000000000000001", published_at=ago(hours=-8))
    addArticle(connection, "0000000000000002", published_at=ago(hours=1))
    assert pickNext(connection, NOW).id == "0000000000000002"
    # 저장된 미래 시각이 지난 뒤에도 믿지 않는다
    assert pickNext(connection, NOW + timedelta(hours=9)).id == "0000000000000002"
    addView(connection, "0000000000000002", openedAt=ago(hours=0))
    assert pickNext(connection, NOW).published_at is None


def test_wrong_future_times_do_not_change_order(connection):
    addArticle(connection, "0000000000000001", published_at=ago(hours=-8))
    addArticle(connection, "0000000000000002", published_at=ago(hours=-10))
    first = pickNext(connection, NOW).id
    # 응답에서는 둘 다 null이니, 잘못된 값을 서로 바꿔도 고르는 기사는 같아야 한다
    with connection:
        connection.execute(
            "UPDATE articles SET published_at = CASE id WHEN '0000000000000001' THEN ? ELSE ? END",
            (ago(hours=-10), ago(hours=-8)),
        )
    assert pickNext(connection, NOW).id == first


def test_no_candidate_returns_none(connection):
    addArticle(connection, "0000000000000001", status="analyzed")
    addArticle(connection, "0000000000000002", status="hidden")
    addArticle(connection, "0000000000000003", collected_at=ago(hours=25))
    assert pickNext(connection, NOW) is None


def test_opened_article_is_excluded(connection):
    addArticle(connection, "0000000000000001")
    addView(connection, "0000000000000001", openedAt=ago(days=1))
    assert pickNext(connection, NOW) is None


def test_shown_cooldown_and_max(connection):
    addArticle(connection, "0000000000000001")
    addView(connection, "0000000000000001", shownCount=1, lastShownAt=ago(minutes=59))
    assert pickNext(connection, NOW) is None
    assert pickNext(connection, NOW + timedelta(minutes=1)).id == "0000000000000001"

    addArticle(connection, "0000000000000002")
    addView(connection, "0000000000000002", shownCount=3, lastShownAt=ago(days=1))
    with connection:
        connection.execute("DELETE FROM article_views WHERE id = '0000000000000001'")
        connection.execute("DELETE FROM articles WHERE id = '0000000000000001'")
    assert pickNext(connection, NOW) is None


@pytest.mark.parametrize(
    ("winner", "loser"),
    [
        ({"importance": 3}, {"importance": 5, "shown": True}),
        ({"importance": 5}, {"importance": 4}),
        ({"trend_rank": 1}, {"trend_rank": 2}),
        ({"trend_rank": 9}, {"trend_rank": None}),
        ({"published_at": ago(hours=1)}, {"published_at": ago(hours=2)}),
        ({"published_at": ago(hours=9)}, {"published_at": None}),
    ],
)
def test_order(connection, winner, loser):
    for articleId, values in (("0000000000000001", loser), ("0000000000000002", winner)):
        values = dict(values)
        shown = values.pop("shown", False)
        addArticle(connection, articleId, **values)
        if shown:
            addView(connection, articleId, shownCount=1, lastShownAt=ago(hours=2))
    assert pickNext(connection, NOW).id == "0000000000000002"


def test_avoids_last_shown_category_within_same_importance(connection):
    addArticle(connection, "0000000000000001", category="life", trend_rank=1)
    addArticle(connection, "0000000000000002", category="tech", trend_rank=2)
    assert pickNext(connection, NOW).id == "0000000000000001"

    # 직전에 띄운 기사(쿨다운이라 후보는 아님)가 life면 같은 묶음의 tech가 먼저
    addArticle(connection, "0000000000000003", category="life")
    addView(connection, "0000000000000003", shownCount=1, lastShownAt=ago(minutes=5))
    assert pickNext(connection, NOW).id == "0000000000000002"


def test_category_does_not_beat_importance_or_same_category_order(connection):
    addArticle(connection, "0000000000000001", category="life", importance=5, trend_rank=2)
    addArticle(connection, "0000000000000002", category="life", importance=5, trend_rank=1)
    addArticle(connection, "0000000000000003", category="tech", importance=4)
    addArticle(connection, "0000000000000004", category="life")
    addView(connection, "0000000000000004", shownCount=1, lastShownAt=ago(minutes=5))
    assert pickNext(connection, NOW).id == "0000000000000002"


def test_opened_only_record_does_not_set_last_category(connection):
    addArticle(connection, "0000000000000001", category="life", trend_rank=1)
    addArticle(connection, "0000000000000002", category="tech", trend_rank=2)
    # 띄운 기록 없이 opened만 있는 life 기사는 직전 카테고리로 치지 않는다
    addArticle(connection, "0000000000000003", category="life")
    addView(connection, "0000000000000003", openedAt=ago(minutes=5))
    assert pickNext(connection, NOW).id == "0000000000000001"


def pngWith(pixelData: bytes, interlace: int = 0) -> bytes:
    """청크 CRC는 맞아 verify()를 통과하고, 픽셀 데이터만 원하는 값인 256x256 RGBA PNG."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    header = struct.pack(">IIBBBBB", FRAME_SIZE_PX, FRAME_SIZE_PX, 8, 6, 0, 0, interlace)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", pixelData)
        + chunk(b"IEND", b"")
    )


@pytest.mark.parametrize(
    "values",
    [
        {"frame_dir": None},
        {"frame_dir": ""},
        {"frame_dir": "generated/frames/../secret"},
        {"category": None},
        {"object_candidates": "not json"},
    ],
    ids=["null_dir", "empty_dir", "outside_dir", "null_category", "bad_json"],
)
def test_skips_invalid_row(connection, values):
    addArticle(connection, f"{1:016x}", importance=5, **values)
    assert pickNext(connection, NOW) is None
    addArticle(connection, f"{2:016x}", importance=3)
    assert pickNext(connection, NOW).id == f"{2:016x}"


# RGBA 한 줄은 필터 1바이트 + 픽셀 4바이트씩. Adam7은 7번에 나눠 (줄 수, 줄당 픽셀 수)로 저장한다.
PLAIN_SIZE = FRAME_SIZE_PX * (1 + FRAME_SIZE_PX * 4)
ADAM7_ROWS = ((32, 32), (32, 32), (32, 64), (64, 64), (64, 128), (128, 128), (128, 256))
ADAM7_SIZE = sum(rows * (1 + columns * 4) for rows, columns in ADAM7_ROWS)


@pytest.mark.parametrize(("size", "interlace"), [(PLAIN_SIZE, 0), (ADAM7_SIZE, 1)])
def test_frame_needs_all_pixel_rows(tmp_path, size, interlace):
    path = tmp_path / "frame_00.png"
    path.write_bytes(pngWith(zlib.compress(bytes(size)), interlace))
    assert image_jobs.isPlayableFrame(path)
    path.write_bytes(pngWith(zlib.compress(bytes(size - 1)), interlace))
    assert not image_jobs.isPlayableFrame(path)


@pytest.mark.parametrize(
    "broken",
    [
        b"broken",
        pngWith(b"not zlib"),
        pngWith(zlib.compress(bytes(1025 * 100))),
        # 줄은 모두 풀리지만 압축 끝의 체크섬 4바이트가 없다
        pngWith(zlib.compress(bytes(PLAIN_SIZE))[:-4]),
    ],
    ids=["not_png", "bad_pixels", "short_rows", "cut_stream_end"],
)
def test_skips_article_without_whole_frames(connection, tmp_path, monkeypatch, broken):
    monkeypatch.setattr(selector, "hasFrames", image_jobs.hasFrames)
    monkeypatch.setattr(image_jobs, "FRAMES_DIR", tmp_path)
    for n, importance in ((1, 5), (2, 4), (3, 3)):
        addArticle(connection, f"{n:016x}", importance=importance)
    # 1번은 폴더가 없고, 2번은 한 장이 깨졌고, 3번만 온전하다
    for n in (2, 3):
        folder = tmp_path / f"{n:016x}"
        folder.mkdir()
        for i in range(FRAME_COUNT):
            Image.new("RGBA", (FRAME_SIZE_PX, FRAME_SIZE_PX)).save(folder / f"frame_{i:02d}.png")
    (tmp_path / f"{2:016x}" / "frame_05.png").write_bytes(broken)
    assert pickNext(connection, NOW).id == f"{3:016x}"

    (tmp_path / f"{3:016x}" / "frame_00.png").unlink()
    assert pickNext(connection, NOW) is None
