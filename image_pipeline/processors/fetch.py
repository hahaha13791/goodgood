"""① 사진 받기(URL·로컬 경로), 크기 맞추기, 밝기 보정.

image_url이 http(s)로 시작하면 내려받고, 아니면 저장소 루트 기준 파일 경로로 읽는다 (목업용).
저장소 밖 경로·절대 경로·file:// 같은 다른 주소는 읽지 않는다.
"""

import io
import time
from pathlib import Path, PurePosixPath, PureWindowsPath

import httpx
from PIL import Image

from image_pipeline.config import loadPipelineConfig
from image_pipeline.context import StageError
from shared.config import ROOT

USER_AGENT = "news-visualizer-image-pipeline/0.1"


def fetchPhoto(imageUrl: str, timeoutSec: float) -> Image.Image:
    """사진을 받아 RGB 이미지로 돌려준다. 실패하면 StageError(no_image / bad_image)."""
    maxBytes = int(loadPipelineConfig()["max_photo_mb"] * 1024 * 1024)
    data = readPhotoBytes(imageUrl, timeoutSec, maxBytes)
    return decodePhoto(data)


def readPhotoBytes(imageUrl: str, timeoutSec: float, maxBytes: int) -> bytes:
    """image_url에서 사진 파일 내용을 읽는다."""
    imageUrl = (imageUrl or "").strip()
    if not imageUrl:
        raise StageError("no_image", "image_url 비어 있음")
    lowered = imageUrl.lower()
    if lowered.startswith(("http://", "https://")):
        if timeoutSec <= 0:
            raise StageError("no_image", "사진 받을 시간 없음")
        return _httpGet(imageUrl, timeoutSec, maxBytes)
    if "://" in imageUrl or lowered.startswith("file:"):
        raise StageError("no_image", f"받지 않는 주소 형식: {imageUrl[:40]}")
    return _readLocal(imageUrl, maxBytes)


def decodePhoto(data: bytes) -> Image.Image:
    """파일 내용을 이미지로 연다. 열리지 않거나 픽셀이 지나치게 많으면 bad_image."""
    maxPixels = int(loadPipelineConfig()["max_photo_megapixels"] * 1_000_000)
    try:
        with Image.open(io.BytesIO(data)) as image:
            # 주의: 픽셀 수는 머리 정보만 읽은 지금 확인한다. 다 읽은 뒤에는 이미 메모리를 쓴 뒤다.
            if image.width * image.height > maxPixels:
                raise StageError("bad_image", f"픽셀이 너무 많음: {image.width}x{image.height}")
            image.load()
            return image.copy()
    except StageError:
        raise
    except Exception as error:
        # 주의: 깨진 파일에서 Pillow는 OSError 말고도 SyntaxError, struct.error 등 여러 예외를 낸다.
        raise StageError("bad_image", f"이미지로 열 수 없음: {type(error).__name__}") from error


def _httpGet(url: str, timeoutSec: float, maxBytes: int) -> bytes:
    """인터넷 주소에서 내려받는다. 테스트에서 바꿔 끼울 수 있게 함수로 따로 둔다."""
    startTime = time.monotonic()
    try:
        with httpx.stream(
            "GET",
            url,
            timeout=timeoutSec,
            follow_redirects=True,
            headers={"User-Agent": USER_AGENT},
        ) as response:
            if response.status_code != 200:
                raise StageError("no_image", f"HTTP {response.status_code}")
            contentType = response.headers.get("content-type", "").lower()
            if contentType.startswith("text/"):
                # 사진 주소가 기사 페이지나 오류 페이지(HTML)를 돌려주는 경우
                raise StageError("no_image", f"사진이 아닌 응답: {contentType[:40]}")
            declared = response.headers.get("content-length", "")
            if declared.isdigit() and int(declared) > maxBytes:
                raise StageError("bad_image", f"사진이 너무 큼: {declared} bytes")
            chunks: list[bytes] = []
            total = 0
            for chunk in response.iter_bytes():
                # 주의: httpx의 timeout은 한 번 읽을 때마다의 제한이다. 조금씩 계속 보내는 서버는
                # 끝없이 걸릴 수 있어서 전체 걸린 시간을 따로 잰다.
                if time.monotonic() - startTime > timeoutSec:
                    raise StageError("no_image", f"내려받기 시간 초과: {timeoutSec:.1f}초")
                total += len(chunk)
                if total > maxBytes:
                    raise StageError("bad_image", f"사진이 너무 큼: {maxBytes} bytes 넘음")
                chunks.append(chunk)
            return b"".join(chunks)
    except StageError:
        raise
    except (httpx.HTTPError, httpx.InvalidURL, httpx.StreamError, ValueError, OSError) as error:
        # 주의: 잘못된 주소는 httpx.HTTPError가 아니라 InvalidURL이나 UnicodeError(ValueError)로 나온다.
        raise StageError("no_image", f"내려받기 실패: {type(error).__name__}") from error


def _readLocal(imageUrl: str, maxBytes: int) -> bytes:
    """저장소 루트 기준 경로의 파일을 읽는다. 저장소 밖이나 절대 경로는 no_image."""
    try:
        windowsPath = PureWindowsPath(imageUrl)
        if windowsPath.drive or windowsPath.root or PurePosixPath(imageUrl).is_absolute():
            raise StageError("no_image", f"절대 경로는 받지 않음: {imageUrl[:40]}")
        root = ROOT.resolve()
        path = (root / Path(*windowsPath.parts)).resolve()
        if not path.is_relative_to(root):
            raise StageError("no_image", f"저장소 밖 경로: {imageUrl[:40]}")
        if not path.is_file():
            raise StageError("no_image", f"파일 없음: {imageUrl[:40]}")
        sizeBytes = path.stat().st_size
        if sizeBytes > maxBytes:
            raise StageError("bad_image", f"사진이 너무 큼: {sizeBytes} bytes")
        return path.read_bytes()
    except StageError:
        raise
    except (OSError, ValueError) as error:
        # 경로에 NUL 문자가 있거나, 권한이 없거나, 읽는 도중 파일이 사라진 경우
        raise StageError("no_image", f"파일을 읽을 수 없음: {type(error).__name__}") from error
