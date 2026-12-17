"""오프라인 데모 묶음 내보내기와 불러오기.

발표장 네트워크가 불안정해도 시연할 수 있게, 지금 DB에서 그림까지 끝난 기사를 demo_data/로 내보낸다.
- demo_data/articles.json : articles 행 (DB 파일은 .gitignore의 *.db라 커밋되지 않아 JSON으로 둔다)
- demo_data/frames/       : 각 기사의 frame_dir 아래 프레임 6장 (generated/frames/와 같은 모양)

내보내기: python -m server.demo export
데모 실행(PowerShell): $env:DEMO = "1"; python -m server.api
"""

import argparse
import json
import logging
import shutil
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

from server import db
from server.config import DB_PATH, DEMO_ARTICLE_LIMIT, DEMO_DIR, DEMO_FRAMES_SUBDIR
from server.selector import toFrameMeta
from server.services.image_jobs import hasFrames
from shared.config import FRAMES_DIR
from shared.schemas.frames import FRAMES_PREFIX

logger = logging.getLogger(__name__)

# /next와 같은 순서로 고른다. 시연에서 먼저 나올 기사부터 담기 위해서다.
READY_SQL = """
SELECT * FROM articles
WHERE status = 'ready'
ORDER BY importance DESC, collected_at DESC
"""


def exportDemo(connection: sqlite3.Connection, demoDir: Path = DEMO_DIR) -> int:
    """ready이고 프레임이 온전한 기사를 demoDir로 내보낸다. 내보낸 기사 수를 돌려준다.

    내보낼 기사가 없으면 기존 묶음을 그대로 두고 ValueError를 낸다.
    """
    articles = []
    for row in connection.execute(READY_SQL):
        if len(articles) >= DEMO_ARTICLE_LIMIT:
            break
        try:
            meta = toFrameMeta(row)
        except ValueError:
            logger.warning("%s 값이 잘못되어 건너뜀", row["id"], exc_info=True)
            continue
        # 앱이 못 띄우는 기사를 담으면 데모에서 /next가 건너뛰기만 한다.
        if not hasFrames(meta):
            logger.warning("%s 프레임이 없거나 깨져 건너뜀: %s", row["id"], row["frame_dir"])
            continue
        articles.append((dict(row), meta))

    # 주의: 빈 묶음으로 덮으면 다음 데모 시작이 실패한다. 기존 묶음을 건드리기 전에 멈춘다.
    if not articles:
        raise ValueError("내보낼 기사가 없음 (ready이고 프레임이 온전한 기사 0건)")

    # 새 묶음을 옆 폴더에 다 만든 뒤 바꾼다. 중간에 실패해도 기존 묶음이 남는다.
    staging = demoDir / ".new"
    if staging.exists():
        shutil.rmtree(staging)
    framesOut = staging / "frames"
    for _, meta in articles:
        subPath = meta.frame_dir.removeprefix(FRAMES_PREFIX)
        target = framesOut / subPath
        # 주의: library/... 폴더는 여러 기사가 같이 쓴다. 한 번만 복사한다.
        if target.exists():
            continue
        target.mkdir(parents=True)
        # 폴더의 다른 파일(meta.json, 디버그 그림)은 서버·앱이 쓰지 않아서 프레임만 담는다.
        for name in meta.frameNames():
            shutil.copy2(FRAMES_DIR / subPath / name, target / name)

    rows = [row for row, _ in articles]
    (staging / "articles.json").write_text(
        json.dumps(rows, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        # Windows 기본은 CRLF라, 다시 내보낼 때마다 pre-commit이 줄바꿈을 고치며 커밋을 멈춘다.
        newline="\n",
    )
    # 지난번 프레임이 남으면 쓰지 않는 그림이 저장소에 쌓인다. 통째로 바꾼다.
    if (demoDir / "frames").exists():
        shutil.rmtree(demoDir / "frames")
    framesOut.rename(demoDir / "frames")
    (staging / "articles.json").replace(demoDir / "articles.json")
    staging.rmdir()
    return len(rows)


def loadDemo(dbPath: Path = DB_PATH, demoDir: Path = DEMO_DIR, now: datetime | None = None) -> int:
    """demoDir 묶음으로 dbPath를 새로 만들고 프레임을 FRAMES_DIR/demo에 복사한다. 넣은 기사 수를 돌려준다."""
    now = now or datetime.now(db.KST)
    # 지난 데모에서 보여 준 횟수·열어 본 기록이 남으면 같은 기사가 안 나온다. 매번 새 파일로 시작한다.
    for suffix in ("", "-wal", "-shm"):
        Path(f"{dbPath}{suffix}").unlink(missing_ok=True)
    rows = json.loads((demoDir / "articles.json").read_text(encoding="utf-8"))
    # 주의: /next는 24시간(FRESH_HOURS) 안에 모은 기사만 내보낸다. 며칠 전 묶음도 나오게 켠 시각으로 맞춘다.
    collectedAt = db.toDbTime(now)
    demoFrames = FRAMES_DIR / DEMO_FRAMES_SUBDIR
    with closing(db.connect(dbPath)) as connection:
        # 표에 없는 칸은 버린다. 칸 이름을 SQL에 넣으므로 파일 내용을 그대로 믿지 않는다.
        columns = {info["name"] for info in connection.execute("PRAGMA table_info(articles)")}
        with connection:
            for row in rows:
                values = {k: v for k, v in row.items() if k in columns}
                values["collected_at"] = collectedAt
                # 일반 기사와 같은 frame_dir이면 A 캐시(프레임 URL 기준)도 섞인다. 데모 폴더를 가리키게 바꾼다.
                if values.get("frame_dir"):
                    subPath = values["frame_dir"].removeprefix(FRAMES_PREFIX)
                    values["frame_dir"] = f"{FRAMES_PREFIX}{DEMO_FRAMES_SUBDIR}/{subPath}"
                connection.execute(
                    f"INSERT INTO articles ({', '.join(values)})"
                    f" VALUES ({', '.join('?' * len(values))})",
                    list(values.values()),
                )
            # /health의 마지막 수집 시각이 비면 앱이 "수집 기록 없음"으로 보여서, 켠 시각을 수집 기록으로 남긴다.
            connection.execute(
                "INSERT INTO collect_runs (started_at, finished_at, ok, fetched, inserted)"
                " VALUES (?, ?, 1, ?, ?)",
                (collectedAt, collectedAt, len(rows), len(rows)),
            )
    # 데모 전용 폴더라 통째로 바꿔도 일반 프레임은 건드리지 않는다. 지난 묶음의 그림도 남기지 않는다.
    if demoFrames.exists():
        shutil.rmtree(demoFrames)
    shutil.copytree(demoDir / "frames", demoFrames)
    return len(rows)


def main() -> None:
    """명령줄에서 데모 묶음을 내보낸다."""
    parser = argparse.ArgumentParser(description="오프라인 데모 묶음")
    parser.add_argument("command", choices=["export"], help="export: 지금 DB를 demo_data/로 내보냄")
    parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    connection = db.connect()
    try:
        count = exportDemo(connection)
    except ValueError as error:
        raise SystemExit(f"데모 묶음을 바꾸지 않음: {error}") from error
    finally:
        connection.close()
    logger.info("데모 묶음 %d건을 %s에 내보냄", count, DEMO_DIR)


if __name__ == "__main__":
    main()
