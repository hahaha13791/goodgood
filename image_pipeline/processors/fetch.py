"""① 사진 받기(URL·로컬 경로), 쓸 수 없는 사진 거르기, 크기 맞추기, 밝기 보정.

순서: fetchPhoto → checkPhoto → preparePhoto

image_url이 http(s)로 시작하면 내려받고, 아니면 저장소 루트 기준 파일 경로로 읽는다 (목업용).
저장소 밖 경로·절대 경로·file:// 같은 다른 주소는 읽지 않는다.
image_url은 바깥 기사 데이터에서 오는 믿을 수 없는 값이라, 내부 네트워크 주소에는 요청하지 않는다.
"""

import asyncio
import io
import ipaddress
import logging
import re
import socket
from pathlib import Path, PurePosixPath, PureWindowsPath

import cv2
import httpx
import numpy as np
from PIL import Image, ImageOps

from image_pipeline.config import loadPipelineConfig
from image_pipeline.context import StageError
from shared.config import ROOT

logger = logging.getLogger(__name__)

USER_AGENT = "news-visualizer-image-pipeline/0.1"
# 로그에 남길 주소·경로 앞부분 글자 수
LOG_TEXT_CHARS = 40
# "data:", "javascript:", "README.md:스트림"처럼 두 글자 이상 + 콜론으로 시작하는 주소 형식.
# 한 글자 + 콜론(C:)은 Windows 드라이브라 절대 경로 검사에서 따로 거른다.
URL_SCHEME_PATTERN = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]+:")
CLAHE_TILE_GRID = (8, 8)
# 흑백·로고 검사는 이 크기로 줄인 축소본에서 한다 (원본 전체를 세면 느리다).
CHECK_THUMB_PX = 64


def fetchPhoto(imageUrl: str, timeoutSec: float) -> Image.Image:
    """사진을 받아 이미지로 돌려준다. 실패하면 StageError(no_image / bad_image)."""
    maxBytes = int(loadPipelineConfig()["max_photo_mb"] * 1024 * 1024)
    data = readPhotoBytes(imageUrl, timeoutSec, maxBytes)
    return decodePhoto(data)


def readPhotoBytes(imageUrl: str, timeoutSec: float, maxBytes: int) -> bytes:
    """image_url에서 사진 파일 내용을 읽는다."""
    imageUrl = (imageUrl or "").strip()
    if not imageUrl:
        raise StageError("no_image", "image_url 비어 있음")
    if imageUrl.lower().startswith(("http://", "https://")):
        if timeoutSec <= 0:
            raise StageError("timeout", "사진 받을 시간 없음")
        return _httpGet(imageUrl, timeoutSec, maxBytes)
    if "://" in imageUrl or URL_SCHEME_PATTERN.match(imageUrl):
        raise StageError("no_image", f"받지 않는 주소 형식: {_cut(imageUrl)}")
    return _readLocal(imageUrl, maxBytes)


def _cut(text: str) -> str:
    """로그·실패 이유에 남길 앞부분만 자른다."""
    return text[:LOG_TEXT_CHARS]


