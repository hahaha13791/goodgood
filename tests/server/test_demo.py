"""server.demo: 데모 묶음 내보내기 테스트."""

import json
from contextlib import closing
from datetime import datetime

import pytest

from server import db, demo
from server.selector import pickNext
from server.services import image_jobs
from shared.mock import MOCK_DIR

MOCK_FRAMES = MOCK_DIR / "frames"
SHARED_DIR = "generated/frames/06a87cd6e52b2d42"
OTHER_DIR = "generated/frames/0a735f62c66dbc2f"
COLLECTED = "2026-12-10T09:00:00+09:00"


@pytest.fixture
def connection(tmp_path, monkeypatch):
    monkeypatch.setattr(demo, "FRAMES_DIR", MOCK_FRAMES)
    monkeypatch.setattr(image_jobs, "FRAMES_DIR", MOCK_FRAMES)
    connection = db.connect(tmp_path / "news.db")
    rows = [
        # 두 기사가 같은 폴더를 쓴다 (C의 library 재사용과 같은 경우)
        ("ready", 5, SHARED_DIR),
        ("ready", 4, SHARED_DIR),
        ("ready", 3, OTHER_DIR),
        ("ready", 5, "generated/frames/ffffffffffffffff"),  # 프레임이 없음
        ("hidden", 5, None),
    ]
    with connection:
        for n, (status, importance, frameDir) in enumerate(rows):
            connection.execute(
                "INSERT INTO articles (id, url, title, collected_at, status, category,"
                " importance, frame_dir) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    f"{n:016x}",
                    f"https://news.example.com/{n}",
                    f"기사 {n}",
                    COLLECTED,
                    status,
                    "society",
                    importance,
                    frameDir,
                ),
            )
    return connection


def readArticles(demoDir):
    return json.loads((demoDir / "articles.json").read_text(encoding="utf-8"))


def test_export_keeps_only_playable_ready(connection, tmp_path):
    demoDir = tmp_path / "demo"
    assert demo.exportDemo(connection, demoDir) == 3
    articles = readArticles(demoDir)
    assert [a["id"] for a in articles] == [f"{n:016x}" for n in (0, 1, 2)]
    assert articles[0]["title"] == "기사 0"
    assert articles[0]["frame_dir"] == SHARED_DIR


def test_export_copies_frames_once_without_extra_files(connection, tmp_path):
    demoDir = tmp_path / "demo"
    demo.exportDemo(connection, demoDir)
    folders = sorted(p.name for p in (demoDir / "frames").iterdir())
    assert folders == ["06a87cd6e52b2d42", "0a735f62c66dbc2f"]
    copied = sorted(p.name for p in (demoDir / "frames" / "06a87cd6e52b2d42").iterdir())
    assert copied == [f"frame_{n:02d}.png" for n in range(6)]


def test_export_removes_old_frames(connection, tmp_path):
    demoDir = tmp_path / "demo"
    old = demoDir / "frames" / "old"
    old.mkdir(parents=True)
    demo.exportDemo(connection, demoDir)
    assert not old.exists()


def test_export_stops_at_limit(connection, tmp_path, monkeypatch):
    monkeypatch.setattr(demo, "DEMO_ARTICLE_LIMIT", 1)
    demoDir = tmp_path / "demo"
    assert demo.exportDemo(connection, demoDir) == 1
    assert [p.name for p in (demoDir / "frames").iterdir()] == ["06a87cd6e52b2d42"]


@pytest.fixture
def exported(connection, tmp_path, monkeypatch):
    """묶음을 내보내고, 불러올 때 프레임이 들어갈 빈 폴더를 FRAMES_DIR로 둔다."""
    demoDir = tmp_path / "demo"
    demo.exportDemo(connection, demoDir)
    framesDir = tmp_path / "frames"
    monkeypatch.setattr(demo, "FRAMES_DIR", framesDir)
    monkeypatch.setattr(image_jobs, "FRAMES_DIR", framesDir)
    return demoDir


