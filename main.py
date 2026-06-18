"""Lyrics Overlay — 진입점"""
import sys
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import Qt

from src.config import load_config
from src.i18n import I18n
from src.app import AppController


def main():
    # 고DPI 지원
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("Lyrics Overlay")
    app.setApplicationVersion("0.1.0")

    config = load_config()
    # UI 생성 전에 저장된 언어 적용
    I18n.instance().set_language(config.language)
    controller = AppController(config)
    controller.start()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
