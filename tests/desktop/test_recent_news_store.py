"""최근 뉴스 기록의 로컬 저장, 정렬 및 복구 동작을 확인한다."""

import json
from datetime import UTC, datetime, timedelta, timezone, tzinfo
from pathlib import Path

import pytest
from PySide6.QtCore import QLockFile

from desktop.feed import recent_news
from desktop.feed.recent_news import RECENT_NEWS_PATH, RecentNewsEntry, RecentNewsStore
from desktop.settings.settings_store import CONFIG_PATH
from shared.schemas import NextItem

_FIRST_SHOWN_AT = datetime(2026, 12, 7, 9, tzinfo=UTC)


def _article(index: int, *, title: str = "테스트 뉴스", source: str | None = None) -> NextItem:
    return NextItem(
        id=f"{index:016x}",
        category="etc",
        title=title,
        source=source,
        url=f"https://example.com/{index}",
        frames_url="/frames/example/",
    )


def _row(index: int, shownAt: datetime = _FIRST_SHOWN_AT) -> dict[str, object]:
    article = _article(index)
    return {
        "id": article.id,
        "title": article.title,
        "source": article.source,
        "url": article.url,
        "shown_at": shownAt.isoformat(),
    }


def test_recent_news_file_is_next_to_settings():
    assert CONFIG_PATH.with_name("recent_news.json") == RECENT_NEWS_PATH


def test_history_survives_a_new_store_and_clear(tmp_path: Path):
    historyPath = tmp_path / "recent_news.json"
    settingsPath = tmp_path / "config.json"
    settingsPath.write_text("기존 설정", encoding="utf-8")
    store = RecentNewsStore(historyPath)
    assert store.loadEntries() == ()
    assert not historyPath.exists()

    article = _article(1, title="새 기사", source="언론사")
    localTime = _FIRST_SHOWN_AT.astimezone(timezone(timedelta(hours=9)))
    store.recordArticle(article, shownAt=localTime)

    restartedStore = RecentNewsStore(historyPath)
    assert restartedStore.loadEntries() == (
        RecentNewsEntry(article.id, article.title, article.source, article.url, _FIRST_SHOWN_AT),
    )
    payload = json.loads(historyPath.read_text(encoding="utf-8"))
    assert payload == [
        {
            "id": article.id,
            "title": article.title,
            "source": article.source,
            "url": article.url,
            "shown_at": "2026-12-07T09:00:00+00:00",
        }
    ]

    restartedStore.clearEntries()
    assert RecentNewsStore(historyPath).loadEntries() == ()
    assert settingsPath.read_text(encoding="utf-8") == "기존 설정"


def test_records_only_thirty_newest_and_refreshes_the_same_article(tmp_path: Path):
    historyPath = tmp_path / "data" / "recent_news.json"
    store = RecentNewsStore(historyPath)
    for index in range(35):
        store.recordArticle(_article(index), shownAt=_FIRST_SHOWN_AT + timedelta(minutes=index))

    entries = store.loadEntries()
    assert [entry.id for entry in entries] == [_article(index).id for index in range(34, 4, -1)]

    previous = _article(5, title="업데이트한 제목", source="새 언론사")
    article = previous.model_copy(update={"url": "https://example.com/updated"})
    shownAt = _FIRST_SHOWN_AT - timedelta(hours=1)
    store.recordArticle(article, shownAt=shownAt)
    entries = RecentNewsStore(historyPath).loadEntries()
    assert entries[0] == RecentNewsEntry(
        article.id, article.title, article.source, article.url, shownAt
    )
    assert [entry.id for entry in entries[1:]] == [_article(index).id for index in range(34, 5, -1)]

    newest = _article(35)
    store.recordArticle(newest, shownAt=shownAt - timedelta(minutes=1))
    assert RecentNewsStore(historyPath).loadEntries() == (
        RecentNewsEntry(
            newest.id, newest.title, newest.source, newest.url, shownAt - timedelta(minutes=1)
        ),
        *entries[:29],
    )


def test_record_defaults_to_a_timezone_aware_current_time(tmp_path: Path):
    store = RecentNewsStore(tmp_path / "recent_news.json")
    before = datetime.now(UTC)
    store.recordArticle(_article(1))
    (entry,) = store.loadEntries()
    assert before <= entry.shown_at <= datetime.now(UTC)
    assert entry.shown_at.tzinfo is UTC


