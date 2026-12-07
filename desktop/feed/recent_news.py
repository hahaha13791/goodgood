"""최근 화면에 표시된 기사를 로컬에 저장한다."""

import json
import logging
import os
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

from PySide6.QtCore import QLockFile

from desktop.settings.settings_store import CONFIG_PATH
from shared.schemas import NextItem

RECENT_NEWS_PATH = CONFIG_PATH.with_name("recent_news.json")
_ENTRY_LIMIT = 30
_LOCK_TIMEOUT_MS = 100
_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class RecentNewsEntry:
    """최근 뉴스 메뉴에 필요한 기사 정보와 마지막 표시 시각."""

    id: str
    title: str
    source: str | None
    url: str
    shown_at: datetime


class RecentNewsStore:
    """최근 뉴스 파일에서 기록을 읽고 기사 ID마다 한 항목을 유지한다."""

    def __init__(self, path: Path = RECENT_NEWS_PATH) -> None:
        self._path = path

    def loadEntries(self) -> tuple[RecentNewsEntry, ...]:
        """저장된 기록을 최근순으로 읽고 읽을 수 없으면 빈 목록을 반환한다."""
        try:
            return self._readEntries()
        except OSError as error:
            _LOGGER.warning("최근 뉴스 기록을 읽지 못했습니다. %s", error)
            return ()

    def recordArticle(self, article: NextItem, *, shownAt: datetime | None = None) -> None:
        """방금 표시한 기사를 목록 맨 앞에 저장하고 저장 실패는 호출부에 알린다."""
        if shownAt is None:
            shownAt = datetime.now(UTC)
        if shownAt.utcoffset() is None:
            raise ValueError("최근 뉴스 표시 시각에는 시간대가 필요합니다.")
        entry = RecentNewsEntry(
            article.id, article.title, article.source, article.url, shownAt.astimezone(UTC)
        )
        with self._lockWrites():
            self._writeEntries(_latestEntries((entry, *self._readEntries())))

    def clearEntries(self) -> None:
        """최근 뉴스 기록을 비우고 저장 실패는 호출부에 알린다."""
        with self._lockWrites():
            self._writeEntries(())

    @contextmanager
    def _lockWrites(self) -> Iterator[None]:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        lock = QLockFile(str(self._path.with_name(f"{self._path.name}.lock")))
        if not lock.tryLock(_LOCK_TIMEOUT_MS):
            raise OSError("최근 뉴스 기록을 저장할 수 있도록 잠그지 못했습니다.")
        try:
            yield
        finally:
            lock.unlock()

    def _readEntries(self) -> tuple[RecentNewsEntry, ...]:
        try:
            with self._path.open(encoding="utf-8-sig") as historyFile:
                rows = json.load(historyFile)
        except FileNotFoundError:
            return ()
        except (ValueError, RecursionError) as error:
            _LOGGER.warning("최근 뉴스 기록의 형식이 잘못되었습니다. %s", error)
            return ()
        if not isinstance(rows, list):
            _LOGGER.warning("최근 뉴스 기록은 JSON 목록이어야 합니다.")
            return ()
        return _latestEntries(entry for row in rows if (entry := _parseEntry(row)) is not None)

    def _writeEntries(self, entries: tuple[RecentNewsEntry, ...]) -> None:
        values = [asdict(entry) | {"shown_at": entry.shown_at.isoformat()} for entry in entries]
        tempPath: Path | None = None
        try:
            with NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                errors="backslashreplace",
                newline="\n",
                dir=self._path.parent,
                prefix=f".{self._path.name}.",
                suffix=".tmp",
                delete=False,
            ) as tempFile:
                tempPath = Path(tempFile.name)
                json.dump(values, tempFile, ensure_ascii=False, indent=4)
                tempFile.write("\n")
                tempFile.flush()
                os.fsync(tempFile.fileno())
            # Windows에서는 임시 파일을 닫은 뒤 원본을 교체한다.
            tempPath.replace(self._path)
            tempPath = None
        finally:
            if tempPath is not None:
                try:
                    tempPath.unlink(missing_ok=True)
                except OSError as error:
                    _LOGGER.warning("최근 뉴스 임시 파일을 정리하지 못했습니다. %s", error)


def _parseEntry(row: object) -> RecentNewsEntry | None:
    if not isinstance(row, dict):
        return None
    articleId = row.get("id")
    title = row.get("title")
    source = row.get("source")
    url = row.get("url")
    shownAtText = row.get("shown_at")
    if (
        not isinstance(articleId, str)
        or not articleId
        or not isinstance(title, str)
        or (source is not None and not isinstance(source, str))
        or not isinstance(url, str)
        or not isinstance(shownAtText, str)
    ):
        return None
    try:
        shownAt = datetime.fromisoformat(shownAtText)
        if shownAt.tzinfo is None:
            return None
        shownAt = shownAt.astimezone(UTC)
        shownAt.astimezone()  # 목록에서 현지 시각으로 표시할 수 있는지 확인한다.
    except (OSError, ValueError, OverflowError):
        return None
    return RecentNewsEntry(articleId, title, source, url, shownAt)


def _latestEntries(entries: Iterable[RecentNewsEntry]) -> tuple[RecentNewsEntry, ...]:
    """저장 순서를 유지하고 같은 ID는 처음 한 번만 남긴다."""
    latest: dict[str, RecentNewsEntry] = {}
    for entry in entries:
        latest.setdefault(entry.id, entry)
        if len(latest) == _ENTRY_LIMIT:
            break
    return tuple(latest.values())
