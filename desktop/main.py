"""데스크톱 앱의 실행 진입점."""

import sys

from PySide6.QtWidgets import QApplication

from desktop.main_window import MainWindow


def main() -> int:
    """메인 창을 표시하고 Qt 이벤트 루프의 종료 코드를 반환한다."""
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
