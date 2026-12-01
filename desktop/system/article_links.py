"""기사 원문을 운영체제의 기본 브라우저로 연다."""

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices


def openArticle(url: str) -> bool:
    """올바른 HTTP(S) 기사 주소를 열고 운영체제가 요청을 수락했는지 반환한다."""
    # Qt가 문자열 앞의 BOM을 조용히 제거하므로 원본 주소를 먼저 검사한다.
    if "\ufeff" in url:
        return False

    articleUrl = QUrl(url, QUrl.ParsingMode.StrictMode)
    if not articleUrl.isValid() or articleUrl.scheme() not in ("http", "https"):
        return False
    if not articleUrl.host():
        return False

    try:
        return QDesktopServices.openUrl(articleUrl)
    except RuntimeError:
        return False
