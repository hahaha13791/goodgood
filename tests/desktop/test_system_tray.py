"""오프스크린 Qt에서 시스템 트레이와 앱 생명주기를 검증한다."""

import logging
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Never

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QIcon, QImage, QPixmap
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QApplication, QListWidget, QMenu, QPushButton, QSystemTrayIcon
from shiboken6 import isValid

from desktop.feed.recent_news import RecentNewsStore
from desktop.feed.scheduler import ManualRequestOutcome
from desktop.main_window import MainWindow
from desktop.overlay_window import OverlayWindow
from desktop.widgets import news_card, tray_menu
from desktop.widgets.recent_news_dialog import RecentNewsDialog
from desktop.widgets.tray_menu import SystemTray
from shared.schemas import NextItem


class CloseEventCounter(QObject):
    """위젯에 전달된 Qt 닫기 이벤트를 센다."""

    def __init__(self, overlay: OverlayWindow) -> None:
        """대상 오버레이의 이벤트를 관찰한다."""
        super().__init__(overlay)
        self.count = 0
        overlay.installEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """오버레이의 닫기 이벤트만 기록하고 모든 이벤트를 전달한다."""
        if event.type() == QEvent.Type.Close:
            self.count += 1
        return super().eventFilter(watched, event)


class ControlledNewsRequest(QObject):
    """트레이가 보는 즉시 조회 가능 여부와 안내를 테스트에서 제어한다."""

    requestAvailabilityChanged = Signal()
    manualRequestFinishedWithoutDisplay = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.isAvailable = False
        self.requests = 0

    def canRequestNow(self) -> bool:
        return self.isAvailable

    def requestNow(self) -> None:
        self.requests += 1
        self.isAvailable = False
        self.requestAvailabilityChanged.emit()


@pytest.fixture
def trayIcons(monkeypatch: pytest.MonkeyPatch) -> list[QSystemTrayIcon]:
    """Qt 메뉴와 시그널을 유지하면서 네이티브 트레이 표시만 대체한다."""
    icons: list[QSystemTrayIcon] = []

    class OffscreenTrayIcon(QSystemTrayIcon):
        """운영체제 트레이 없이도 표시 상태를 관찰할 수 있는 아이콘."""

        def __init__(self, parent: QObject | None = None) -> None:
            """아이콘 생성을 기록한다."""
            super().__init__(parent)
            self._visible = False
            self.messages: list[tuple[str, str]] = []
            icons.append(self)

        @staticmethod
        def isSystemTrayAvailable() -> bool:
            """테스트에서 트레이를 사용할 수 있다고 보고한다."""
            return True

        def show(self) -> None:
            """아이콘의 표시 상태를 설정한다."""
            self._visible = True

        def hide(self) -> None:
            """아이콘의 표시 상태를 해제한다."""
            self._visible = False

        def isVisible(self) -> bool:
            """아이콘의 현재 표시 상태를 반환한다."""
            return self._visible

        def showMessage(self, title: str, message: str) -> None:
            """트레이가 운영체제에 전달할 제목과 안내를 기록한다."""
            self.messages.append((title, message))

    monkeypatch.setattr(tray_menu, "QSystemTrayIcon", OffscreenTrayIcon)
    return icons


@pytest.fixture
def systemTray(
    qtApp: QApplication, mainWindow: MainWindow, trayIcons: list[QSystemTrayIcon]
) -> Iterator[SystemTray]:
    """테스트용 트레이를 제공하고 종료 뒤 Qt 리소스를 정리한다."""
    previousQuitMode = qtApp.quitOnLastWindowClosed()
    tray = SystemTray(qtApp, mainWindow)
    try:
        yield tray
    finally:
        tray.stop()
        qtApp.setQuitOnLastWindowClosed(previousQuitMode)
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.fixture
def preparedOverlay(mainWindow: MainWindow, overlayImagePath: Path) -> None:
    """표시 제어를 검증할 테스트에 실제 이미지를 준비한다."""
    assert mainWindow.updateNewsImage(overlayImagePath)


