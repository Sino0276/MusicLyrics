"""관리 창을 처음 열 때 만드는 층.

관리 창은 보통 닫혀 있으므로 앱을 켤 때 만들지 않는다. 창이 없는 동안 온 곡 정보와 안내는
마지막 것만 기억했다가 창을 만들 때 온 순서대로 넘긴다. 설정 값은 창이 만들어지면서 직접 읽는다.
"""
from operator import attrgetter
from typing import Callable

from src.media.base import PlaybackControls, RepeatMode, TrackInfo
from src.sync.engine import LyricState
from src.ui.main_window import MainWindow
from src.ui.undo_bar import Place

# 새 가사나 안내가 오면 필요 없어지는 것
_LYRICS = ("lyrics_view.load", "lyrics_view.show_message", "lyrics_view.set_translations",
           "lyrics_view.update_state")
# 곡이 바뀌면 필요 없어지는 것
_TRACK = ("update_now_playing", "clear_now_playing", "set_status", "set_thumbnail", *_LYRICS)


class MainWindowHost:
    def __init__(self, create: Callable[[], MainWindow]):
        self._create = create
        self._window: MainWindow | None = None
        self._waiting: dict[str, tuple] = {}   # 창을 만들면 넘길 것: MainWindow의 메서드 → 인자

    # ── 창 ───────────────────────────────────────────────────────────────

    def is_made(self) -> bool:
        """한 번이라도 열어 창이 만들어졌는지"""
        return self._window is not None

    def is_visible(self) -> bool:
        return self._window is not None and self._window.isVisible()

    def shows_lyrics(self) -> bool:
        """재생 중 화면이 보이는지"""
        return self._window is not None and self._window.shows_lyrics()

    def shows_library(self) -> bool:
        """가사 보관함 화면이 보이는지"""
        return self._window is not None and self._window.shows_library()

    def window(self) -> MainWindow:
        """관리 창. 아직 없으면 만들고 그동안 온 정보를 넘김"""
        if self._window is None:
            self._window = self._create()
            waiting, self._waiting = self._waiting, {}
            for method, args in waiting.items():
                self._call(method, args)
        return self._window

    def open(self, place: Place | None = None, page: str = ""):
        """창을 표시하고 맨 앞으로 가져옴. place가 있으면 그 설정이 있는 화면을, page가 있으면 그 화면을 보여 줌"""
        window = self.window()
        if place:
            window.show_place(place)
        elif page:
            window.show_page(page)
        window.show_restored()
        window.raise_()
        window.activateWindow()

    # ── 창이 없으면 기억해 둘 것 ─────────────────────────────────────────

    def update_now_playing(self, track: TrackInfo):
        self._keep("update_now_playing", track, replaces=_TRACK)

    def clear_now_playing(self, blocked_service: str = ""):
        self._keep("clear_now_playing", blocked_service, replaces=_TRACK)

    def set_status(self, message: str, after_flash: bool = False):
        self._keep("set_status", message, after_flash)

    def set_thumbnail(self, data: bytes):
        self._keep("set_thumbnail", data)

    def set_playing(self, playing: bool):
        self._keep("set_playing", playing)

    def set_controls(self, controls: PlaybackControls):
        """플레이어가 받아 주는 조작. 곡보다 먼저 오기도 하므로 곡이 바뀌어도 버리지 않음"""
        self._keep("set_controls", controls)

    def set_repeat(self, mode: RepeatMode):
        self._keep("set_repeat", mode)

    def set_service_warning(self, visible: bool):
        self._keep("set_service_warning", visible)

    def set_key_problems(self, problems: dict[str, str]):
        """번역 서비스 → 키의 문제"""
        self._keep("set_key_problems", problems)

    def set_can_undo(self, enabled: bool):
        self._keep("set_can_undo", enabled)

    def load_lyrics(self, texts: list[str], synced: bool):
        """가사 전체. 싱크 가사는 줄을 눌러 노래를 옮기거나 싱크를 맞출 수 있음"""
        self._keep("lyrics_view.load", texts, synced, replaces=_LYRICS)

    def show_lyrics_message(self, text: str, kind: str, hint: str = ""):
        """가사 대신 표시할 안내"""
        self._keep("lyrics_view.show_message", text, kind, hint, replaces=_LYRICS)

    def set_translations(self, translations: list[tuple]):
        self._keep("lyrics_view.set_translations", translations)

    def update_lyrics(self, state: LyricState):
        """현재 줄"""
        self._keep("lyrics_view.update_state", state)

    # ── 창이 없으면 할 일이 없는 것 ──────────────────────────────────────

    def sync_state(self):
        self._tell("sync_state")

    def apply_overlay_style(self):
        self._tell("apply_overlay_style")

    def set_can_undo_sync(self, enabled: bool):
        self._tell("set_can_undo_sync", enabled)

    def flash_status(self, message: str):
        self._tell("flash_status", message)

    def refresh_library(self, message: str):
        self._tell("refresh_library", message)

    def show_undo_message(self, text: str):
        self._tell("show_undo_message", text)

    def show_restored_setting(self, place: Place):
        self._tell("show_restored_setting", place)

    # ── 내부 ─────────────────────────────────────────────────────────────

    def _call(self, method: str, args: tuple):
        attrgetter(method)(self._window)(*args)

    def _tell(self, method: str, *args):
        """창이 있을 때만 전달"""
        if self._window is not None:
            self._call(method, args)

    def _keep(self, method: str, *args, replaces: tuple = ()):
        """창에 전달. 아직 없으면 기억하고, 이것으로 필요 없어진 이전 것은 버림"""
        if self._window is not None:
            self._call(method, args)
            return
        for old in (method, *replaces):
            self._waiting.pop(old, None)
        self._waiting[method] = args
