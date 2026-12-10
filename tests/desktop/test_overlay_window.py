"""투명 오버레이 창의 기본 설정과 렌더링을 확인한다."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QWidget

from desktop.main_window import MainWindow
from desktop.overlay_window import OverlayWindow


@pytest.fixture
def overlayWindow(qtApp: QApplication) -> Iterator[OverlayWindow]:
    """테스트마다 오버레이 창을 생성하고 종료 후 닫는다."""
    window = OverlayWindow()
    yield window
    window.close()


def test_creates_overlay_window(overlayWindow: OverlayWindow, qtApp: QApplication) -> None:
    """기존 QApplication에서 오버레이 위젯을 생성할 수 있는지 확인한다."""
    assert isinstance(overlayWindow, QWidget)
    assert QApplication.instance() is qtApp


def test_uses_frameless_window(overlayWindow: OverlayWindow) -> None:
    """창 테두리와 제목 표시줄을 제거하는 플래그를 확인한다."""
    assert overlayWindow.windowFlags() & Qt.WindowType.FramelessWindowHint


def test_uses_translucent_background(overlayWindow: OverlayWindow) -> None:
    """창에 투명 배경 속성이 적용되는지 확인한다."""
    assert overlayWindow.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)


def test_renders_without_background_or_border(overlayWindow: OverlayWindow) -> None:
    """자동 배경 채우기나 스타일시트 없이 모든 픽셀이 투명한지 확인한다."""
    assert not overlayWindow.autoFillBackground()
    assert not overlayWindow.styleSheet()

    overlayWindow.resize(16, 16)
    image = overlayWindow.grab().toImage()
    assert not image.isNull()
    assert all(
        image.pixelColor(x, y).alpha() == 0
        for y in range(image.height())
        for x in range(image.width())
    )


def test_is_independent_top_level_window(overlayWindow: OverlayWindow) -> None:
    """오버레이가 부모 위젯 없이 독립적인 최상위 창으로 생성되는지 확인한다."""
    assert overlayWindow.parentWidget() is None
    assert overlayWindow.isWindow()


def test_stays_on_top(overlayWindow: OverlayWindow) -> None:
    """일반 창보다 위에 표시하는 플래그를 확인한다."""
    assert overlayWindow.windowFlags() & Qt.WindowType.WindowStaysOnTopHint


def test_rejects_window_focus(overlayWindow: OverlayWindow) -> None:
    """창 시스템에 오버레이의 입력 포커스 비수용을 알리는 플래그를 확인한다."""
    assert overlayWindow.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus


def test_shows_without_activating(overlayWindow: OverlayWindow) -> None:
    """창을 표시할 때 활성화하지 않는 속성을 확인한다."""
    assert overlayWindow.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)


def test_rejects_widget_focus(overlayWindow: OverlayWindow) -> None:
    """위젯이 키보드 포커스를 받지 않는 정책을 확인한다."""
    assert overlayWindow.focusPolicy() == Qt.FocusPolicy.NoFocus


def test_keeps_mouse_input_available(overlayWindow: OverlayWindow) -> None:
    """창이나 위젯 수준에서 마우스 입력 전달을 막지 않는지 확인한다."""
    assert not overlayWindow.windowFlags() & Qt.WindowType.WindowTransparentForInput
    assert not overlayWindow.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)


@pytest.fixture
def pngPath(tmp_path: Path) -> Path:
    """투명, 반투명, 불투명 픽셀이 포함된 직사각형 PNG를 생성한다."""
    image = QImage(13, 7, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    image.setPixelColor(5, 3, QColor(220, 40, 10))
    image.setPixelColor(12, 6, QColor(0, 0, 255, 128))
    imagePath = tmp_path / "뉴스 이미지@2x.png"
    assert image.save(str(imagePath), "PNG")
    return imagePath


def test_renders_png_at_original_size_with_alpha(
    overlayWindow: OverlayWindow, pngPath: Path
) -> None:
    """파일명과 관계없이 원본 크기, 색상과 투명도를 유지하는지 확인한다."""
    overlayWindow.setImage(pngPath)

    assert (overlayWindow.width(), overlayWindow.height()) == (13, 7)
    rendered = QImage(overlayWindow.size(), QImage.Format.Format_ARGB32)
    rendered.fill(Qt.GlobalColor.transparent)
    overlayWindow.render(rendered)
    assert rendered.pixelColor(0, 0).alpha() == 0
    assert rendered.pixelColor(5, 3) == QColor(220, 40, 10)
    assert rendered.pixelColor(12, 6) == QColor(0, 0, 255, 128)


def test_downscaling_blends_neighboring_pixels(overlayWindow: OverlayWindow) -> None:
    """작은 작업 영역에서 프레임을 줄일 때 인접한 픽셀의 색을 보간한다."""
    frame = QImage(2, 2, QImage.Format.Format_ARGB32)
    frame.fill(QColor(255, 0, 0))
    frame.setPixelColor(1, 0, QColor(0, 0, 255))
    frame.setPixelColor(1, 1, QColor(0, 0, 255))
    overlayWindow.setFrameSizeLimit(QSize(1, 1))
    overlayWindow.setFrame(frame)

    rendered = overlayWindow.grab().toImage()
    color = rendered.pixelColor(0, 0)
    assert rendered.size() == QSize(1, 1)
    assert 0 < color.red() < 255 and 0 < color.blue() < 255


def test_refreshes_visible_overlay_when_same_file_is_replaced(
    overlayWindow: OverlayWindow, qtApp: QApplication, pngPath: Path
) -> None:
    """같은 파일을 여러 번 갱신해도 표시 중인 창에 이전 픽셀이 남지 않는지 확인한다."""
    overlayWindow.setImage(pngPath)
    overlayWindow.show()
    qtApp.processEvents()
    screen = overlayWindow.screen()
    windowId = int(overlayWindow.winId())
    replacement = QImage(overlayWindow.size(), QImage.Format.Format_ARGB32)

    for color in (QColor(255, 0, 0), QColor(0, 0, 255, 128), QColor(0, 0, 0, 0)):
        replacement.fill(color)
        assert replacement.save(str(pngPath), "PNG")
        overlayWindow.setImage(pngPath)
        qtApp.processEvents()

        # 창을 다시 그리지 않고 화면에 갱신된 픽셀을 읽는다.
        rendered = screen.grabWindow(windowId).toImage()
        assert not rendered.isNull()
        assert rendered.pixelColor(rendered.rect().center()) == color


@pytest.mark.parametrize("imageFormat", ("PNG", "BMP"))
def test_resizes_overlay_to_replacement_image(
    overlayWindow: OverlayWindow, pngPath: Path, tmp_path: Path, imageFormat: str
) -> None:
    """다른 비율의 지원 이미지로 교체하면 창 크기와 내용이 바뀌는지 확인한다."""
    overlayWindow.setImage(pngPath)
    replacement = QImage(8, 19, QImage.Format.Format_RGB32)
    color = QColor(10, 80, 140)
    replacement.fill(color)
    imagePath = tmp_path / f"replacement.{imageFormat.lower()}"
    assert replacement.save(str(imagePath), imageFormat)

    overlayWindow.setImage(str(imagePath))

    assert overlayWindow.size() == replacement.size()
    rendered = overlayWindow.grab().toImage()
    assert not rendered.isNull()
    assert rendered.pixelColor(rendered.rect().center()) == color


def test_missing_file_keeps_current_image(
    overlayWindow: OverlayWindow, pngPath: Path, tmp_path: Path
) -> None:
    """파일이 없을 때 경로 오류를 알리고 현재 이미지를 유지하는지 확인한다."""
    overlayWindow.setImage(pngPath)
    previousImage = overlayWindow.grab().toImage()
    missingPath = tmp_path / "missing.png"

    with pytest.raises(FileNotFoundError) as error:
        overlayWindow.setImage(missingPath)

    assert error.value.filename == str(missingPath)
    assert overlayWindow.grab().toImage() == previousImage


@pytest.mark.parametrize(
    "imageData",
    (
        pytest.param(b"\x89PNG\r\n\x1a\n", id="corrupt-png"),
        pytest.param(b"unsupported image data", id="unsupported-format"),
    ),
)
def test_undecodable_file_keeps_current_image(
    overlayWindow: OverlayWindow, pngPath: Path, tmp_path: Path, imageData: bytes
) -> None:
    """손상되거나 해석할 수 없는 파일을 거부하고 현재 이미지를 유지하는지 확인한다."""
    overlayWindow.setImage(pngPath)
    previousImage = overlayWindow.grab().toImage()
    invalidPath = tmp_path / "invalid.png"
    invalidPath.write_bytes(imageData)

    with pytest.raises(ValueError) as error:
        overlayWindow.setImage(invalidPath)

    assert str(invalidPath) in str(error.value)
    assert overlayWindow.grab().toImage() == previousImage


def test_main_window_prepares_hidden_standalone_overlay(mainWindow: MainWindow) -> None:
    """메인 창의 오버레이는 독립 창이며 앱 시작 시 숨겨져 있는지 확인한다."""
    overlay = mainWindow.overlayWindow
    assert isinstance(overlay, OverlayWindow)
    assert overlay.isWindow()
    assert overlay.parentWidget() is None
    assert overlay.isHidden()
    assert not overlay.testAttribute(Qt.WidgetAttribute.WA_QuitOnClose)

    mainWindow.show()
    mainWindow.showInitialOverlay()
    mainWindow.showOverlay()
    assert overlay.isHidden()
    assert not mainWindow.canShowOverlay()


def test_main_window_reuses_overlay_across_show_and_hide(
    mainWindow: MainWindow, pngPath: Path
) -> None:
    """표시와 숨김을 반복 호출해도 같은 오버레이를 사용하는지 확인한다."""
    overlay = mainWindow.overlayWindow
    mainWindow.show()
    assert mainWindow.updateNewsImage(pngPath)

    for _ in range(3):
        mainWindow.showOverlay()
        mainWindow.showOverlay()
        assert overlay.isVisible()
        assert mainWindow.overlayWindow is overlay

        mainWindow.hideOverlay()
        mainWindow.hideOverlay()
        assert overlay.isHidden()
        assert mainWindow.overlayWindow is overlay


def test_showing_hidden_overlay_keeps_image(mainWindow: MainWindow, pngPath: Path) -> None:
    """오버레이를 숨겼다가 다시 표시해도 기존 이미지가 유지되는지 확인한다."""
    overlay = mainWindow.overlayWindow
    overlay.setImage(pngPath)
    previousImage = overlay.grab().toImage()
    assert not previousImage.isNull()

    mainWindow.showOverlay()
    mainWindow.hideOverlay()
    mainWindow.showOverlay()

    assert overlay.isVisible()
    assert overlay.grab().toImage() == previousImage


@pytest.mark.parametrize("showOverlay", (True, False), ids=("shown", "hidden"))
def test_closing_main_window_also_closes_overlay(
    mainWindow: MainWindow, pngPath: Path, showOverlay: bool
) -> None:
    """표시와 숨김 이후 메인 창을 닫으면 오버레이도 닫히는지 확인한다."""
    mainWindow.show()
    assert mainWindow.updateNewsImage(pngPath)
    mainWindow.showOverlay()
    mainWindow.hideOverlay()
    if showOverlay:
        mainWindow.showOverlay()
    overlay = mainWindow.overlayWindow
    assert overlay.isVisible() == showOverlay

    assert mainWindow.close()
    assert mainWindow.isHidden()
    assert overlay.isHidden()
    assert mainWindow.close()
    assert overlay.isHidden()


def test_direct_application_exit_closes_overlay(
    mainWindow: MainWindow, qtApp: QApplication, pngPath: Path
) -> None:
    """앱이 메인 창을 닫지 않고 직접 종료해도 오버레이가 닫히는지 확인한다."""
    mainWindow.show()
    assert mainWindow.updateNewsImage(pngPath)
    mainWindow.showOverlay()
    assert mainWindow.overlayWindow.isVisible()
    QTimer.singleShot(0, lambda: qtApp.exit(5))

    assert qtApp.exec() == 5
    assert mainWindow.overlayWindow.isHidden()
