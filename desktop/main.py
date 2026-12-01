"""데스크톱 앱의 실행 진입점."""

import argparse
import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication

from desktop.main_window import MainWindow
from desktop.settings.settings_store import loadSettings
from desktop.system.do_not_disturb import FullscreenMonitor
from desktop.system.hotkeys import HotkeyManager
from desktop.widgets.tray_menu import SystemTray


def main() -> int:
    """메인 창, 트레이와 전역 단축키를 준비하고 Qt 이벤트 루프를 실행한다."""
    parser = argparse.ArgumentParser(description="뉴스 시각화 데스크톱 앱")
    parser.add_argument("--frames-dir", type=Path, help="실행 시 표시할 로컬 PNG 프레임 폴더")
    args, qtArgs = parser.parse_known_args()
    app = QApplication([sys.argv[0], *qtArgs])
    settings = loadSettings()
    window = MainWindow()
    tray = SystemTray(app, window)
    tray.start()
    hotkey = HotkeyManager(app, settings.toggle_hotkey, window.toggleOverlay)
    hotkey.register()
    fullscreenMonitor = FullscreenMonitor(app)
    fullscreenMonitor.fullscreenChanged.connect(window.setFullscreen)
    window.show()
    fullscreenMonitor.start()
    if args.frames_dir is not None and window.updateNewsFrames(args.frames_dir):
        window.showInitialOverlay()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
