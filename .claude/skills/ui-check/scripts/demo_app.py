"""화면 점검용 앱. 사용자의 앱과 동시에 켜도 서로 영향을 주지 않음.

설정·캐시·기록은 임시 폴더를 쓰고, 재생 감지·온라인 검색·전역 단축키·자동 실행 등록·트레이는 끈다.
다른 창의 입력을 빼앗지 않도록 포커스 없이 표시하고, 정한 시간이 지나면 스스로 끝난다.
설정이 바뀔 때마다 결과를 확인할 수 있도록 임시 폴더의 위치를 첫 줄에 출력한다.

  python .claude/skills/ui-check/scripts/demo_app.py welcome            # 처음 실행한 상태
  python .claude/skills/ui-check/scripts/demo_app.py settings --lang en --theme light --seconds 60
"""
import argparse
import sys
import tempfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QWidget

from src import config, log
from src.lyrics import cache
from src.ui import theme

_PAGES = ("welcome", "now_playing", "library", "settings", "themes", "help")
_SONGS = (("새벽 산책", "모래시계"), ("Paper Lanterns", "Mira Holt"), ("夜の観覧車", "みなと"))


def _isolate() -> Path:
    """사용자의 파일 대신 임시 폴더를 쓰게 함"""
    folder = Path(tempfile.mkdtemp(prefix="lyrics-ui-check-"))
    config.CONFIG_PATH, cache.CACHE_PATH, log.LOG_PATH = folder / "config.json", folder / "cache.db", folder / "app.log"
    return folder


def _show_quietly(window: QWidget):
    """사용자가 입력 중인 창의 포커스를 빼앗지 않고 표시"""
    window.setAttribute(Qt.WA_ShowWithoutActivating)
    window.setWindowFlag(Qt.WindowDoesNotAcceptFocus)
    theme.paint_title_bar(window)   # 창 종류를 바꾸면 제목 표시줄의 색이 사라짐
    window.show()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("page", choices=_PAGES)
    parser.add_argument("--lang", choices=("ko", "en", "ja"), default="ko")
    parser.add_argument("--theme", default="green", help="overlay_colors.PRESETS의 이름")
    parser.add_argument("--seconds", type=int, default=120)
    args = parser.parse_args()
    folder = _isolate()

    from src import app as app_module
    from src.i18n import I18n
    from src.ui import dialogs, fonts, settings_page
    from src.ui.overlay_colors import PRESETS

    for module in (app_module, settings_page):
        module.set_startup_registry = lambda *_: None
    dialogs.AppDialog.bring_to_front = _show_quietly

    qt = QApplication([])
    qt.setQuitOnLastWindowClosed(False)
    qt.setApplicationName("Lyrics UI Check")
    qt.setWindowIcon(theme.app_icon())
    cfg = config.AppConfig(language=args.lang, welcome_done=args.page != "welcome")
    cfg.overlay.theme = PRESETS[args.theme]
    I18n.instance().set_language(args.lang)
    fonts.install(qt)
    for title, artist in _SONGS:
        cache.put(f"{artist}::{title}".lower(), "lrclib", "[00:01.00]♪", None)

    controller = app_module.AppController(cfg)
    controller._fetcher.shutdown()
    controller._fetcher = mock.Mock()   # 온라인 검색을 하지 않음
    controller._tray.show = controller._tray.notify = lambda *_: None
    controller._hotkeys.register_all = lambda *_: None
    controller._gsmtc_thread.start = lambda: None
    controller.start()
    if args.page != "welcome":
        window = controller._main_window.window()
        window._switch_page(args.page)
        _show_quietly(window)
    print(folder, flush=True)
    QTimer.singleShot(args.seconds * 1000, qt.quit)
    qt.exec()


if __name__ == "__main__":
    main()
