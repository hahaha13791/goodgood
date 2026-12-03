"""SQLite 연결과 표 만들기.

표 세 개:
- articles      : 기사 한 건 (수집 내용, 분석 결과, 상태, 프레임 폴더)
- article_views : 앱에 몇 번 보여줬는지, 열어봤는지 (/events가 갱신)
- collect_runs  : 수집 한 번의 기록 (/health의 마지막 수집 시각)
"""

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from server.config import DB_PATH, SCHEMA_VERSION

KST = timezone(timedelta(hours=9))

# 시각 칸은 모두 이 모양 하나(KST, 초 단위)로만 저장한다. selector가 시각을 문자열로 비교하기 때문.
# 예: 2026-12-01T09:00:00+09:00. 다른 모양은 DB가 CHECK로 막는다.
TIME_GLOB = "[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]+09:00"


def toDbTime(value: datetime) -> str:
    """시각을 DB에 넣는 문자열로 바꾼다. 시간대가 없는 값은 어느 시각인지 몰라서 거부한다."""
    if value.tzinfo is None:
        raise ValueError(f"시간대가 없는 시각: {value!r}")
    return value.astimezone(KST).isoformat(timespec="seconds")


def timeColumn(column: str, notNull: bool = False) -> str:
    """시각 칸 정의 한 줄. NULL이면 CHECK를 그냥 통과한다."""
    nullPart = " NOT NULL" if notNull else ""
    return f"{column} TEXT{nullPart} CHECK ({column} GLOB '{TIME_GLOB}')"


# 상태 흐름: collected → analyzed | hidden → ready | failed
SCHEMA_SQL = f"""
CREATE TABLE IF NOT EXISTS articles (
    id TEXT PRIMARY KEY,
    url TEXT NOT NULL,
    title TEXT NOT NULL,
    source TEXT,
    summary TEXT NOT NULL DEFAULT '',
    {timeColumn("published_at")},
    {timeColumn("collected_at", notNull=True)},
    keyword TEXT,
    trend_rank INTEGER,
    image_url TEXT,
    status TEXT NOT NULL DEFAULT 'collected'
        CHECK (status IN ('collected', 'analyzed', 'hidden', 'ready', 'failed')),
    category TEXT,
    object_en TEXT NOT NULL DEFAULT '',
    object_type TEXT NOT NULL DEFAULT 'thing',
    object_candidates TEXT NOT NULL DEFAULT '[]',
    importance INTEGER,
    analyze_error TEXT,
    frame_dir TEXT,
    {timeColumn("generated_at")},
    generate_attempts INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_articles_status ON articles (status, importance);
CREATE INDEX IF NOT EXISTS idx_articles_collected ON articles (collected_at);

CREATE TABLE IF NOT EXISTS article_views (
    id TEXT PRIMARY KEY REFERENCES articles (id),
    shown_count INTEGER NOT NULL DEFAULT 0,
    {timeColumn("last_shown_at")},
    {timeColumn("opened_at")}
);

CREATE TABLE IF NOT EXISTS collect_runs (
    run_id INTEGER PRIMARY KEY,
    {timeColumn("started_at", notNull=True)},
    {timeColumn("finished_at")},
    ok INTEGER NOT NULL DEFAULT 0,
    fetched INTEGER NOT NULL DEFAULT 0,
    inserted INTEGER NOT NULL DEFAULT 0,
    error TEXT
);
"""


def connect(dbPath: Path = DB_PATH) -> sqlite3.Connection:
    """DB에 연결하고 표가 없으면 만든다.

    주의: 연결 하나를 두 곳에서 동시에 쓰지 않는다. 스케줄러 작업과 API 요청은 각자 connect한다.
    """
    dbPath.parent.mkdir(parents=True, exist_ok=True)
    # FastAPI는 의존성과 엔드포인트를 다른 스레드에서 부를 수 있다. 차례로만 쓰므로 스레드 검사를 끈다.
    connection = sqlite3.connect(dbPath, check_same_thread=False)
    connection.row_factory = sqlite3.Row
    try:
        # 주의: journal_mode는 파일을 바꾸므로 버전 확인 뒤에 둔다. 먼저 하면 거절할 DB도 바뀌고,
        # 다른 연결이 쓰는 중이면 해결 방법 대신 database is locked가 난다.
        initDb(connection)
        # WAL: 워커가 쓰는 동안에도 API가 읽을 수 있게 한다.
        connection.execute("PRAGMA journal_mode = WAL")
        connection.execute("PRAGMA foreign_keys = ON")
    except Exception:
        # 열어 둔 채로 두면 Windows에서 안내대로 DB 파일을 옮기거나 지울 수 없다.
        connection.close()
        raise
    return connection


def initDb(connection: sqlite3.Connection) -> None:
    """표를 만든다. 이미 있으면 그대로 둔다. DB 버전이 코드와 다르면 고치지 않고 멈춘다."""
    # 주의: 두 값을 한 문장으로 읽는다. 따로 읽으면 그 사이 다른 연결이 표를 만들었을 때 옛 DB로 잘못 본다.
    version, hasArticles = connection.execute(
        "SELECT user_version, EXISTS (SELECT 1 FROM sqlite_master WHERE name = 'articles')"
        " FROM pragma_user_version"
    ).fetchone()
    if version == SCHEMA_VERSION:
        # 이미 만든 DB에는 쓰지 않는다. 쓰면 다른 작업이 저장하는 동안 읽기 요청까지 잠금을 기다린다.
        return
    if version > SCHEMA_VERSION:
        raise RuntimeError(f"DB 버전 {version}이 코드 버전 {SCHEMA_VERSION}보다 새로움")
    # 버전 0은 새 파일의 기본값이라 표가 있을 때만 옛 DB로 본다.
    if version < SCHEMA_VERSION and (version > 0 or hasArticles):
        # CREATE TABLE IF NOT EXISTS는 있는 표에 칸을 더하지 않아서, 버전만 올리면 나중에 SQL이 깨진다.
        dbPath = connection.execute("PRAGMA database_list").fetchone()["file"]
        raise RuntimeError(
            f"DB 버전 {version}이 코드 버전 {SCHEMA_VERSION}보다 낮음: {dbPath}"
            " (서버를 끄고 이 파일을 다른 곳으로 옮기거나 지운 뒤 다시 켜면 새로 수집함)"
        )
    with connection:
        # 중간에 끊겨 표만 있고 버전이 0인 DB가 남지 않게 표와 버전을 한 트랜잭션으로 만든다.
        connection.executescript(
            f"BEGIN IMMEDIATE; {SCHEMA_SQL} PRAGMA user_version = {SCHEMA_VERSION}; COMMIT;"
        )
