"""Lyrics Overlay — 진입점"""
import ctypes
import logging
import sys
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import Qt

from src import log
from src.config import load_config
from src.i18n import I18n
from src.app import AppController
from src.instance import (
    InstanceServer, acquire_instance_lock, exit_process, quit_running_instance, show_running_instance,
)
from src.ui import fonts
from src.ui.theme import app_icon
from src.updater import install_kind
from src.version import VERSION

# 재시작할 때 기존 앱이 완전히 끝나기를 기다리는 시간 (ms)
_RESTART_WAIT_MS = 3000


def _use_own_taskbar_icon():
    """작업 표시줄에서 Python 아이콘 대신 앱 아이콘을 쓰게 함. 실행 파일은 이미 자기 아이콘을 사용"""
    if not getattr(sys, "frozen", False):
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("LyricsOverlay")


def _environment() -> str:
    """오류의 원인을 찾을 때 필요한 앱과 PC의 버전"""
    windows = sys.getwindowsversion()
    python = ".".join(map(str, sys.version_info[:3]))
    return f"{VERSION} ({install_kind()}), Windows {windows.major}.{windows.minor}.{windows.build}, Python {python}"


def main():
    log.setup()
    logger = logging.getLogger("src.main")
    # 고DPI 지원
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    _use_own_taskbar_icon()
    app = QApplication(sys.argv)
    app.setWindowIcon(app_icon())
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("Lyrics Overlay")
    app.setApplicationVersion(VERSION)

    # --quit: 설치 프로그램이 파일을 바꾸거나 지우기 전에, 실행 중인 앱이 설정을 저장하고 끝나게 함
    if "--quit" in sys.argv:
        sys.exit(0 if quit_running_instance() else 1)
    # --restart: 기존 앱이 설정을 저장하고 끝난 뒤에 설정을 읽어 시작
    restarting = "--restart" in sys.argv
    if restarting and not quit_running_instance():
        sys.exit("실행 중인 앱이 종료되지 않아 시작하지 않았습니다.")
    # 이미 실행 중이면 두 개가 되지 않도록 그 앱의 관리 창만 열고 끝냄
    if not acquire_instance_lock(_RESTART_WAIT_MS if restarting else 0):
        logger.info("이미 실행 중이라 시작하지 않음")
        show_running_instance()
        sys.exit("이미 실행 중입니다.")

    logger.info("앱 시작: %s", _environment())
    config = load_config()
    # UI 생성 전에 저장된 언어 적용
    I18n.instance().set_language(config.language)
    fonts.install(app)
    controller = AppController(config)
    controller.start()
    if "--updated" in sys.argv:   # 업데이트를 마친 설치 파일이 붙임
        controller.notify_updated()
    server = InstanceServer(controller.quit, controller.show_main_window)  # 앱이 끝날 때까지 참조 유지

    code = app.exec()
    # 설정은 controller.quit()에서 이미 저장됨. 일반 종료는 진행 중인 온라인 검색이
    # 끝날 때까지(수십 초) 프로세스를 붙잡으므로 바로 끝냄
    logger.info("앱 종료")
    exit_process(code)


if __name__ == "__main__":
    main()
