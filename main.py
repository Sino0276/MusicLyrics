"""Lyrics Overlay — 진입점"""
import logging
import sys
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import Qt

from src import log
from src.config import load_config
from src.i18n import I18n
from src.app import AppController
from src.instance import InstanceServer, exit_process, quit_running_instance


def main():
    log.setup()
    logger = logging.getLogger("src.main")
    # 고DPI 지원
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("Lyrics Overlay")
    app.setApplicationVersion("0.1.0")

    # --restart: 기존 앱이 설정을 저장하고 끝난 뒤에 설정을 읽어 시작
    if "--restart" in sys.argv and not quit_running_instance():
        sys.exit("실행 중인 앱이 종료되지 않아 시작하지 않았습니다.")

    logger.info("앱 시작")
    config = load_config()
    # UI 생성 전에 저장된 언어 적용
    I18n.instance().set_language(config.language)
    controller = AppController(config)
    controller.start()
    server = InstanceServer(controller.quit)  # 앱이 끝날 때까지 참조 유지

    code = app.exec()
    # 설정은 controller.quit()에서 이미 저장됨. 일반 종료는 진행 중인 온라인 검색이
    # 끝날 때까지(수십 초) 프로세스를 붙잡으므로 바로 끝냄
    logger.info("앱 종료")
    exit_process(code)


if __name__ == "__main__":
    main()
