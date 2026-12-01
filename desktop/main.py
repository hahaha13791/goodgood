"""데스크톱 앱의 실행 진입점."""

import sys

from PySide6.QtWidgets import QApplication

from desktop.main_window import MainWindow
from desktop.settings.settings_store import loadSettings
from desktop.system.fullscreen_monitor import FullscreenMonitor
from desktop.system.hotkeys import HotkeyManager
from desktop.widgets.tray_menu import SystemTray


def main() -> int:
    """메인 창, 트레이와 전역 단축키를 준비하고 Qt 이벤트 루프를 실행한다."""
    app = QApplication(sys.argv)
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
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
