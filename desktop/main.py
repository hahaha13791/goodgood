"""데스크톱 앱의 실행 진입점."""

import argparse
import json
import logging
import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication

from desktop.feed.recent_news import RecentNewsStore
from desktop.feed.scheduler import NewsScheduler
from desktop.main_window import MainWindow
from desktop.settings.settings_store import loadSettings
from desktop.system.do_not_disturb import FullscreenMonitor
from desktop.system.hotkeys import HotkeyManager
from desktop.widgets.tray_menu import SystemTray
from shared.config import SERVER_URL
from shared.mock import MOCK_SERVER_URL
from shared.schemas import NextItem

_MOCK_DIR = Path(__file__).resolve().parents[1] / "shared" / "mock"


def main() -> int:
    """메인 창, 트레이와 전역 단축키를 준비하고 Qt 이벤트 루프를 실행한다."""
    parser = argparse.ArgumentParser(description="뉴스 시각화 데스크톱 앱")
    parser.add_argument(
        "--server-url",
        default=SERVER_URL,
        help=f"뉴스와 상태를 조회할 서버 주소 (목업: {MOCK_SERVER_URL})",
    )
    demo = parser.add_mutually_exclusive_group()
    demo.add_argument("--frames-dir", type=Path, help="실행 시 표시할 로컬 PNG 프레임 폴더")
    demo.add_argument("--mock-article", help="프레임과 뉴스 카드를 시연할 목업 기사 ID")
    args, qtArgs = parser.parse_known_args()
    logging.basicConfig(format="%(asctime)s %(levelname)s [%(name)s] %(message)s")
    article = None
    framesDir = args.frames_dir
    if args.mock_article is not None:
        try:
            article = _loadMockArticle(args.mock_article)
        except (OSError, ValueError) as error:
            parser.error(str(error))
        framesDir = _MOCK_DIR / "frames" / Path(article.frames_url).name
    app = QApplication([sys.argv[0], *qtArgs])
    settings = loadSettings()
    recentNews = RecentNewsStore()
    window = MainWindow(settings, serverUrl=args.server_url, recentNews=recentNews)
    scheduler = NewsScheduler(window, args.server_url) if framesDir is None else None
    tray = SystemTray(app, window, scheduler=scheduler, recentNews=recentNews)
    tray.settingsRequested.connect(window.showSettings)
    tray.start()
    hotkey = HotkeyManager(app, settings.toggle_hotkey, window.toggleOverlay)
    hotkey.register()
    fullscreenMonitor = FullscreenMonitor(app)
    fullscreenMonitor.foregroundChanged.connect(window.setForegroundState)
    fullscreenMonitor.setIdleDetectionEnabled(settings.idle_detection_enabled)
    window.idleDetectionEnabledChanged.connect(fullscreenMonitor.setIdleDetectionEnabled)
    # 메인 창이 포커스를 받기 전에 사용 중인 앱을 한 번 확인한다.
    fullscreenMonitor.start()
    window.show()
    if scheduler is not None:
        app.aboutToQuit.connect(scheduler.stop)
        scheduler.start()
    elif framesDir is not None and window.updateNewsFrames(framesDir, article):
        window.showInitialOverlay()
    return app.exec()


def _loadMockArticle(articleId: str) -> NextItem:
    """공유 목업에서 시연할 기사를 찾아 공통 스키마로 검증한다."""
    data = json.loads((_MOCK_DIR / "next_items.json").read_text(encoding="utf-8"))
    for item in data:
        if item.get("id") == articleId:
            return NextItem.model_validate(item)
    raise ValueError(f"해당 목업 기사 ID를 찾을 수 없습니다: {articleId}")


if __name__ == "__main__":
    raise SystemExit(main())
