"""C 호출 한 번: analyzed 기사 중 중요도가 가장 높은 한 건을 image_pipeline.generate()에 넘긴다.

부르기 전에 시도 횟수를 올린다. 돌려받은 frame_dir에 공통 규격 프레임 6장이 있으면 ready로 저장해 /next에
나가게 한다. 없으면 다음에 다시 부르고, GENERATE_MAX_ATTEMPTS번째에도 안 되면 failed로 둔다.

C와의 약속상 generate()는 한 번에 한 건만 부른다. server.scheduler가 이 작업을 하나씩만 돌린다.
"""

import json
import logging
import sqlite3
import struct
import zlib
from datetime import datetime, timedelta
from pathlib import Path

from PIL import Image

from image_pipeline import generate
from server.config import FRESH_HOURS, GENERATE_MAX_ATTEMPTS
from server.db import KST, toDbTime
from shared.config import FRAMES_DIR
from shared.schemas import FRAME_SIZE_PX, FrameMeta, PipelineInput
from shared.schemas.frames import FRAMES_PREFIX

logger = logging.getLogger(__name__)

# FRESH_HOURS가 지난 기사는 그림을 만들어도 /next에 나가지 않으니 고르지 않는다.
PICK_SQL = """
SELECT * FROM articles
WHERE status = 'analyzed' AND collected_at >= :fresh_since
ORDER BY importance DESC, collected_at DESC
LIMIT 1
"""
# 마지막 시도는 부르기 전에 이미 failed로 바뀌어 있어서, 성공하면 failed에서도 ready로 올린다.
READY_SQL = """
UPDATE articles SET status = 'ready', frame_dir = ?, generated_at = ?
WHERE id = ? AND status IN ('analyzed', 'failed')
"""
ATTEMPT_SQL = """
UPDATE articles
SET generate_attempts = generate_attempts + 1,
    status = CASE WHEN generate_attempts + 1 >= :max_attempts THEN 'failed' ELSE status END
WHERE id = :id AND status = 'analyzed'
"""

# PNG 규격: 색 종류별 채널 수, 저장 순서별 (시작 x, 시작 y, 가로 간격, 세로 간격)
PNG_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
PNG_ONE_PASS = ((0, 0, 1, 1),)
PNG_ADAM7 = (
    (0, 0, 8, 8),
    (4, 0, 8, 8),
    (0, 4, 4, 8),
    (2, 0, 4, 4),
    (0, 2, 2, 4),
    (1, 0, 2, 2),
    (0, 1, 1, 2),
)


def toPipelineInput(row: sqlite3.Row) -> PipelineInput:
    """articles 행 하나를 C 입력으로 바꾼다. 형식이 틀리면 ValidationError."""
    return PipelineInput(
        id=row["id"],
        category=row["category"],
        object_en=row["object_en"],
        object_type=row["object_type"],
        object_candidates=json.loads(row["object_candidates"]),
        image_url=row["image_url"],
    )


