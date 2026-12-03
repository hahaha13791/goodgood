"""server.services.image_jobs: analyzed 기사 한 건을 골라 generate()를 부르고 결과를 저장한다.

generate는 가짜로 바꾸고, 프레임 폴더는 임시 폴더를 쓴다.
"""

from datetime import datetime, timedelta

import pytest
from PIL import Image

from server import db
from server.config import FRESH_HOURS, GENERATE_MAX_ATTEMPTS
from server.selector import pickNext
from server.services import image_jobs
from shared.schemas import FRAME_SIZE_PX, FrameMeta, PipelineInput

NOW = datetime(2026, 12, 2, 10, 0, tzinfo=db.KST)
FRESH = db.toDbTime(NOW - timedelta(hours=1))
STALE = db.toDbTime(NOW - timedelta(hours=FRESH_HOURS + 1))
TOP_ID = f"{1:016x}"  # analyzed 중 중요도가 가장 높고 24시간 안에 모은 기사


@pytest.fixture
def connection(tmp_path):
    connection = db.connect(tmp_path / "news.db")
    with connection:
        for n, (status, importance, collectedAt) in enumerate(
            [
                ("analyzed", 3, FRESH),
                ("analyzed", 5, FRESH),
                ("hidden", 5, FRESH),
                ("analyzed", 5, STALE),
            ]
        ):
            connection.execute(
                "INSERT INTO articles (id, url, title, collected_at, status, category, object_en,"
                " object_candidates, importance, image_url) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    f"{n:016x}",
                    f"https://news.example.com/{n}",
                    f"기사 {n}",
                    collectedAt,
                    status,
                    "society",
                    "snowman",
                    '["snow"]',
                    importance,
                    "shared/mock/photos/snowman.jpg",
                ),
            )
    return connection


@pytest.fixture
def framesDir(tmp_path, monkeypatch):
    monkeypatch.setattr(image_jobs, "FRAMES_DIR", tmp_path / "frames")
    return tmp_path / "frames"


def fakeGenerate(
    framesDir,
    frameCount: int = 6,
    resultId: str | None = None,
    size: int = FRAME_SIZE_PX,
    broken: bool = False,
    mode: str = "RGBA",
):
    """frame_00.png부터 frameCount장을 만들고 FrameMeta를 돌려주는 가짜 generate."""

    def fake(pipelineInput: PipelineInput) -> FrameMeta:
        fake.sent.append(pipelineInput)
        folder = framesDir / pipelineInput.id
        folder.mkdir(parents=True, exist_ok=True)
        for i in range(frameCount):
            path = folder / f"frame_{i:02d}.png"
            Image.new(mode, (size, size)).save(path)
            if broken:
                path.write_bytes(path.read_bytes()[:40])  # 중간에 잘린 PNG
        return FrameMeta(
            id=resultId or pipelineInput.id,
            category=pipelineInput.category,
            frame_dir=f"generated/frames/{pipelineInput.id}",
        )

    fake.sent = []
    return fake


def brokenGenerate(framesDir):
    """예외를 내는 가짜 generate."""

    def broken(pipelineInput: PipelineInput) -> FrameMeta:
        raise RuntimeError("C 오류")

    return broken


def article(connection, articleId: str = TOP_ID) -> dict:
    return dict(connection.execute("SELECT * FROM articles WHERE id = ?", (articleId,)).fetchone())


def test_generated_at_is_after_generate(connection, framesDir, monkeypatch):
    finishedAt = NOW + timedelta(seconds=60)
    fake = fakeGenerate(framesDir)

    class Clock(datetime):
        """generate()를 부르기 전에는 NOW, 부른 뒤에는 finishedAt인 시계."""

        @classmethod
        def now(cls, tz=None):
            return finishedAt if fake.sent else NOW

    monkeypatch.setattr(image_jobs, "datetime", Clock)
    monkeypatch.setattr(image_jobs, "generate", fake)
    image_jobs.generateNext(connection)
    assert article(connection)["generated_at"] == db.toDbTime(finishedAt)


def test_picks_most_important_fresh_analyzed(connection, framesDir, monkeypatch):
    fake = fakeGenerate(framesDir)
    monkeypatch.setattr(image_jobs, "generate", fake)
    assert image_jobs.generateNext(connection, NOW) == TOP_ID
    assert len(fake.sent) == 1
    assert isinstance(fake.sent[0], PipelineInput)
    assert fake.sent[0].id == TOP_ID
    assert fake.sent[0].object_candidates == ["snow"]
    assert fake.sent[0].image_url == "shared/mock/photos/snowman.jpg"


def test_six_frames_make_article_ready_for_next(connection, framesDir, monkeypatch):
    monkeypatch.setattr(image_jobs, "generate", fakeGenerate(framesDir))
    assert pickNext(connection, NOW) is None
    image_jobs.generateNext(connection, NOW)
    saved = article(connection)
    assert saved["status"] == "ready"
    assert saved["frame_dir"] == f"generated/frames/{TOP_ID}"
    assert pickNext(connection, NOW).frames_url == f"/frames/{TOP_ID}/"


