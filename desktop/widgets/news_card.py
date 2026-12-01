"""받은 기사를 뉴스 카드에 표시하고 원문을 기본 브라우저로 연다."""

from contextlib import suppress
from datetime import datetime
from html import escape

from PySide6.QtCore import QRectF, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QPainter, QPaintEvent, QTextOption
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QTextBrowser, QVBoxLayout, QWidget

from shared.schemas import NextItem

_CARD_SIZE = (340, 190)
_CARD_MARGINS = (14, 13, 14, 12)
_CARD_SPACING = 9
_CARD_RADIUS = 12
_CARD_BORDER_INSET = 0.5
_OPEN_BUTTON_RADIUS = 6
_OPEN_BUTTON_VERTICAL_PADDING = 6
_OPEN_BUTTON_HORIZONTAL_PADDING = 13
_ARTICLE_DOCUMENT_MARGIN = 0
_TITLE_BOTTOM_MARGIN = 6
_METADATA_BOTTOM_MARGIN = 8

_CARD_STYLE = f"""
    QTextBrowser {{ background: transparent; border: none; color: #182d45; }}
    QLabel {{ color: #8f2731; }}
    QPushButton {{
        background: #254e7d;
        border: none;
        border-radius: {_OPEN_BUTTON_RADIUS}px;
        color: white;
        font-weight: bold;
        padding: {_OPEN_BUTTON_VERTICAL_PADDING}px {_OPEN_BUTTON_HORIZONTAL_PADDING}px;
    }}
    QPushButton:hover {{ background: #1a3b61; }}
    QPushButton:pressed {{ background: #142e4e; }}
"""
_ARTICLE_STYLE = f"""
    h1 {{ font-size: 16pt; font-weight: bold; margin: 0 0 {_TITLE_BOTTOM_MARGIN}px; }}
    p {{ font-size: 10pt; margin: 0; }}
    p.meta {{ color: #47627d; margin-bottom: {_METADATA_BOTTOM_MARGIN}px; }}
"""


class NewsCard(QWidget):
    """기존 창의 포커스를 유지하며 기사 한 건을 표시하는 카드."""

    openRequested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        """내용만 스크롤하고 원문 열기 버튼은 항상 보이도록 구성한다."""
        flags = (
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        super().__init__(parent, flags)
        self.setWindowTitle("뉴스 카드")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setStyleSheet(_CARD_STYLE)

        self._articleText = QTextBrowser(self)
        self._articleText.setAccessibleName("기사 내용")
        self._articleText.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._articleText.setOpenLinks(False)
        self._articleText.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self._articleText.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._articleText.document().setDocumentMargin(_ARTICLE_DOCUMENT_MARGIN)
        self._articleText.document().setDefaultStyleSheet(_ARTICLE_STYLE)

        openButton = QPushButton("원문 열기", self)
        openButton.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        openButton.setCursor(Qt.CursorShape.PointingHandCursor)
        openButton.clicked.connect(self.openRequested)
        self._openError = QLabel("원문을 열 수 없습니다.", self)
        self._openError.setWordWrap(True)
        self._openError.hide()
        actions = QHBoxLayout()
        actions.addWidget(self._openError, 1)
        actions.addStretch()
        actions.addWidget(openButton)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(*_CARD_MARGINS)
        layout.setSpacing(_CARD_SPACING)
        layout.addWidget(self._articleText, 1)
        layout.addLayout(actions)

    def sizeHint(self) -> QSize:
        """기사 길이와 관계없이 작업 영역 안에 배치할 기본 크기를 반환한다."""
        return QSize(*_CARD_SIZE)

    def paintEvent(self, event: QPaintEvent) -> None:
        """투명한 모서리를 유지하면서 기사 글자 뒤에 불투명한 배경을 그린다."""
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setBrush(QColor("#f7faff"))
            painter.setPen(QColor("#b9cbe0"))
            inset = _CARD_BORDER_INSET
            cardRect = QRectF(self.rect()).adjusted(inset, inset, -inset, -inset)
            painter.drawRoundedRect(cardRect, _CARD_RADIUS, _CARD_RADIUS)

    def setArticle(self, article: NextItem) -> None:
        """기사의 필드를 텍스트로 표시하고 빠진 언론사와 발행 시각을 생략한다."""
        self.setOpenError(False)
        publishedText = ""
        if article.published_at:
            # 표시용 시각이 잘못되어도 제목과 요약은 읽을 수 있어야 한다.
            with suppress(ValueError):
                publishedText = datetime.fromisoformat(article.published_at).strftime(
                    "%Y.%m.%d %H:%M"
                )
        metadata = " · ".join(
            value for value in ((article.source or "").strip(), publishedText) if value
        )
        title = escape(article.title.strip() or "제목 없음")
        summary = escape(article.summary.strip()).replace("\n", "<br>")

        # 입력 문자열을 텍스트로 넣어 기사 데이터가 HTML 리소스를 불러오지 않게 한다.
        parts = [f"<h1>{title}</h1>"]
        if metadata:
            parts.append(f'<p class="meta">{escape(metadata)}</p>')
        if summary:
            parts.append(f"<p>{summary}</p>")
        self._articleText.setHtml("".join(parts))
        self._articleText.verticalScrollBar().setValue(0)

    def setOpenError(self, hasError: bool) -> None:
        """브라우저로 기사 원문을 열지 못했을 때만 안내를 표시한다."""
        self._openError.setVisible(hasError)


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