def _runUntilQuit(qtApp: QApplication, trigger: Callable[[], object]) -> int:
    """이벤트 루프에서 종료 동작을 실행하고 무한 대기를 방지한다."""
    watchdog = QTimer()
    watchdog.setSingleShot(True)
    watchdog.timeout.connect(lambda: qtApp.exit(91))
    watchdog.start(1000)
    QTimer.singleShot(0, trigger)
    try:
        return qtApp.exec()
    finally:
        watchdog.stop()


def _findAction(menu: QMenu, text: str) -> QAction:
    """메뉴에서 지정한 이름의 액션 하나를 찾는다."""
    (action,) = (action for action in menu.actions() if action.text() == text)
    return action


def _writeOverlayImage(imagePath: Path, color: Qt.GlobalColor = Qt.GlobalColor.red) -> QImage:
    """투명 배경과 불투명 픽셀이 있는 PNG 원본을 저장한다."""
    image = QImage(11, 7, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    image.setPixelColor(2, 3, color)
    assert image.save(str(imagePath), "PNG")
    return image


def _renderOverlay(overlay: OverlayWindow) -> QImage:
    """오버레이를 투명한 이미지에 렌더링한다."""
    rendered = QImage(overlay.size(), QImage.Format.Format_ARGB32)
    rendered.fill(Qt.GlobalColor.transparent)
    overlay.render(rendered)
    return rendered


@pytest.mark.usefixtures("preparedOverlay")
@pytest.mark.parametrize("overlayVisible", (False, True), ids=("hidden", "shown"))
def test_start_creates_visible_tray_icon_with_context_menu(
    systemTray: SystemTray,
    trayIcons: list[QSystemTrayIcon],
    mainWindow: MainWindow,
    overlayVisible: bool,
) -> None:
    """트레이 아이콘, 우클릭 메뉴 구성과 오버레이의 초기 상태를 확인한다."""
    if overlayVisible:
        mainWindow.showOverlay()
    assert systemTray.start()

    (icon,) = trayIcons
    assert isinstance(icon, QSystemTrayIcon)
    assert icon.isVisible()
    assert not icon.icon().isNull()
    assert icon.toolTip() == mainWindow.windowTitle()
    menu = icon.contextMenu()
    assert isinstance(menu, QMenu)
    assert [None if action.isSeparator() else action.text() for action in menu.actions()] == [
        "메인 창 열기",
        "설정",
        None,
        "오버레이 표시",
        "오버레이 숨기기",
        None,
        "지금 뉴스 보기",
        "뉴스 표시 일시정지",
        "뉴스 표시 재개",
        None,
        "앱 종료",
    ]
    assert _findAction(menu, "메인 창 열기").isEnabled()
    assert _findAction(menu, "설정").isEnabled()
    assert _findAction(menu, "앱 종료").isEnabled()
    assert _findAction(menu, "오버레이 표시").isEnabled() == (not overlayVisible)
    assert _findAction(menu, "오버레이 숨기기").isEnabled() == overlayVisible
    assert not _findAction(menu, "지금 뉴스 보기").isEnabled()
    assert not mainWindow.isNewsDisplayPaused()
    assert _findAction(menu, "뉴스 표시 일시정지").isEnabled()
    assert not _findAction(menu, "뉴스 표시 재개").isEnabled()


def test_recent_news_uses_one_dialog_and_opens_without_live_article_event(
    qtApp: QApplication,
    mainWindow: MainWindow,
    trayIcons: list[QSystemTrayIcon],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """트레이 목록을 실제로 열고 새 저장, 원문 이동과 정리를 확인한다."""
    store = RecentNewsStore(tmp_path / "recent_news.json")
    article = NextItem(
        id="0123456789abcdef",
        category="life",
        title="지나간 기사",
        url="https://example.com/news/history",
        frames_url="/frames/0123456789abcdef/",
    )
    openedUrls: list[str] = []

    def openUrl(url: str) -> bool:
        openedUrls.append(url)
        return True

    monkeypatch.setattr(news_card, "openArticle", openUrl)
    tray = SystemTray(qtApp, mainWindow, recentNews=store)
    opened = QSignalSpy(mainWindow.newsArticleOpened)
    mainWindow.hide()
    try:
        assert tray.start()
        (icon,) = trayIcons
        menu = icon.contextMenu()
        assert menu is not None
        action = _findAction(menu, "최근 본 뉴스")
        action.trigger()
        (dialog,) = (
            widget for widget in qtApp.topLevelWidgets() if isinstance(widget, RecentNewsDialog)
        )
        assert dialog.parentWidget() is None
        assert dialog.isVisible() and not mainWindow.isVisible()
        rows = dialog.findChild(QListWidget, "recentNewsList")
        assert rows is not None and rows.count() == 0

        store.recordArticle(article)
        mainWindow.recentNewsChanged.emit()
        assert rows.count() == 1

        mainWindow.show()
        mainWindow.showMinimized()
        qtApp.processEvents()
        assert mainWindow.isMinimized() and dialog.isVisible() and not dialog.isMinimized()
        action.trigger()
        openedDialogs = [
            widget for widget in qtApp.topLevelWidgets() if isinstance(widget, RecentNewsDialog)
        ]
        assert openedDialogs == [dialog]
        assert mainWindow.isMinimized() and dialog.isVisible()

        openButton = dialog.findChild(QPushButton, "openRecentNews")
        assert openButton is not None
        openButton.click()
        assert openedUrls == [article.url]
        assert opened.count() == 0

        tray.stop()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        assert not isValid(dialog)
    finally:
        tray.stop()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.mark.parametrize(
    ("outcome", "expectedMessage"),
    (
        (ManualRequestOutcome.NO_NEWS, "지금 표시할 뉴스가 없습니다."),
        (
            ManualRequestOutcome.REQUEST_FAILED,
            "뉴스를 불러오지 못했습니다. 잠시 후 다시 시도해 주세요.",
        ),
        (
            ManualRequestOutcome.IMAGE_UNAVAILABLE,
            "뉴스 이미지를 불러오지 못했습니다. 잠시 후 다시 시도해 주세요.",
        ),
    ),
    ids=("no-news", "request-failed", "image-unavailable"),
)
def test_news_action_follows_scheduler_and_forwards_manual_feedback(
    qtApp: QApplication,
    mainWindow: MainWindow,
    trayIcons: list[QSystemTrayIcon],
    outcome: ManualRequestOutcome,
    expectedMessage: str,
) -> None:
    """메뉴에서 즉시 조회하고 트레이가 열린 동안에만 결과 안내를 전달한다."""
    schedule = ControlledNewsRequest()
    tray = SystemTray(qtApp, mainWindow, scheduler=schedule)
    try:
        assert tray.start()
        (icon,) = trayIcons
        menu = icon.contextMenu()
        assert isinstance(menu, QMenu)
        action = _findAction(menu, "지금 뉴스 보기")
        assert not action.isEnabled()

        schedule.isAvailable = True
        schedule.requestAvailabilityChanged.emit()
        assert action.isEnabled()
        action.trigger()
        action.trigger()
        assert schedule.requests == 1 and not action.isEnabled()

        schedule.manualRequestFinishedWithoutDisplay.emit(outcome)
        assert icon.messages == [("지금 뉴스 보기", expectedMessage)]
        tray.stop()
        schedule.manualRequestFinishedWithoutDisplay.emit(outcome)
        assert len(icon.messages) == 1
    finally:
        tray.stop()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.mark.parametrize("useWindowIcon", (True, False), ids=("window", "application"))
def test_start_reuses_existing_app_icon(
    qtApp: QApplication,
    systemTray: SystemTray,
    trayIcons: list[QSystemTrayIcon],
    mainWindow: MainWindow,
    useWindowIcon: bool,
) -> None:
    """메인 창이나 애플리케이션에 설정된 아이콘을 트레이에서도 사용한다."""
    pixmap = QPixmap(16, 16)
    pixmap.fill(Qt.GlobalColor.red)
    appIcon = QIcon(pixmap)
    iconOwner = mainWindow if useWindowIcon else qtApp
    previousIcon = iconOwner.windowIcon()
    iconOwner.setWindowIcon(appIcon)
    try:
        assert systemTray.start()
        assert trayIcons[0].icon().cacheKey() == appIcon.cacheKey()
    finally:
        iconOwner.setWindowIcon(previousIcon)


def test_open_action_restores_the_existing_main_window(
    systemTray: SystemTray, trayIcons: list[QSystemTrayIcon], mainWindow: MainWindow
) -> None:
    """열기 메뉴가 기존 메인 창과 오버레이 인스턴스를 재사용하는지 확인한다."""
    assert systemTray.start()
    mainWindow.show()
    overlay = mainWindow.overlayWindow
    mainWindow.close()
    assert mainWindow.isHidden()

    menu = trayIcons[0].contextMenu()
    assert menu is not None
    _findAction(menu, "메인 창 열기").trigger()

    assert mainWindow.isVisible()
    assert mainWindow.overlayWindow is overlay


def test_settings_action_requests_settings_without_opening_main_window(
    systemTray: SystemTray, trayIcons: list[QSystemTrayIcon], mainWindow: MainWindow
) -> None:
    """숨겨진 메인 창을 열지 않고 트레이에서 설정 열기를 요청한다."""
    assert systemTray.start()
    mainWindow.show()
    assert mainWindow.close()
    settingsRequests = QSignalSpy(systemTray.settingsRequested)
    menu = trayIcons[0].contextMenu()
    assert menu is not None

    _findAction(menu, "설정").trigger()

    assert settingsRequests.count() == 1
    assert mainWindow.isHidden()


def test_double_click_opens_hidden_or_minimized_main_window(
    systemTray: SystemTray, trayIcons: list[QSystemTrayIcon], mainWindow: MainWindow
) -> None:
    """한 번 클릭한 경우는 유지하고 더블클릭 시 숨김과 최소화를 복원한다."""
    assert systemTray.start()
    icon = trayIcons[0]
    icon.activated.emit(QSystemTrayIcon.ActivationReason.Trigger)
    assert mainWindow.isHidden()

    icon.activated.emit(QSystemTrayIcon.ActivationReason.DoubleClick)
    assert mainWindow.isVisible()

    mainWindow.showMinimized()
    assert mainWindow.isMinimized()
    icon.activated.emit(QSystemTrayIcon.ActivationReason.DoubleClick)
    assert mainWindow.isVisible()
    assert not mainWindow.isMinimized()


@pytest.mark.usefixtures("preparedOverlay")
def test_opening_menu_refreshes_actions_after_external_overlay_changes(
    systemTray: SystemTray, trayIcons: list[QSystemTrayIcon], mainWindow: MainWindow
) -> None:
    """다른 경로로 오버레이 상태가 바뀌면 메뉴를 열 때 동작을 갱신한다."""
    assert systemTray.start()
    menu = trayIcons[0].contextMenu()
    assert menu is not None
    showAction = _findAction(menu, "오버레이 표시")
    hideAction = _findAction(menu, "오버레이 숨기기")

    mainWindow.showOverlay()
    menu.popup(QPoint(10, 10))
    assert menu.isVisible()
    assert not showAction.isEnabled()
    assert hideAction.isEnabled()
    menu.hide()

    mainWindow.hideOverlay()
    menu.popup(QPoint(10, 10))
    assert menu.isVisible()
    assert showAction.isEnabled()
    assert not hideAction.isEnabled()
    menu.hide()


def test_overlay_actions_preserve_the_existing_overlay_in_the_background(
    systemTray: SystemTray,
    trayIcons: list[QSystemTrayIcon],
    mainWindow: MainWindow,
    tmp_path: Path,
) -> None:
    """백그라운드에서 표시와 숨기기를 반복해도 오버레이의 설정과 이미지가 보존된다."""
    imagePath = tmp_path / "overlay.png"
    image = _writeOverlayImage(imagePath)
    assert systemTray.start()
    mainWindow.show()
    mainWindow.close()
    assert mainWindow.isHidden()
    menu = trayIcons[0].contextMenu()
    assert menu is not None
    showAction = _findAction(menu, "오버레이 표시")
    hideAction = _findAction(menu, "오버레이 숨기기")
    overlay = mainWindow.overlayWindow
    assert not showAction.isEnabled() and not hideAction.isEnabled()
    overlay.setImage(imagePath)
    assert showAction.isEnabled() and not hideAction.isEnabled()
    flags = overlay.windowFlags()

    for _ in range(3):
        showAction.trigger()
        assert overlay.isVisible()
        assert mainWindow.isHidden()
        assert mainWindow.overlayWindow is overlay
        assert overlay.windowFlags() == flags
        assert overlay.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        assert overlay.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        assert overlay.focusPolicy() == Qt.FocusPolicy.NoFocus
        assert _renderOverlay(overlay) == image
        assert not showAction.isEnabled()
        assert hideAction.isEnabled()

        hideAction.trigger()
        assert overlay.isHidden()
        assert mainWindow.isHidden()
        assert showAction.isEnabled()
        assert not hideAction.isEnabled()

    overlay.clearFrame()
    assert not showAction.isEnabled() and not hideAction.isEnabled()
    assert trayIcons[0].isVisible()


def test_hiding_scheduled_news_from_tray_marks_it_shown_once(
    systemTray: SystemTray,
    trayIcons: list[QSystemTrayIcon],
    mainWindow: MainWindow,
    overlayImagePath: Path,
) -> None:
    """트레이에서 표시 중인 기사를 숨기면 한 번만 본 기사로 처리한다."""
    assert systemTray.start()
    menu = trayIcons[0].contextMenu()
    assert menu is not None
    hideAction = _findAction(menu, "오버레이 숨기기")
    ended = QSignalSpy(mainWindow.newsDisplayEnded)
    frameDir = overlayImagePath.parent
    article = NextItem(
        id=frameDir.name,
        category="life",
        title="표시 중인 기사",
        url="https://example.com/news/current",
        frames_url=f"/frames/{frameDir.name}/",
    )
    assert mainWindow.showNewsArticle(frameDir, article)
    assert mainWindow.overlayWindow.isVisible() and hideAction.isEnabled()

    hideAction.trigger()
    assert mainWindow.overlayWindow.isHidden() and not hideAction.isEnabled()
    hideAction.trigger()

    assert ended.count() == 1 and ended.at(0) == [article, True]


@pytest.mark.usefixtures("preparedOverlay")
@pytest.mark.parametrize("overlayVisible", (False, True), ids=("hidden", "shown"))
def test_news_actions_pause_and_resume_independently_of_window_visibility(
    systemTray: SystemTray,
    trayIcons: list[QSystemTrayIcon],
    mainWindow: MainWindow,
    overlayVisible: bool,
) -> None:
    """백그라운드에서 중복 요청과 오버레이 제어에 관계없이 뉴스 상태를 유지한다."""
    assert systemTray.start()
    mainWindow.show()
    if overlayVisible:
        mainWindow.showOverlay()
    mainWindow.close()
    overlay = mainWindow.overlayWindow
    menu = trayIcons[0].contextMenu()
    assert menu is not None
    pauseAction = _findAction(menu, "뉴스 표시 일시정지")
    resumeAction = _findAction(menu, "뉴스 표시 재개")

    pauseAction.trigger()
    assert mainWindow.isNewsDisplayPaused()
    assert not pauseAction.isEnabled()
    assert resumeAction.isEnabled()
    assert mainWindow.isHidden()
    assert overlay.isVisible() == overlayVisible

    mainWindow.pauseNewsDisplay()
    assert mainWindow.isNewsDisplayPaused()
    _findAction(menu, "메인 창 열기").trigger()
    assert mainWindow.isVisible()
    assert mainWindow.isNewsDisplayPaused()
    assert mainWindow.close()
    assert mainWindow.isHidden()
    assert mainWindow.isNewsDisplayPaused()
    assert overlay.isVisible() == overlayVisible

    overlayAction = "오버레이 숨기기" if overlayVisible else "오버레이 표시"
    _findAction(menu, overlayAction).trigger()
    assert overlay.isVisible() == (not overlayVisible)
    assert mainWindow.isNewsDisplayPaused()
    assert resumeAction.isEnabled()

    resumeAction.trigger()
    assert not mainWindow.isNewsDisplayPaused()
    assert pauseAction.isEnabled()
    assert not resumeAction.isEnabled()
    assert overlay.isVisible() == (not overlayVisible)
    assert mainWindow.isHidden()

    mainWindow.resumeNewsDisplay()
    assert not mainWindow.isNewsDisplayPaused()
    assert mainWindow.overlayWindow is overlay
    assert trayIcons[0].isVisible()


def test_opening_menu_refreshes_actions_after_external_news_pause_and_resume(
    systemTray: SystemTray, trayIcons: list[QSystemTrayIcon], mainWindow: MainWindow
) -> None:
    """다른 경로로 뉴스 상태가 바뀌면 현재 상태에 맞게 메뉴를 갱신한다."""
    mainWindow.pauseNewsDisplay()
    assert systemTray.start()
    menu = trayIcons[0].contextMenu()
    assert menu is not None
    pauseAction = _findAction(menu, "뉴스 표시 일시정지")
    resumeAction = _findAction(menu, "뉴스 표시 재개")
    assert not pauseAction.isEnabled()
    assert resumeAction.isEnabled()

    mainWindow.resumeNewsDisplay()
    menu.popup(QPoint(10, 10))
    assert menu.isVisible()
    assert pauseAction.isEnabled()
    assert not resumeAction.isEnabled()
    menu.hide()

    mainWindow.pauseNewsDisplay()
    menu.popup(QPoint(10, 10))
    assert menu.isVisible()
    assert not pauseAction.isEnabled()
    assert resumeAction.isEnabled()
    menu.hide()


def test_paused_news_updates_keep_the_current_image_until_a_new_update(
    mainWindow: MainWindow, tmp_path: Path
) -> None:
    """정지 중 요청은 건너뛰고 재개 후 새 갱신부터 이미지를 바꾼다."""
    firstPath = tmp_path / "first.png"
    skippedPath = tmp_path / "skipped.png"
    nextPath = tmp_path / "next.png"
    missingPath = tmp_path / "missing.png"
    firstImage = _writeOverlayImage(firstPath)
    _writeOverlayImage(skippedPath, Qt.GlobalColor.green)
    nextImage = _writeOverlayImage(nextPath, Qt.GlobalColor.blue)
    overlay = mainWindow.overlayWindow

    assert mainWindow.updateNewsImage(firstPath)
    assert overlay.isHidden()
    mainWindow.showOverlay()
    assert _renderOverlay(overlay) == firstImage

    mainWindow.pauseNewsDisplay()
    assert not mainWindow.updateNewsImage(skippedPath)
    assert not mainWindow.updateNewsImage(missingPath)
    assert overlay.isVisible()
    assert _renderOverlay(overlay) == firstImage

    mainWindow.resumeNewsDisplay()
    assert overlay.isVisible()
    assert _renderOverlay(overlay) == firstImage
    with pytest.raises(FileNotFoundError):
        mainWindow.updateNewsImage(missingPath)
    assert _renderOverlay(overlay) == firstImage

    mainWindow.hideOverlay()
    assert mainWindow.updateNewsImage(nextPath)
    assert overlay.isHidden()
    mainWindow.showOverlay()
    assert _renderOverlay(overlay) == nextImage


@pytest.mark.usefixtures("preparedOverlay")
def test_quit_action_cleans_up_while_news_is_paused(
    qtApp: QApplication,
    systemTray: SystemTray,
    trayIcons: list[QSystemTrayIcon],
    mainWindow: MainWindow,
) -> None:
    """일시정지 상태에서도 트레이로 앱을 종료하고 다음 창은 기본 상태로 시작한다."""
    assert systemTray.start()
    mainWindow.showOverlay()
    overlay = mainWindow.overlayWindow
    closeEvents = CloseEventCounter(overlay)
    icon = trayIcons[0]
    menu = icon.contextMenu()
    assert menu is not None
    _findAction(menu, "뉴스 표시 일시정지").trigger()
    assert mainWindow.isNewsDisplayPaused()
    assert overlay.isVisible()
    assert mainWindow.isHidden()

    assert _runUntilQuit(qtApp, _findAction(menu, "앱 종료").trigger) == 0
    assert overlay.isHidden()
    assert closeEvents.count == 1
    assert not icon.isVisible()
    assert qtApp.quitOnLastWindowClosed()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not isValid(icon)
    assert not isValid(menu)

    nextWindow = MainWindow()
    try:
        assert not nextWindow.isNewsDisplayPaused()
    finally:
        nextWindow.close()


def test_closing_main_window_preserves_background_loop_and_overlay_image(
    qtApp: QApplication,
    systemTray: SystemTray,
    trayIcons: list[QSystemTrayIcon],
    mainWindow: MainWindow,
    tmp_path: Path,
) -> None:
    """메인 창 닫기 후에도 이벤트 루프, 트레이와 오버레이 이미지가 유지된다."""
    imagePath = tmp_path / "overlay.png"
    image = _writeOverlayImage(imagePath)

    assert systemTray.start()
    assert not qtApp.quitOnLastWindowClosed()
    mainWindow.show()
    overlay = mainWindow.overlayWindow
    overlay.setImage(imagePath)
    mainWindow.showOverlay()
    states: list[tuple[bool, bool, bool, QImage]] = []

    def captureState() -> None:
        """메인 창을 닫은 다음 이벤트 처리 시점에 화면 상태를 기록한다."""
        states.append(
            (
                mainWindow.isHidden(),
                trayIcons[0].isVisible(),
                overlay.isVisible(),
                _renderOverlay(overlay),
            )
        )
        qtApp.exit(0)

    def closeMainWindow() -> None:
        """메인 창을 닫고 다음 이벤트 처리 시점까지 대기한다."""
        mainWindow.close()
        QTimer.singleShot(0, captureState)

    assert _runUntilQuit(qtApp, closeMainWindow) == 0
    assert states == [(True, True, True, image)]
    assert overlay.isHidden()
    assert not trayIcons[0].isVisible()


@pytest.mark.usefixtures("preparedOverlay")
@pytest.mark.parametrize(
    ("mainWindowVisible", "overlayVisible"),
    (
        pytest.param(True, True, id="main-open-overlay-shown"),
        pytest.param(False, True, id="main-hidden-overlay-shown"),
        pytest.param(False, False, id="main-hidden-overlay-hidden"),
    ),
)
def test_quit_action_exits_and_cleans_up_tray_and_overlay(
    qtApp: QApplication,
    systemTray: SystemTray,
    trayIcons: list[QSystemTrayIcon],
    mainWindow: MainWindow,
    mainWindowVisible: bool,
    overlayVisible: bool,
) -> None:
    """종료 메뉴가 앱을 종료하고 오버레이와 트레이 리소스를 한 번 정리한다."""
    assert systemTray.start()
    if mainWindowVisible:
        mainWindow.show()
    mainWindow.showOverlay()
    overlay = mainWindow.overlayWindow
    assert overlay.isVisible()
    if not overlayVisible:
        mainWindow.hideOverlay()
    assert overlay.isVisible() == overlayVisible
    closeEvents = CloseEventCounter(overlay)
    icon = trayIcons[0]
    menu = icon.contextMenu()
    assert menu is not None

    assert _runUntilQuit(qtApp, _findAction(menu, "앱 종료").trigger) == 0

    assert overlay.isHidden()
    assert closeEvents.count == 1
    assert not icon.isVisible()
    assert qtApp.quitOnLastWindowClosed()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not isValid(icon)
    assert not isValid(menu)


@pytest.mark.usefixtures("preparedOverlay")
def test_unsupported_system_tray_keeps_normal_close_and_overlay_cleanup(
    qtApp: QApplication,
    systemTray: SystemTray,
    trayIcons: list[QSystemTrayIcon],
    mainWindow: MainWindow,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """트레이가 없으면 경고를 남기고 메인 창을 닫을 때 앱을 종료한다."""
    monkeypatch.setattr(tray_menu.QSystemTrayIcon, "isSystemTrayAvailable", lambda: False)
    with caplog.at_level(logging.WARNING, logger=tray_menu.__name__):
        assert not systemTray.start()

    assert (tray_menu.__name__, logging.WARNING) in {
        (record.name, record.levelno) for record in caplog.records
    }
    assert not trayIcons
    assert qtApp.quitOnLastWindowClosed()
    mainWindow.show()
    mainWindow.showOverlay()
    assert mainWindow.overlayWindow.isVisible()
    closeEvents = CloseEventCounter(mainWindow.overlayWindow)

    assert _runUntilQuit(qtApp, mainWindow.close) == 0
    assert mainWindow.isHidden()
    assert mainWindow.overlayWindow.isHidden()
    assert closeEvents.count == 1


@pytest.mark.usefixtures("preparedOverlay")
def test_failed_tray_start_cleans_up_partial_resources_and_keeps_normal_close(
    qtApp: QApplication,
    systemTray: SystemTray,
    trayIcons: list[QSystemTrayIcon],
    mainWindow: MainWindow,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """표시 도중 실패하면 생성된 아이콘과 메뉴를 정리하고 일반 종료를 유지한다."""
    showIcon = tray_menu.QSystemTrayIcon.show
    createdMenus: list[QMenu] = []

    def failShow(icon: QSystemTrayIcon) -> Never:
        """아이콘을 표시한 직후 초기화 오류를 재현한다."""
        showIcon(icon)
        menu = icon.contextMenu()
        assert menu is not None
        createdMenus.append(menu)
        raise RuntimeError("트레이 표시 오류")

    monkeypatch.setattr(tray_menu.QSystemTrayIcon, "show", failShow)
    with caplog.at_level(logging.WARNING, logger=tray_menu.__name__):
        assert not systemTray.start()

    (icon,) = trayIcons
    (menu,) = createdMenus
    assert (tray_menu.__name__, logging.WARNING) in {
        (record.name, record.levelno) for record in caplog.records
    }
    assert not icon.isVisible()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not isValid(icon)
    assert not isValid(menu)
    assert qtApp.quitOnLastWindowClosed()
    mainWindow.show()
    mainWindow.showOverlay()
    assert mainWindow.overlayWindow.isVisible()

    assert _runUntilQuit(qtApp, mainWindow.close) == 0
    assert mainWindow.overlayWindow.isHidden()


def test_repeated_start_and_stop_do_not_duplicate_tray_resources(
    qtApp: QApplication, systemTray: SystemTray, trayIcons: list[QSystemTrayIcon]
) -> None:
    """시작과 정리를 반복해도 한 번에 아이콘과 메뉴를 하나씩 유지한다."""
    for instanceCount in (1, 2):
        assert systemTray.start()
        assert systemTray.start()
        assert len(trayIcons) == instanceCount
        icon = trayIcons[-1]
        menu = icon.contextMenu()
        assert menu is not None

        systemTray.stop()
        systemTray.stop()

        assert not icon.isVisible()
        assert qtApp.quitOnLastWindowClosed()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        assert not isValid(icon)
        assert not isValid(menu)


@pytest.mark.usefixtures("preparedOverlay")
def test_stopped_tray_disconnects_overlay_updates(
    systemTray: SystemTray,
    trayIcons: list[QSystemTrayIcon],
    mainWindow: MainWindow,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """메뉴를 삭제한 뒤에도 오버레이를 제어하고 새 메뉴로 다시 연결할 수 있다."""
    errors: list[BaseException] = []
    monkeypatch.setattr(sys, "excepthook", lambda _, error, __: errors.append(error))

    assert systemTray.start()
    menu = trayIcons[-1].contextMenu()
    assert menu is not None
    systemTray.stop()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not isValid(menu)

    mainWindow.showOverlay()
    assert mainWindow.overlayWindow.isVisible()
    mainWindow.setFullscreen(True)
    assert mainWindow.overlayWindow.isHidden()
    assert errors == []

    assert systemTray.start()
    newMenu = trayIcons[-1].contextMenu()
    assert newMenu is not None
    showAction = _findAction(newMenu, "오버레이 표시")
    hideAction = _findAction(newMenu, "오버레이 숨기기")
    assert not showAction.isEnabled() and hideAction.isEnabled()
    mainWindow.setFullscreen(False)
    assert mainWindow.overlayWindow.isVisible()
    assert not showAction.isEnabled() and hideAction.isEnabled()
    mainWindow.hideOverlay()
    assert showAction.isEnabled() and not hideAction.isEnabled()
    assert errors == []