@pytest.mark.parametrize(
    "makeFake",
    [
        lambda framesDir: fakeGenerate(framesDir, frameCount=5),
        lambda framesDir: fakeGenerate(framesDir, resultId=f"{0:016x}"),
        lambda framesDir: fakeGenerate(framesDir, size=128),
        lambda framesDir: fakeGenerate(framesDir, broken=True),
        lambda framesDir: fakeGenerate(framesDir, mode="RGB"),
        brokenGenerate,
    ],
    ids=["missing_frame", "other_id", "wrong_size", "broken_png", "no_alpha", "exception"],
)
def test_failure_is_retried_then_failed(connection, framesDir, monkeypatch, makeFake):
    monkeypatch.setattr(image_jobs, "generate", makeFake(framesDir))
    for attempt in range(1, GENERATE_MAX_ATTEMPTS):
        assert image_jobs.generateNext(connection, NOW) == TOP_ID
        assert article(connection)["generate_attempts"] == attempt
        assert article(connection)["status"] == "analyzed"
    image_jobs.generateNext(connection, NOW)
    assert article(connection)["generate_attempts"] == GENERATE_MAX_ATTEMPTS
    assert article(connection)["status"] == "failed"
    assert article(connection)["frame_dir"] is None
    assert pickNext(connection, NOW) is None


def test_crash_during_generate_is_counted(connection, framesDir, monkeypatch, tmp_path):
    """프로세스가 죽은 것처럼 except Exception도 지나가는 예외를 내고, 새 연결로 확인한다."""

    def crash(pipelineInput: PipelineInput) -> FrameMeta:
        raise SystemExit

    monkeypatch.setattr(image_jobs, "generate", crash)
    for attempt in range(1, GENERATE_MAX_ATTEMPTS + 1):
        with pytest.raises(SystemExit):
            image_jobs.generateNext(connection, NOW)
        connection.close()
        connection = db.connect(tmp_path / "news.db")
        assert article(connection)["generate_attempts"] == attempt
    assert article(connection)["status"] == "failed"
    fake = fakeGenerate(framesDir)
    monkeypatch.setattr(image_jobs, "generate", fake)
    image_jobs.generateNext(connection, NOW)
    assert fake.sent[0].id != TOP_ID  # 다음 기사로 넘어간다


def test_success_on_last_attempt_is_ready(connection, framesDir, monkeypatch):
    with connection:
        connection.execute(
            "UPDATE articles SET generate_attempts = ? WHERE id = ?",
            (GENERATE_MAX_ATTEMPTS - 1, TOP_ID),
        )
    monkeypatch.setattr(image_jobs, "generate", fakeGenerate(framesDir))
    image_jobs.generateNext(connection, NOW)
    saved = article(connection)
    assert (saved["status"], saved["generate_attempts"]) == ("ready", GENERATE_MAX_ATTEMPTS)
    assert pickNext(connection, NOW).id == TOP_ID


def test_bad_row_is_counted_and_does_not_raise(connection, framesDir, monkeypatch):
    with connection:
        connection.execute("UPDATE articles SET object_en = 'Not Valid!' WHERE id = ?", (TOP_ID,))
    monkeypatch.setattr(image_jobs, "generate", fakeGenerate(framesDir))
    assert image_jobs.generateNext(connection, NOW) == TOP_ID
    assert article(connection)["generate_attempts"] == 1


def test_nothing_to_generate(connection, monkeypatch):
    with connection:
        connection.execute("UPDATE articles SET status = 'ready'")

    def fail(pipelineInput):
        raise AssertionError("부르면 안 됨")

    monkeypatch.setattr(image_jobs, "generate", fail)
    assert image_jobs.generateNext(connection, NOW) is None


@pytest.mark.parametrize(
    ("transparency", "expected"),
    [(0, "ready"), (bytes([0, 255]), "ready"), (bytes([255, 255]), "analyzed")],
    ids=["index", "partly_transparent", "all_opaque"],
)
def test_palette_png_needs_real_transparency(
    connection, framesDir, monkeypatch, transparency, expected
):
    """팔레트 PNG는 투명도 표에 255가 아닌 값이 있어야 A가 알파 채널로 읽는다."""

    def paletteGenerate(pipelineInput: PipelineInput) -> FrameMeta:
        folder = framesDir / pipelineInput.id
        folder.mkdir(parents=True, exist_ok=True)
        for i in range(6):
            Image.new("P", (FRAME_SIZE_PX, FRAME_SIZE_PX)).save(
                folder / f"frame_{i:02d}.png", transparency=transparency
            )
        return FrameMeta(
            id=pipelineInput.id,
            category=pipelineInput.category,
            frame_dir=f"generated/frames/{pipelineInput.id}",
        )

    monkeypatch.setattr(image_jobs, "generate", paletteGenerate)
    image_jobs.generateNext(connection, NOW)
    assert article(connection)["status"] == expected
    assert (pickNext(connection, NOW) is not None) == (expected == "ready")
