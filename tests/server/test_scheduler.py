"""server.scheduler: 서버가 켜지면 주기 작업이 돌고 꺼지면 멈춘다. 실제 수집·C 호출은 가짜로 바꾼다."""

import sqlite3
import threading

import pytest
from fastapi.testclient import TestClient

from server import api, db, scheduler


@pytest.fixture
def fakeJobs(monkeypatch):
    """두 작업을 가짜로 바꾸고, 수집 작업이 불리면 켜지는 Event를 돌려준다."""
    collected = threading.Event()
    monkeypatch.setattr(scheduler, "collectAndAnalyze", collected.set)
    monkeypatch.setattr(scheduler, "generateAll", lambda: None)
    yield collected
    scheduler.stopJobs()


def test_server_starts_and_stops_jobs(fakeJobs):
    assert not scheduler.isRunning()
    with TestClient(api.app) as client:
        assert scheduler.isRunning()
        assert client.get("/health").status_code == 200
        # 수집은 30분을 기다리지 않고 켜지자마자 한 번 돈다.
        assert fakeJobs.wait(timeout=5)
    assert not scheduler.isRunning()


def test_each_job_runs_one_at_a_time(fakeJobs):
    scheduler.startJobs()
    jobs = scheduler._scheduler.get_jobs()
    assert len(jobs) == 2
    assert all(job.max_instances == 1 for job in jobs)


@pytest.fixture
def tempDb(tmp_path, monkeypatch):
    """작업이 여는 DB를 임시 파일로 바꾸고, 앞 테스트가 남긴 멈춤 신호를 새로 만든다."""
    connect = db.connect
    monkeypatch.setattr(db, "connect", lambda: connect(tmp_path / "news.db"))
    monkeypatch.setattr(scheduler, "_stopping", threading.Event())


def test_generate_all_until_nothing_left(tempDb, monkeypatch):
    results = iter(["a", "b", None, "never"])
    monkeypatch.setattr(scheduler, "generateNext", lambda connection: next(results))
    scheduler.generateAll()
    assert next(results) == "never"


def test_generate_all_stops_when_server_stops(tempDb, monkeypatch):
    calls = []

    def fakeGenerateNext(connection):
        calls.append(1)
        scheduler.stopJobs()  # 한 건을 처리하는 동안 서버가 꺼짐
        return "a"

    monkeypatch.setattr(scheduler, "generateNext", fakeGenerateNext)
    scheduler.generateAll()
    assert calls == [1]


def test_db_is_ready_before_jobs_start(tempDb, tmp_path, monkeypatch):
    tables = []

    def checkTables():
        connection = sqlite3.connect(tmp_path / "news.db")
        tables.extend(row[0] for row in connection.execute("SELECT name FROM sqlite_master"))
        connection.close()

    monkeypatch.setattr(scheduler, "startJobs", checkTables)
    monkeypatch.setattr(scheduler, "stopJobs", lambda: None)
    with TestClient(api.app) as client:
        assert client.get("/health").status_code == 200
    assert "articles" in tables


def test_old_articles_are_deleted_before_collect(tempDb, monkeypatch):
    calls = []
    monkeypatch.setattr(scheduler, "deleteOldArticles", lambda connection: calls.append("delete"))
    monkeypatch.setattr(scheduler, "collectOnce", lambda connection: calls.append("collect"))
    monkeypatch.setattr(scheduler, "analyzePending", lambda connection: calls.append("analyze"))
    scheduler.collectAndAnalyze()
    assert calls == ["delete", "collect", "analyze"]


@pytest.mark.parametrize("stopDuringCollect", [False, True])
def test_analyze_skipped_when_server_stops_during_collect(tempDb, monkeypatch, stopDuringCollect):
    analyzed = []

    def fakeCollect(connection):
        if stopDuringCollect:
            scheduler.stopJobs()

    monkeypatch.setattr(scheduler, "collectOnce", fakeCollect)
    monkeypatch.setattr(scheduler, "analyzePending", analyzed.append)
    scheduler.collectAndAnalyze()
    assert len(analyzed) == (0 if stopDuringCollect else 1)
