"""server.demo: 데모 묶음 내보내기 테스트."""

import json

import pytest

from server import db, demo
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