def test_load_makes_articles_fresh_and_playable(exported, tmp_path):
    now = datetime(2026, 12, 20, 14, 0, tzinfo=db.KST)
    dbPath = tmp_path / "demo.db"
    assert demo.loadDemo(dbPath, exported, now) == 3
    with closing(db.connect(dbPath)) as loaded:
        collected = {row[0] for row in loaded.execute("SELECT collected_at FROM articles")}
        assert collected == {db.toDbTime(now)}
        # 내보낸 날짜와 상관없이 24시간 제한에 걸리지 않고 프레임도 찾는다
        assert pickNext(loaded, now).id == f"{0:016x}"


def test_load_starts_from_clean_db(exported, tmp_path):
    dbPath = tmp_path / "demo.db"
    demo.loadDemo(dbPath, exported)
    with closing(db.connect(dbPath)) as loaded, loaded:
        loaded.execute(
            "INSERT INTO article_views (id, opened_at) VALUES (?, ?)", (f"{0:016x}", COLLECTED)
        )
    demo.loadDemo(dbPath, exported)
    with closing(db.connect(dbPath)) as loaded:
        assert loaded.execute("SELECT COUNT(*) FROM article_views").fetchone()[0] == 0
        assert loaded.execute("SELECT COUNT(*) FROM articles").fetchone()[0] == 3


def test_load_ignores_unknown_columns(exported, tmp_path):
    path = exported / "articles.json"
    rows = json.loads(path.read_text(encoding="utf-8"))
    rows[0]["bad column; DROP TABLE articles"] = 1
    path.write_text(json.dumps(rows), encoding="utf-8")
    assert demo.loadDemo(tmp_path / "demo.db", exported) == 3


def test_export_writes_lf_newlines(connection, tmp_path):
    demoDir = tmp_path / "demo"
    demo.exportDemo(connection, demoDir)
    assert b"\r\n" not in (demoDir / "articles.json").read_bytes()


def test_load_keeps_normal_frames_and_points_to_demo_folder(exported, tmp_path):
    normal = tmp_path / "frames" / "06a87cd6e52b2d42" / "frame_00.png"
    normal.parent.mkdir(parents=True)
    normal.write_bytes(b"normal")
    dbPath = tmp_path / "demo.db"
    demo.loadDemo(dbPath, exported)
    assert normal.read_bytes() == b"normal"
    assert (tmp_path / "frames" / "demo" / "06a87cd6e52b2d42" / "frame_00.png").is_file()
    with closing(db.connect(dbPath)) as loaded:
        frameDir = loaded.execute("SELECT frame_dir FROM articles ORDER BY id").fetchone()[0]
    assert frameDir == "generated/frames/demo/06a87cd6e52b2d42"


def test_export_with_no_articles_keeps_old_bundle(connection, tmp_path):
    demoDir = tmp_path / "demo"
    demo.exportDemo(connection, demoDir)
    before = (demoDir / "articles.json").read_bytes()
    with connection:
        connection.execute("UPDATE articles SET status = 'hidden'")
    with pytest.raises(ValueError):
        demo.exportDemo(connection, demoDir)
    assert (demoDir / "articles.json").read_bytes() == before
    assert (demoDir / "frames" / "06a87cd6e52b2d42" / "frame_00.png").is_file()
    assert not (demoDir / ".new").exists()


def test_load_records_collect_time_for_health(exported, tmp_path):
    now = datetime(2026, 12, 20, 14, 0, tzinfo=db.KST)
    dbPath = tmp_path / "demo.db"
    demo.loadDemo(dbPath, exported, now)
    with closing(db.connect(dbPath)) as loaded:
        row = loaded.execute("SELECT MAX(finished_at) FROM collect_runs WHERE ok = 1").fetchone()
    assert row[0] == db.toDbTime(now)