def hasAllRows(path: Path) -> bool:
    """PNG 픽셀 데이터가 끝까지 풀리고 길이가 그림 크기와 맞는지 본다. verify()를 통과한 PNG만 넣는다.

    Pillow는 줄이 모자라도 빈 줄로 채워 열지만, A 앱(Qt)은 거절한다.
    """
    data = path.read_bytes()
    width, height, depth, colorType, _, _, interlace = struct.unpack_from(">IIBBBBB", data, 16)
    pixelBits = depth * PNG_CHANNELS[colorType]
    expected = 0
    for x, y, stepX, stepY in PNG_ADAM7 if interlace else PNG_ONE_PASS:
        columns = len(range(x, width, stepX))
        # 줄마다 맨 앞에 필터 종류 1바이트가 붙는다.
        expected += len(range(y, height, stepY)) * (1 + (columns * pixelBits + 7) // 8)
    pixels = b""
    position, kind = 8, b""
    while kind != b"IEND":
        length, kind = struct.unpack_from(">I4s", data, position)
        if kind == b"IDAT":
            pixels += data[position + 8 : position + 8 + length]
        position += length + 12  # 길이 4 + 종류 4 + CRC 4
    decoder = zlib.decompressobj()
    # 주의: 상한이 expected면 압축 끝 표시를 읽기 전에 멈출 수 있어 1바이트 더 준다.
    rows = decoder.decompress(pixels, expected + 1)
    # 줄이 다 풀려도 압축 끝이 잘렸으면(eof가 False) Qt가 거절한다.
    return len(rows) == expected and decoder.eof


def isPlayableFrame(path: Path) -> bool:
    """앱이 재생할 수 있는 프레임인지 본다: 열리는 투명 PNG이고 공통 규격(FRAME_SIZE_PX 정사각형)."""
    if not path.is_file():
        return False
    try:
        with Image.open(path) as image:
            image.verify()  # 잘린 파일·깨진 데이터를 여기서 걸러낸다
        # 주의: verify()는 픽셀을 풀어 보지 않고, 부른 뒤에는 load()를 못 써서 파일을 다시 연다.
        with Image.open(path) as image:
            image.load()
            # A 앱(Qt)은 알파 채널이 없으면 재생을 거절한다. 투명색 정보(tRNS)가 있으면 알파로 본다.
            transparency = image.info.get("transparency")
            if isinstance(transparency, bytes) and min(transparency, default=255) == 255:
                # 주의: 팔레트 투명도 표가 모두 255면 모든 색이 불투명해서 Qt가 알파 없음으로 본다.
                transparency = None
            hasAlpha = image.mode in ("RGBA", "LA", "PA") or transparency is not None
            isSquare = image.size == (FRAME_SIZE_PX, FRAME_SIZE_PX)
            return image.format == "PNG" and isSquare and hasAlpha and hasAllRows(path)
    except Exception:
        # Pillow는 깨진 파일 종류에 따라 OSError 말고도 여러 예외를 낸다. 어느 쪽이든 못 쓰는 프레임이다.
        logger.warning("열 수 없는 프레임: %s", path)
        return False


def hasFrames(meta: FrameMeta) -> bool:
    """frame_dir에 frame_00.png~frame_05.png가 모두 있고 앱이 재생할 수 있는지 본다."""
    # 주의: API(/frames)가 FRAMES_DIR 기준으로 내보내므로 같은 기준으로 찾는다.
    frameDir = FRAMES_DIR / meta.frame_dir.removeprefix(FRAMES_PREFIX)
    return all(isPlayableFrame(frameDir / name) for name in meta.frameNames())


def generateNext(connection: sqlite3.Connection, now: datetime | None = None) -> str | None:
    """기사 한 건의 그림을 만든다. 처리한 기사 id를 돌려주고, 고를 기사가 없으면 None."""
    now = now or datetime.now(KST)
    fresh = {"fresh_since": toDbTime(now - timedelta(hours=FRESH_HOURS))}
    row = connection.execute(PICK_SQL, fresh).fetchone()
    if row is None:
        return None
    articleId = row["id"]
    # 주의: generate() 도중 프로세스가 죽으면 뒤의 코드는 돌지 않는다. 먼저 커밋해 두어야 서버를 다시
    # 켰을 때 같은 기사에서 끝없이 죽지 않는다.
    with connection:
        connection.execute(ATTEMPT_SQL, {"id": articleId, "max_attempts": GENERATE_MAX_ATTEMPTS})
    try:
        meta = generate(toPipelineInput(row))
        # 다른 기사의 결과를 받으면 이 기사의 그림이라고 믿을 수 없다.
        isReady = meta.id == articleId and hasFrames(meta)
    except Exception:
        # 기사 한 건의 오류로 워커가 멈추면 뒤 기사들도 그림을 못 받는다. 시도는 이미 셌으니 넘어간다.
        logger.exception("%s 그림 생성 실패", articleId)
        isReady = False
    if isReady:
        with connection:
            # generate()가 최대 60초 걸려서 now(기사를 고른 시각)가 아니라 끝난 시각을 적는다.
            generatedAt = toDbTime(datetime.now(KST))
            connection.execute(READY_SQL, (meta.frame_dir, generatedAt, articleId))
    else:
        logger.warning("%s 프레임을 받지 못함", articleId)
    return articleId
