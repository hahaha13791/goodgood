"""독립 오버레이의 이미지 갱신과 앱 생명주기를 통합 검증한다."""

from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QSize, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from desktop.main_window import MainWindow
from desktop.overlay_window import OverlayWindow


def _writePng(path: Path, size: QSize, point: QPoint, color: QColor) -> QImage:
    """투명, 반투명, 불투명 영역이 있는 PNG를 저장하고 원본을 반환한다."""
    image = QImage(size, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    image.setPixelColor(point, color)
    image.setPixelColor(size.width() - 1, size.height() - 1, QColor(0, 0, 255, 128))
    assert image.save(str(path), "PNG")
    return image


def _assertOverlayFrame(overlay: OverlayWindow, expectedImage: QImage) -> None:
    """표시 중인 오버레이의 원본 크기와 모든 픽셀의 색상 및 알파를 확인한다."""
    assert overlay.isVisible()
    assert overlay.size() == expectedImage.size()
    rendered = QImage(overlay.size(), QImage.Format.Format_ARGB32)
    rendered.fill(Qt.GlobalColor.transparent)
    overlay.render(rendered)
    assert rendered == expectedImage


def _assertWindowSettings(overlay: OverlayWindow) -> None:
    """투명 프레임리스 창의 최상위 표시와 포커스 비수용 설정을 확인한다."""
    expectedFlags = (
        Qt.WindowType.FramelessWindowHint
        | Qt.WindowType.WindowStaysOnTopHint
        | Qt.WindowType.WindowDoesNotAcceptFocus
    )
    assert (overlay.windowFlags() & expectedFlags) == expectedFlags
    assert overlay.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    assert overlay.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    assert overlay.focusPolicy() == Qt.FocusPolicy.NoFocus


def test_overlay_lifecycle_from_startup_to_close(
    qtApp: QApplication, mainWindow: MainWindow, tmp_path: Path
) -> None:
    """독립 창이 PNG를 표시하고 교체하며 메인 창과 함께 닫히는 흐름을 검증한다."""
    firstPath = tmp_path / "first.png"
    secondPath = tmp_path / "second.png"
    firstImage = _writePng(firstPath, QSize(15, 9), QPoint(3, 2), QColor(255, 0, 0))
    # 두 번째 이미지에서 (3, 2)는 투명하므로 이전 프레임의 잔상이 검출된다.
    secondImage = _writePng(secondPath, QSize(11, 7), QPoint(7, 4), QColor(0, 255, 0))

    mainWindow.show()
    qtApp.processEvents()
    overlay = mainWindow.overlayWindow
    assert QApplication.instance() is qtApp
    assert isinstance(overlay, OverlayWindow)
    assert overlay.isWindow()
    assert overlay.parentWidget() is None
    assert overlay.isHidden()

    overlay.setImage(firstPath)
    mainWindow.showOverlay()
    qtApp.processEvents()
    _assertOverlayFrame(overlay, firstImage)
    _assertWindowSettings(overlay)

    overlay.setImage(secondPath)
    qtApp.processEvents()
    _assertOverlayFrame(overlay, secondImage)

    mainWindow.hideOverlay()
    assert overlay.isHidden()
    mainWindow.showOverlay()
    qtApp.processEvents()
    assert mainWindow.overlayWindow is overlay
    _assertOverlayFrame(overlay, secondImage)

    mainWindow.hideOverlay()
    overlay.setImage(firstPath)
    qtApp.processEvents()
    assert overlay.isHidden()
    mainWindow.showOverlay()
    qtApp.processEvents()
    assert mainWindow.overlayWindow is overlay
    _assertOverlayFrame(overlay, firstImage)
    _assertWindowSettings(overlay)

    assert mainWindow.close()
    qtApp.processEvents()
    assert mainWindow.isHidden()
    assert overlay.isHidden()


@pytest.mark.parametrize(
    ("invalidImageData", "expectedError"),
    (
        pytest.param(None, FileNotFoundError, id="missing"),
        pytest.param(b"\x89PNG\r\n\x1a\n", ValueError, id="corrupt"),
    ),
)
def test_visible_overlay_keeps_last_frame_after_failed_replacement(
    qtApp: QApplication,
    mainWindow: MainWindow,
    tmp_path: Path,
    invalidImageData: bytes | None,
    expectedError: type[FileNotFoundError | ValueError],
) -> None:
    """표시 중 교체가 실패해도 기존 이미지, 크기와 표시 상태가 유지되는지 검증한다."""
    imagePath = tmp_path / "valid.png"
    invalidPath = tmp_path / "invalid.png"
    expectedImage = _writePng(imagePath, QSize(13, 7), QPoint(5, 3), QColor(255, 0, 0))
    if invalidImageData is not None:
        invalidPath.write_bytes(invalidImageData)

    mainWindow.show()
    overlay = mainWindow.overlayWindow
    overlay.setImage(imagePath)
    mainWindow.showOverlay()
    qtApp.processEvents()
    _assertOverlayFrame(overlay, expectedImage)

    with pytest.raises(expectedError):
        overlay.setImage(invalidPath)

    qtApp.processEvents()
    assert mainWindow.overlayWindow is overlay
    _assertOverlayFrame(overlay, expectedImage)