def isPublicAddress(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """공용 인터넷 주소인지. 사설·루프백·링크 로컬·멀티캐스트·예약 주소는 False."""
    if address.version == 6 and address.ipv4_mapped:
        # ::ffff:127.0.0.1처럼 IPv6 안에 IPv4를 넣은 주소는 안쪽 IPv4로 판단한다.
        address = address.ipv4_mapped
    return address.is_global and not address.is_multicast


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


def checkPhoto(photo: Image.Image) -> None:
    """그림으로 바꾸기 어려운 사진이면 StageError(bad_image). 괜찮으면 아무것도 하지 않는다."""
    config = loadPipelineConfig()
    if min(photo.size) < config["min_photo_px"]:
        raise StageError("bad_image", f"사진이 너무 작음: {photo.width}x{photo.height}")
    aspectRatio = max(photo.size) / min(photo.size)
    if aspectRatio > config["max_photo_aspect"]:
        # 배너·띠 광고처럼 한쪽으로 아주 긴 이미지는 가운데 대상 하나를 뽑기 어렵다.
        raise StageError("bad_image", f"너무 길쭉한 이미지: {photo.width}x{photo.height}")

    # 주의: NEAREST로 줄인다. 부드럽게 줄이면 경계에 없던 중간색이 생겨서
    # 두세 가지 색뿐인 로고도 색이 많은 사진처럼 보인다. 원본에 이미 중간색이 있으면
    # (가장자리를 부드럽게 처리한 로고, JPEG 로고) 이 방법으로도 소용없다.
    thumb = _toRgb(photo).resize((CHECK_THUMB_PX, CHECK_THUMB_PX), Image.Resampling.NEAREST)
    pixels = np.asarray(thumb).astype(np.int16)

    # 흑백 사진은 R·G·B 값이 거의 같다. 채널 차이의 평균을 보면 회색·흰 배경이 넓고
    # 컬러 대상이 작은 사진도 흑백처럼 보여서, 색이 뚜렷한 픽셀이 얼마나 있는지를 본다.
    colorSpread = pixels.max(axis=2) - pixels.min(axis=2)
    colorPixelRatio = float((colorSpread >= config["color_pixel_spread"]).mean())
    if colorPixelRatio < config["min_color_pixel_ratio"]:
        raise StageError("bad_image", f"흑백 사진: 색 있는 픽셀 {colorPixelRatio:.1%}")

    # 주의: 가장자리가 부드러운 로고와 JPEG 로고는 색 개수로 못 거른다. 품질 검사(#45)도 거르지 않는다.
    # 실제 기사 사진에서 회사 로고는 알아볼 수 있는 그림이 되었다(docs/quality_check.md).
    uniqueColors = len(np.unique(pixels.reshape(-1, 3), axis=0))
    if uniqueColors < config["min_unique_colors"]:
        raise StageError("bad_image", f"로고 같은 이미지: 색 {uniqueColors}가지")


def preparePhoto(photo: Image.Image) -> Image.Image:
    """다음 단계가 쓰기 좋게 맞춘다: 방향 바로잡기, RGB, 긴 변 줄이기, 어두우면 밝기 보정."""
    config = loadPipelineConfig()
    try:
        photo = ImageOps.exif_transpose(photo)  # 휴대폰 사진의 회전 정보대로 돌려 놓는다
    except Exception:
        # 주의: 회전 정보(EXIF)가 깨진 사진이 있다. 돌리지 못해도 사진은 그대로 쓴다.
        logger.warning("EXIF 회전 정보를 읽지 못해 그대로 씀", exc_info=True)
    photo = _toRgb(photo)
    maxSidePx = config["max_photo_side_px"]
    if max(photo.size) > maxSidePx:
        # 주의: thumbnail은 줄이기만 한다. 작은 사진을 키우면 흐려져서 선이 뭉개진다.
        photo.thumbnail((maxSidePx, maxSidePx), Image.Resampling.LANCZOS)
    brightness = _brightness(photo)
    if brightness < config["dark_photo_mean"]:
        photo = _brighten(photo, brightness, config["dark_photo_mean"], config["clahe_clip_limit"])
    return photo


def _toRgb(photo: Image.Image) -> Image.Image:
    """RGB로 바꾼다. 투명한 부분은 검게 변하지 않게 흰 배경 위에 올린다.

    Pillow가 바꾸지 못하는 색 형식(예: La)이면 bad_image.
    """
    try:
        if photo.mode == "RGB":
            return photo.copy()
        if photo.mode in ("RGBA", "LA", "PA") or "transparency" in photo.info:
            rgba = photo.convert("RGBA")
            background = Image.new("RGBA", rgba.size, "white")
            return Image.alpha_composite(background, rgba).convert("RGB")
        return photo.convert("RGB")
    except (ValueError, OSError) as error:
        raise StageError("bad_image", f"색 형식을 바꿀 수 없음: {photo.mode}") from error


def _brightness(photo: Image.Image) -> float:
    """사진 전체의 평균 밝기 (0 검정 ~ 255 흰색)."""
    return float(np.asarray(photo.convert("L")).mean())


def _brighten(
    photo: Image.Image, brightness: float, targetBrightness: float, clipLimit: float
) -> Image.Image:
    """어두운 사진을 밝게 한다. 색은 두고 밝기(LAB의 L)만 바꾼다.

    1) 감마 보정으로 전체 밝기를 기준값 근처까지 올리고
    2) CLAHE로 구역별 밝기 차이를 고르게 해서 대상이 드러나게 한다.
    CLAHE만 쓰면 전체가 어두운 사진은 거의 밝아지지 않는다.
    """
    lab = cv2.cvtColor(np.asarray(photo), cv2.COLOR_RGB2LAB)
    # 평균 밝기가 기준값이 되는 감마. 완전히 검은 사진(0)은 log를 못 쓰니 1로 본다.
    gamma = np.log(targetBrightness / 255) / np.log(max(brightness, 1) / 255)
    lookup = (((np.arange(256) / 255) ** gamma) * 255).round().astype(np.uint8)
    lightness = lookup[lab[..., 0]]
    clahe = cv2.createCLAHE(clipLimit=clipLimit, tileGridSize=CLAHE_TILE_GRID)
    lab[..., 0] = clahe.apply(np.ascontiguousarray(lightness))
    return Image.fromarray(cv2.cvtColor(lab, cv2.COLOR_LAB2RGB))


def _httpGet(url: str, timeoutSec: float, maxBytes: int) -> bytes:
    """인터넷 주소에서 내려받는다. 헤더·리다이렉트·본문을 합친 전체 시간을 timeoutSec 안으로 막는다.

    시간이 넘으면 timeout, 받을 수 없으면 no_image, 너무 크면 bad_image.
    """
    try:
        # 주의: httpx의 timeout은 "한 번 읽을 때마다"의 제한이라, 헤더를 조금씩 보내거나
        # 리다이렉트를 계속 시키는 서버는 끝없이 붙잡을 수 있다. 그래서 전체를 asyncio.timeout으로
        # 감싼다. 이 함수는 generate()의 작업 스레드에서 불리므로 새 이벤트 루프를 써도 된다.
        return asyncio.run(_download(url, timeoutSec, maxBytes))
    except StageError:
        raise
    except (TimeoutError, httpx.TimeoutException) as error:
        raise StageError("timeout", f"내려받기 시간 초과: {timeoutSec:.1f}초") from error
    except (httpx.HTTPError, httpx.InvalidURL, httpx.StreamError, ValueError, OSError) as error:
        # 주의: 잘못된 주소는 httpx.HTTPError가 아니라 InvalidURL이나 UnicodeError(ValueError)로 나온다.
        raise StageError("no_image", f"내려받기 실패: {type(error).__name__}") from error


async def _download(url: str, timeoutSec: float, maxBytes: int) -> bytes:
    """리다이렉트를 직접 따라가며, 매번 내부 주소가 아닌지 확인하고 받는다."""
    maxRedirects = loadPipelineConfig()["max_redirects"]
    async with asyncio.timeout(timeoutSec):
        async with httpx.AsyncClient(
            timeout=timeoutSec, follow_redirects=False, headers={"User-Agent": USER_AGENT}
        ) as client:
            for _ in range(maxRedirects + 1):
                requestUrl = httpx.URL(url)
                await _checkPublicHost(requestUrl)
                async with client.stream("GET", requestUrl) as response:
                    if not response.is_redirect:
                        return await _readBody(response, maxBytes)
                    url = str(response.url.join(response.headers.get("location", "")))
                if not url.lower().startswith(("http://", "https://")):
                    raise StageError("no_image", f"다른 주소 형식으로 리다이렉트: {_cut(url)}")
    raise StageError("no_image", f"리다이렉트가 너무 많음: {maxRedirects}번 넘음")


async def _checkPublicHost(url: httpx.URL) -> None:
    """주소의 호스트를 풀어 나온 IP가 모두 공용 인터넷 주소인지 확인한다. 아니면 no_image.

    주의: 이름을 풀어 확인한 뒤 httpx가 접속할 때 한 번 더 풀기 때문에, 그 사이 답을 바꾸는
    DNS(리바인딩)까지는 막지 못한다. MVP에서는 받아들이는 한계다.
    """
    if not url.host:
        raise StageError("no_image", "주소에 호스트가 없음")
    try:
        # 너무 긴 이름 등은 이름 풀이를 시도하기 전에 여기서 걸린다.
        asciiHost = url.host.encode("idna").decode("ascii")
    except UnicodeError as error:
        raise StageError("no_image", f"잘못된 호스트 이름: {_cut(url.host)}") from error
    port = url.port or (443 if url.scheme == "https" else 80)
    infos = await asyncio.get_running_loop().getaddrinfo(asciiHost, port, type=socket.SOCK_STREAM)
    for *_, socketAddress in infos:
        address = ipaddress.ip_address(socketAddress[0].split("%")[0])
        if not isPublicAddress(address):
            raise StageError("no_image", f"내부 네트워크 주소는 받지 않음: {address}")


async def _readBody(response: httpx.Response, maxBytes: int) -> bytes:
    """200 응답의 본문을 maxBytes까지 읽는다."""
    if response.status_code != 200:
        raise StageError("no_image", f"HTTP {response.status_code}")
    contentType = response.headers.get("content-type", "").lower()
    if contentType.startswith("text/"):
        # 사진 주소가 기사 페이지나 오류 페이지(HTML)를 돌려주는 경우
        raise StageError("no_image", f"사진이 아닌 응답: {_cut(contentType)}")
    declaredBytes = response.headers.get("content-length", "")
    if declaredBytes.isdigit() and int(declaredBytes) > maxBytes:
        raise StageError("bad_image", f"사진이 너무 큼: {declaredBytes} bytes")
    chunks: list[bytes] = []
    totalBytes = 0
    async for chunk in response.aiter_bytes():
        totalBytes += len(chunk)
        if totalBytes > maxBytes:
            raise StageError("bad_image", f"사진이 너무 큼: {maxBytes} bytes 넘음")
        chunks.append(chunk)
    return b"".join(chunks)


def _readLocal(imageUrl: str, maxBytes: int) -> bytes:
    """저장소 루트 기준 경로의 파일을 읽는다. 저장소 밖이나 절대 경로는 no_image."""
    try:
        windowsPath = PureWindowsPath(imageUrl)
        if windowsPath.drive or windowsPath.root or PurePosixPath(imageUrl).is_absolute():
            raise StageError("no_image", f"절대 경로는 받지 않음: {_cut(imageUrl)}")
        root = ROOT.resolve()
        path = (root / Path(*windowsPath.parts)).resolve()
        if not path.is_relative_to(root):
            raise StageError("no_image", f"저장소 밖 경로: {_cut(imageUrl)}")
        if not path.is_file():
            raise StageError("no_image", f"파일 없음: {_cut(imageUrl)}")
        sizeBytes = path.stat().st_size
        if sizeBytes > maxBytes:
            raise StageError("bad_image", f"사진이 너무 큼: {sizeBytes} bytes")
        return path.read_bytes()
    except StageError:
        raise
    except (OSError, ValueError) as error:
        # 경로에 NUL 문자가 있거나, 권한이 없거나, 읽는 도중 파일이 사라진 경우
        raise StageError("no_image", f"파일을 읽을 수 없음: {type(error).__name__}") from error