def test_read_keeps_valid_rows_and_uses_first_saved_duplicate(tmp_path: Path):
    historyPath = tmp_path / "recent_news.json"
    newerTime = _FIRST_SHOWN_AT + timedelta(hours=1)
    rows = [
        "느닷없는 문자열",
        _row(2) | {"id": 2},
        _row(2) | {"title": None},
        _row(2) | {"source": False},
        _row(2) | {"url": None},
        _row(2) | {"shown_at": "2026-12-07T09:00:00"},
        _row(2) | {"shown_at": "잘못된 시각"},
        _row(2) | {"shown_at": "0001-01-01T00:00:00+14:00"},
        _row(1) | {"title": "가장 최근 항목"},
        _row(3, newerTime - timedelta(minutes=30)),
        _row(1, newerTime) | {"title": "예전에 추가한 중복 항목"},
    ]
    historyPath.write_text(json.dumps(rows), encoding="utf-8")

    entries = RecentNewsStore(historyPath).loadEntries()
    assert [entry.id for entry in entries] == [_article(1).id, _article(3).id]
    assert entries[0].title == "가장 최근 항목"
    assert entries[0].shown_at == _FIRST_SHOWN_AT


@pytest.mark.parametrize("errorType", (OSError, ValueError, OverflowError))
def test_unrenderable_local_times_are_skipped_without_preventing_clear(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, errorType: type[Exception]
):
    class LocalTimestamp(datetime):
        def astimezone(self, tz: tzinfo | None = None) -> datetime:
            if tz is None and self.year in (1969, 9999):
                raise errorType("현지 시각 변환 실패")
            return super().astimezone(tz)

    monkeypatch.setattr(recent_news, "datetime", LocalTimestamp)
    historyPath = tmp_path / "recent_news.json"
    historyPath.write_text(
        json.dumps(
            [
                _row(1) | {"shown_at": "1969-12-31T23:59:59+00:00"},
                _row(2),
                _row(3) | {"shown_at": "9999-12-31T23:59:59+00:00"},
                _row(4),
            ]
        ),
        encoding="utf-8",
    )
    store = RecentNewsStore(historyPath)
    assert [entry.id for entry in store.loadEntries()] == [_article(2).id, _article(4).id]
    store.clearEntries()
    assert RecentNewsStore(historyPath).loadEntries() == ()


@pytest.mark.parametrize("payload", (b"{", b"{}", b"\xff"))
def test_unreadable_json_can_be_replaced_with_a_new_record(tmp_path: Path, payload: bytes):
    historyPath = tmp_path / "recent_news.json"
    historyPath.write_bytes(payload)
    store = RecentNewsStore(historyPath)
    assert store.loadEntries() == ()

    article = _article(1)
    store.recordArticle(article, shownAt=_FIRST_SHOWN_AT)
    assert [entry.id for entry in store.loadEntries()] == [article.id]


def test_replace_failure_preserves_previous_record_and_removes_temporary_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    historyPath = tmp_path / "recent_news.json"
    store = RecentNewsStore(historyPath)
    store.recordArticle(_article(1), shownAt=_FIRST_SHOWN_AT)
    previous = historyPath.read_bytes()

    def failReplace(self: Path, target: Path) -> None:
        assert target == historyPath
        raise OSError("교체 실패")

    monkeypatch.setattr(Path, "replace", failReplace)
    with pytest.raises(OSError, match="교체 실패"):
        store.recordArticle(_article(2), shownAt=_FIRST_SHOWN_AT)
    with pytest.raises(OSError, match="교체 실패"):
        store.clearEntries()

    assert historyPath.read_bytes() == previous
    assert list(tmp_path.iterdir()) == [historyPath]


def test_record_does_not_overwrite_an_unreadable_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    historyPath = tmp_path / "recent_news.json"
    store = RecentNewsStore(historyPath)
    store.recordArticle(_article(1), shownAt=_FIRST_SHOWN_AT)
    openPath = Path.open

    def failRead(self: Path, *args, **kwargs):
        if self == historyPath:
            raise PermissionError("읽을 수 없음")
        return openPath(self, *args, **kwargs)

    with monkeypatch.context() as scopedPatch:
        scopedPatch.setattr(Path, "open", failRead)
        assert store.loadEntries() == ()
        with pytest.raises(PermissionError, match="읽을 수 없음"):
            store.recordArticle(_article(2), shownAt=_FIRST_SHOWN_AT)

    assert [entry.id for entry in store.loadEntries()] == [_article(1).id]
    assert list(tmp_path.iterdir()) == [historyPath]


def test_competing_writer_cannot_overwrite_history(tmp_path: Path):
    historyPath = tmp_path / "recent_news.json"
    store = RecentNewsStore(historyPath)
    store.recordArticle(_article(1), shownAt=_FIRST_SHOWN_AT)
    lock = QLockFile(str(historyPath.with_name(f"{historyPath.name}.lock")))
    assert lock.tryLock(0)
    try:
        with pytest.raises(OSError, match="잠그지 못했습니다"):
            RecentNewsStore(historyPath).recordArticle(_article(2), shownAt=_FIRST_SHOWN_AT)
    finally:
        lock.unlock()
    assert [entry.id for entry in store.loadEntries()] == [_article(1).id]
