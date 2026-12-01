"""이미 수신한 기사 내용과 원문 열기 버튼을 뉴스 카드에 표시한다."""

from contextlib import suppress
from datetime import datetime
from html import escape

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPaintEvent, QTextOption
from PySide6.QtWidgets import QPushButton, QTextBrowser, QVBoxLayout, QWidget

from shared.schemas import NextItem

_CARD_SIZE = (340, 190)
_CARD_STYLE = """
    QTextBrowser { background: transparent; border: none; color: #182d45; }
    QPushButton {
        background: #254e7d;
        border: none;
        border-radius: 6px;
        color: white;
        font-weight: bold;
        padding: 6px 13px;
    }
    QPushButton:hover { background: #1a3b61; }
    QPushButton:pressed { background: #142e4e; }
"""
_ARTICLE_STYLE = """
    h1 { font-size: 16pt; font-weight: bold; margin: 0 0 6px; }
    p { font-size: 10pt; margin: 0; }
    p.meta { color: #47627d; margin-bottom: 8px; }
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
        self._articleText.document().setDocumentMargin(0)
        self._articleText.document().setDefaultStyleSheet(_ARTICLE_STYLE)

        openButton = QPushButton("원문 열기", self)
        openButton.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        openButton.setCursor(Qt.CursorShape.PointingHandCursor)
        openButton.clicked.connect(self.openRequested)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 13, 14, 12)
        layout.setSpacing(9)
        layout.addWidget(self._articleText, 1)
        layout.addWidget(openButton, alignment=Qt.AlignmentFlag.AlignRight)

    def sizeHint(self) -> QSize:
        """기사 길이와 관계없이 작업 영역 안에 배치할 기본 크기를 반환한다."""
        return QSize(*_CARD_SIZE)

    def paintEvent(self, event: QPaintEvent) -> None:
        """투명한 모서리를 유지하면서 기사 글자 뒤에 불투명한 배경을 그린다."""
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setBrush(QColor("#f7faff"))
            painter.setPen(QColor("#b9cbe0"))
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 12, 12)

    def setArticle(self, article: NextItem) -> None:
        """기사의 필드를 텍스트로 표시하고 빠진 언론사와 발행 시각을 생략한다."""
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
