"""앱 컨트롤러 — 모든 컴포넌트를 연결하는 중앙 조율자.

신호 흐름:
  GsmtcWorker → track_changed → _on_track_changed → LyricsFetcher.fetch_async
  LyricsFetcher → lyrics_ready / plain_ready → SyncEngine.load_*
  QTimer(100ms) → _tick → SyncEngine.get_state → Overlay.update_state
"""
import logging
import os

from PySide6.QtCore import QObject, QRect, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication

from src import backup, config, log
from src.history import SettingsHistory
from src.i18n import I18n, tr

from src.config import AppConfig, repair_startup_registry, save_config, set_startup_registry
from src.media.base import PlaybackControls, RepeatMode, TrackInfo
from src.media.gsmtc import GsmtcWorker
from src.media.service_filter import UNKNOWN, YOUTUBE_MUSIC
from src.lyrics import cache as lyric_cache
from src.lyrics.candidates import CandidateSearch
from src.lyrics.fetcher import CHANGED, NOT_FOUND, SAVE_FAILED, UNAVAILABLE, LyricsFetcher
from src.lyrics.lrc_parser import LrcLine
from src.lyrics.translator import LyricsTranslator
from src.sync.engine import SyncEngine
from src.updater import INSTALLED, SOURCE, Updater, install_kind
from src.version import VERSION
from src.ui import looks, theme
from src.ui.overlay import NOTICE_MS, LyricsOverlay, offset_text
from src.ui.lyrics_picker import LyricsPicker
from src.ui.main_window import MainWindow
from src.ui.main_window_host import MainWindowHost
from src.ui.pause_hider import PauseHider
from src.ui.settings_page import provider_name
from src.ui.tray import SystemTray
from src.ui.undo_bar import Place, place_of
from src.ui.welcome import WelcomeDialog
from src.ui.hotkeys import HotkeyManager, display_name
from src.ui.library import confirm_refetch_chosen

_logger = logging.getLogger(__name__)

# 곡이 끝나기 이만큼 전에 다음 곡 검색을 준비 (초)
_PREPARE_BEFORE_END_SEC = 20
# 서버가 답하지 못했을 때 다시 찾기까지의 시간 (초). 거절한 서버에 부담을 주지 않게 점점 늘리고, 마지막 값을 되풀이
_RETRY_SEC = (30, 60, 120, 300)


class AppController(QObject):
    _cache_repaired = Signal(int)   # 깨진 가사 저장 파일을 되살림 (곡 수). 검색 스레드에서도 보냄
    _cache_save_failed = Signal()   # 찾은 가사나 번역을 저장하지 못함. 검색 스레드에서도 보냄

    def __init__(self, config: AppConfig):
        super().__init__()
        self._cfg = config
        self._current_track_id: str | None = None
        self._current_track = None  # 재검색용 TrackInfo 보관
        self._current_lines: list[str] = []  # 재번역용 현재 가사
        self._blocked_service = ""   # 꺼 둔 서비스라 가사를 표시하지 않는 중이면 그 서비스
        self._search_skipped = False   # 가사를 볼 곳이 없어 이 곡의 검색을 미뤘는지
        self._next_prepared = False  # 다음 곡 검색 준비를 곡마다 한 번만 하기 위함
        self._unknown_notified = False  # 구분 실패 알림을 곡마다 반복하지 않기 위함

        # 코어 컴포넌트
        self._sync = SyncEngine()
        self._fetcher = LyricsFetcher(config.lyrics)
        self._candidates = CandidateSearch(self)   # 가사 직접 고르기용
        self._picker: LyricsPicker | None = None
        self._welcome: WelcomeDialog | None = None
        self._offset_before: int | None = None   # 줄을 눌러 싱크를 맞추기 전에 이 곡에 저장돼 있던 값
        self._hidden_before_guide = False   # 옮겨 보기 전에 오버레이가 꺼져 있었는지
        self._translator = LyricsTranslator(config.translation)
        self.updater = Updater(config, self)

        # UI
        theme.use_theme(config.overlay.theme)   # 관리 창을 열지 않아도 가사 고르기 창이 테마 색을 따르게 함
        self._overlay = LyricsOverlay(config.overlay)
        self._pause_hider = PauseHider(self._overlay, config.overlay)
        self._main_window = MainWindowHost(lambda: MainWindow(config, controller=self))
        self._tray = SystemTray(self, config.hotkeys, config.overlay, self.updater)
        self._hotkeys = HotkeyManager(config.hotkeys)

        # GSMTC 워커 스레드
        self._gsmtc_thread = QThread()
        self._gsmtc = GsmtcWorker(config.allowed_services, self._has_saved_lyrics)
        self._gsmtc.moveToThread(self._gsmtc_thread)
        self._gsmtc_thread.started.connect(self._gsmtc.run)

        # 100ms 틱 타이머 (위치 → 가사 동기화)
        self._tick_timer = QTimer()
        self._tick_timer.setInterval(100)
        self._tick_timer.timeout.connect(self._tick)

        # 막대를 끄는 동안 계속 저장하지 않도록 멈춘 뒤에 한 번만 저장
        self._save_timer = QTimer()
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(500)
        self._save_timer.timeout.connect(self._save)
        self._history = SettingsHistory(config)   # 설정 되돌리기

        # 서버가 답하지 못한 곡을 잠시 뒤 다시 검색
        self._is_playing = True
        self._repeat = RepeatMode.OFF   # 지금의 반복 상태. 플레이어에서 바꿔도 따라감
        self._repeat_asked: RepeatMode | None = None   # 트레이에서 바꾼 반복 상태. 바뀌면 오버레이에 알림
        self._controls = PlaybackControls()   # 플레이어가 받아 주는 조작
        self._retries = 0   # 이 곡을 다시 찾은 횟수
        self._retry_timer = QTimer()
        self._retry_timer.setSingleShot(True)
        self._retry_timer.timeout.connect(self._retry_fetch)
        self._key_notice_timer = QTimer()   # 번역 키 문제를 안내하는 동안 동작
        self._key_notice_timer.setSingleShot(True)

        self._wire_signals()

    def _wire_signals(self):
        # 저장 파일을 쓰는 도중에 부르므로, 그 일이 끝난 뒤에 처리하게 함
        self._cache_repaired.connect(self._on_cache_repaired, Qt.QueuedConnection)
        lyric_cache.on_repaired = self._cache_repaired.emit
        self._cache_save_failed.connect(lambda: self._tray.notify(tr("cache_save_failed")), Qt.QueuedConnection)
        lyric_cache.on_save_failed = self._cache_save_failed.emit
        self.updater.found.connect(self._on_update_found)
        self.updater.failed.connect(self._on_update_failed)
        self._gsmtc.track_changed.connect(self._on_track_changed)
        self._gsmtc.track_renamed.connect(self._on_track_renamed)
        self._gsmtc.playback_changed.connect(self._on_playback_changed)
        self._gsmtc.thumbnail_ready.connect(self._on_thumbnail)
        self._gsmtc.service_changed.connect(self._on_service_changed)
        self._gsmtc.media_blocked.connect(self._on_media_blocked)
        self._gsmtc.media_ended.connect(self._on_media_ended)
        self._gsmtc.seek_failed.connect(self._on_seek_failed)
        self._gsmtc.controls_changed.connect(self._on_controls_changed)
        self._gsmtc.command_failed.connect(self._on_command_failed)
        self._gsmtc.repeat_changed.connect(self._on_repeat_changed)
        self._gsmtc.repeat_failed.connect(self._on_repeat_failed)
        self._fetcher.lyrics_ready.connect(self._on_lyrics_ready)
        self._fetcher.plain_ready.connect(self._on_plain_ready)
        self._fetcher.fetch_failed.connect(self._on_fetch_failed)
        self._fetcher.fetch_interrupted.connect(self._on_fetch_interrupted)
        self._fetcher.refetched.connect(self._on_refetched)
        # 오버레이 드래그 이동/리사이즈 완료 → 설정 창 스핀박스 동기화
        self._overlay.geometry_changed.connect(self._main_window.sync_state)
        self._overlay.geometry_changed.connect(self._changed_outside)
        self._overlay.geometry_changed.connect(self._refresh_welcome)
        self._overlay.geometry_changed.connect(self._pause_hider.refresh)   # 더블클릭으로 잠갔을 수 있음
        # 번역 완료 → 오버레이 발음/번역 라벨 반영
        self._translator.translation_ready.connect(self._on_translation_ready)
        self._translator.translation_fallback.connect(self._on_translation_fallback)
        self._translator.translation_failed.connect(self._on_translation_failed)
        self._translator.key_problem.connect(self._on_key_problem)
        self._translator.retranslated.connect(self._on_retranslated)
        I18n.instance().language_changed.connect(self._on_language_changed)

    # ------------------------------------------------------------------
    # 생명주기
    # ------------------------------------------------------------------

    def start(self):
        self._gsmtc_thread.start()
        self._tick_timer.start()
        self._overlay.show()
        self._tray.show()
        self._hotkeys.register_all(self)
        self.updater.start()
        if (kind := install_kind()) != SOURCE:
            repair_startup_registry(self._cfg.launch_on_startup, kind == INSTALLED)
        unavailable = [display_name(getattr(self._cfg.hotkeys, action)) for action in self._hotkeys.unavailable()]
        # 알림은 하나씩만 보이므로 한 번에 모아 알림
        notices = [tr(f"config_{config.recovery}")] if config.recovery else []
        if unavailable:
            notices.append(tr("hotkeys_unavailable", hotkeys=", ".join(unavailable)))
        if notices:
            self._tray.notify("\n".join(notices))
        if not self._cfg.welcome_done:
            self.show_welcome()

    def quit(self):
        self._tick_timer.stop()
        self._retry_timer.stop()
        self._hotkeys.unregister_all()
        self._fetcher.shutdown()
        self._translator.shutdown()
        self._gsmtc.stop()
        self._gsmtc_thread.quit()
        self._gsmtc_thread.wait(3000)
        if self._welcome and self._welcome.step() == "move":
            self.guide_moving(False)   # 잠금을 푼 채로 저장하지 않게 함
        self._save()
        # 트레이 아이콘을 명시적으로 숨겨야 프로세스 종료 후 고스트 아이콘이 남지 않음
        self._tray.hide()
        QApplication.quit()

    # ------------------------------------------------------------------
    # 신호 핸들러
    # ------------------------------------------------------------------

    def _on_track_changed(self, track: TrackInfo):
        if not track.is_valid():
            return
        track_id = self._find_known_id(track)

        # 같은 트랙이면 재검색 생략 (위치만 변경된 경우)
        if track_id == self._current_track_id:
            return

        self._current_track_id = track_id
        self._current_track = track
        self._current_lines = []
        self._blocked_service = ""
        self._next_prepared = False
        self._stop_retrying()
        self._sync.clear()

        self._overlay.set_track(track.title, track.artist)
        self._main_window.update_now_playing(track)

        # 가사를 볼 곳이 없으면 검색하지 않음 (불필요한 네트워크 요청 방지).
        # 트랙 정보는 위에서 갱신했으므로, 나중에 오버레이나 재생 중 화면을 열면 그때 검색한다.
        self._search_skipped = not self._are_lyrics_shown()
        if self._search_skipped:
            self._main_window.set_status(tr("status_overlay_off"))
            return

        self._start_fetch(track)

    def _find_known_id(self, track: TrackInfo) -> str:
        """다른 이름으로 저장한 곡이면 그 식별자를 쓰게 함"""
        track.known_id = self._cfg.track_names.get(track.name_id(), "")
        return track.track_id()

    def _on_track_renamed(self, track: TrackInfo):
        """재생 중인 곡의 이름만 바뀜(怪獣 → Kaiju) — 같은 곡으로 기억하고, 보여 주던 가사를 유지.

        새 이름으로 저장한 것이 더 중요하면 그쪽을 사용. 양쪽 모두 직접 맞춰 둔 곡이면 합치지 않음
        """
        current, other = self._current_track_id, self._find_known_id(track)
        if current is None or other == current:
            return
        try:
            ours, theirs = self._saved_level(current), self._saved_level(other)
        except lyric_cache.ERRORS as e:   # 어느 쪽에 고른 가사가 있는지 몰라 이름을 잇지 않음
            _logger.warning("이름이 바뀐 곡의 저장된 가사를 읽지 못함: %s", log.describe(e))
            self._on_track_changed(track)
            return
        if ours and ours >= theirs and not ours == theirs == 2:
            self._link_names(other, current)
            return
        if ours < 2:
            self._link_names(current, other)
        self._on_track_changed(track)

    def _saved_level(self, track_id: str) -> int:
        """이 이름으로 저장한 것: 2 직접 고른 가사나 맞춘 싱크, 1 찾은 가사, 0 없음. 읽지 못하면 cache.ERRORS"""
        saved = lyric_cache.read(track_id)
        if track_id in self._cfg.track_offsets or (saved and saved["chosen"]):
            return 2
        return int(bool(saved and saved["source"] != "none"))

    def _link_names(self, other: str, track_id: str):
        """other를 track_id와 같은 곡으로 기억. other로 이어져 있던 이름도 함께 옮김"""
        names = self._cfg.track_names
        for name, target in list(names.items()):
            if target == other:
                names[name] = track_id
        names.pop(track_id, None)
        names[other] = track_id
        self._save()

    def _has_saved_lyrics(self, title: str, artist: str) -> bool:
        """전에 가사를 저장한 곡인지 (감지 스레드에서 호출)"""
        try:
            return self._saved_level(self._find_known_id(TrackInfo(title, artist))) > 0
        except lyric_cache.ERRORS as e:
            _logger.warning("저장된 가사를 읽지 못함: %s", log.describe(e))
            return False

    def _are_lyrics_shown(self) -> bool:
        """오버레이나 관리 창에서 가사를 볼 수 있는지"""
        return self.is_overlay_visible() or self._main_window.shows_lyrics()

    def on_lyrics_page_shown(self):
        """관리 창의 재생 중 화면이 보임 — 오버레이가 꺼져 있어 미뤄 둔 검색을 시작"""
        if self._search_skipped and self._current_track:
            self._start_fetch(self._current_track)

    def _start_fetch(self, track: TrackInfo):
        """가사 검색 시작 — 가사를 볼 곳이 있을 때만 호출"""
        self._search_skipped = False
        self._retry_timer.stop()   # 지금 찾으므로 예약한 검색은 필요 없음
        self._overlay.set_searching()
        self._main_window.show_lyrics_message(tr("status_fetching"), "muted")
        self._fetcher.fetch_async(track)
        self._main_window.set_status(tr("status_fetching"))

    def _on_playback_changed(self, is_playing: bool):
        self._is_playing = is_playing
        self._main_window.set_playing(is_playing)
        self._overlay.set_paused(not is_playing)
        self._pause_hider.set_paused(not is_playing)

    def _on_service_changed(self, service: str):
        """유튜브 뮤직 구분 실패 시 설정 화면과 트레이로 알림"""
        failed = service == UNKNOWN
        self._main_window.set_service_warning(failed)
        if failed and not self._unknown_notified:
            self._unknown_notified = True
            self._tray.notify(tr("service_unknown_notice"))
        elif service == YOUTUBE_MUSIC:
            # 다시 구분되기 시작했으므로 다음 실패는 새로 알림
            self._unknown_notified = False

    def _on_media_blocked(self, service: str):
        """허용되지 않은 서비스만 재생 중 — 이전 곡의 가사를 비우고 이유를 표시"""
        self._clear_track(service)

    def blocked_service(self) -> str:
        """재생 중이지만 꺼 둔 서비스라 가사를 표시하지 않으면 그 서비스, 아니면 빈 문자열"""
        return self._blocked_service

    def show_blocked_reason(self):
        """트레이 — 가사를 표시하지 않는 이유와 해결 방법이 있는 재생 중 화면을 엶"""
        self._main_window.open(page="now_playing")

    def _on_media_ended(self):
        """플레이어를 닫음 — 마지막 곡의 가사를 비움"""
        self._clear_track()

    def _clear_track(self, blocked_service: str = ""):
        """재생 중인 곡이 없는 상태로 되돌림. 꺼 둔 서비스 때문이면 관리 창과 트레이에 이유를 표시"""
        self._current_track_id = None
        self._current_track = None
        self._current_lines = []
        self._blocked_service = blocked_service
        self._stop_retrying()
        self._sync.clear()
        self._overlay.set_idle()
        self._main_window.set_service_warning(False)
        self._main_window.clear_now_playing(blocked_service)

    def _on_cache_repaired(self, count: int):
        """저장된 가사 파일이 깨져 되살렸음을 알림"""
        message = tr("cache_repaired", n=count)
        self._main_window.refresh_library(message)
        self._tray.notify(message)

    def _on_thumbnail(self, data: bytes):
        self._main_window.set_thumbnail(data)

    def _on_lyrics_ready(self, track_id: str, lines: list, source: str):
        if track_id != self._current_track_id:
            return
        offset = self._cfg.track_offsets.get(track_id, self._cfg.lyrics.default_offset_ms)
        self._sync.load_lrc(lines, offset)
        self._overlay.load_lyrics(lines)
        self._overlay.set_offset(offset)
        # UI 언어와 다른 언어의 가사면 발음+번역 비동기 요청
        texts = [getattr(l, "text", str(l)) for l in lines]
        self._main_window.load_lyrics(texts, synced=True)
        self._request_translation(texts)
        self._main_window.set_status(tr("status_synced", source=source), after_flash=True)   # 재검색 결과 안내를 덮지 않음

    def _on_plain_ready(self, track_id: str, text: str, source: str):
        if track_id != self._current_track_id:
            return
        self._sync.load_plain(text)
        plain_lines = [l.strip() for l in text.splitlines() if l.strip()]
        self._overlay.load_plain_lyrics(plain_lines)
        self._main_window.load_lyrics(plain_lines, synced=False)
        self._overlay.set_offset(0)   # 싱크가 없는 가사에는 오프셋이 적용되지 않음
        if self._duration() > 0:
            self._overlay.flash_message(tr("notice_plain"))
        self._request_translation(plain_lines)
        self._main_window.set_status(tr("status_plain", source=source), after_flash=True)

    def _request_translation(self, lines: list[str]):
        """현재 곡의 발음+번역 요청"""
        self._current_lines = lines
        self._translator.translate_async(
            self._current_track_id, lines, self._cfg.language)

    def _on_translation_ready(self, track_id: str, translations: list):
        """번역 완료 — 현재 트랙이 아니면 무시"""
        if track_id != self._current_track_id:
            return
        self._overlay.set_translations(translations)
        self._main_window.set_translations(translations)

    def _on_translation_fallback(self, track_id: str, provider: str):
        """선택한 서비스 대신 다른 서비스로 번역했음을 상태 줄에 표시"""
        if track_id == self._current_track_id:
            self._main_window.set_status(
                tr("translation_fallback_used", name=provider_name(provider)))

    def _on_translation_failed(self, track_id: str, kind: str, provider: str):
        """번역이 비어 있는 이유를 상태 줄에 표시"""
        if track_id == self._current_track_id:
            self._notice(tr(f"translation_error_{kind}", name=provider_name(provider)))

    def _on_key_problem(self, provider: str, kind: str):
        """번역 서비스의 키를 고쳐야 함을 한 번 알리고, 고칠 때까지 설정 화면에 표시"""
        self._main_window.set_key_problems(self._translator.key_problems())
        if not kind:
            return
        message = tr(f"translation_error_{kind}", name=provider_name(provider))
        # 한 번만 알리므로, 일시정지로 숨었거나 곡이 없어 오버레이에 보이지 않으면 트레이로 알림
        if self._current_track_id and self._overlay.isVisible():
            self._overlay.flash_message(message)
            self._key_notice_timer.start(NOTICE_MS)
        else:
            self._tray.notify(message)

    def _on_retranslated(self, track_id: str, provider: str):
        """다시 번역 완료 안내"""
        if track_id == self._current_track_id:
            self._notice(tr("notice_retranslated", name=provider_name(provider)))

    def _notice(self, message: str):
        """재생 중인 곡에 대한 안내를 관리 창과 오버레이에 표시"""
        self._main_window.set_status(message)
        if not self._key_notice_timer.isActive():   # 바로 이어지는 번역 결과 안내가 키 문제를 덮지 않게 함
            self._overlay.flash_message(message)

    def _on_fetch_failed(self, track_id: str):
        if track_id != self._current_track_id:
            return
        self._main_window.set_status(tr("status_not_found"))
        hotkey = self._cfg.hotkeys.choose_lyrics
        hint = tr("picker_hint", hotkey=display_name(hotkey)) if hotkey else ""
        self._overlay.set_no_lyrics(hint)
        self._main_window.show_lyrics_message(tr("lyrics_not_found"), "error", hint)

    def _on_fetch_interrupted(self, track_id: str, retry_after: float = 0.0):
        """서버가 답하지 못함 — 가사가 없다고 하지 않고 잠시 뒤 다시 검색. 거절한 서버가 쉬는 동안에는 기다림"""
        if track_id != self._current_track_id or self._sync.has_lyrics():
            return
        message, hint = tr("lyrics_unavailable"), tr("lyrics_unavailable_hint")
        self._main_window.set_status(message)
        self._overlay.set_unavailable(message, hint)
        self._main_window.show_lyrics_message(message, "muted", hint)
        seconds = max(_RETRY_SEC[min(self._retries, len(_RETRY_SEC) - 1)], retry_after)
        self._retry_timer.start(round(seconds * 1000))

    def _retry_fetch(self):
        """답을 받지 못한 곡을 다시 검색. 화면의 안내는 결과가 나올 때까지 그대로 둠"""
        if self._current_track is None or self._sync.has_lyrics():
            return
        if not self._are_lyrics_shown():
            self._search_skipped = True   # 오버레이나 재생 중 화면을 다시 열 때 검색함
            return
        if not self._is_playing:
            self._retry_timer.start(_RETRY_SEC[0] * 1000)   # 멈춰 둔 동안에는 요청하지 않음
            return
        self._retries += 1
        self._fetcher.fetch_async(self._current_track)

    def _stop_retrying(self):
        """곡이 바뀌거나 멈추면 예약한 검색을 취소"""
        self._retry_timer.stop()
        self._retries = 0

    def _on_refetched(self, track_id: str, outcome: str):
        """재검색 완료 — 가사가 바뀌었으면 이전 가사에 맞춘 오프셋을 지움"""
        if outcome == CHANGED:
            self._forget_offset(track_id)
        elif outcome == NOT_FOUND and not self._sync.has_lyrics():
            self._on_fetch_failed(track_id)
        elif outcome == UNAVAILABLE:
            self._on_fetch_interrupted(track_id)
        elif outcome == SAVE_FAILED and track_id == self._current_track_id and not self._sync.has_lyrics():
            self._start_fetch(self._current_track)   # 보여 주던 가사가 없었으므로 저장하지 못해도 찾아서 보여 줌
        self._report(track_id, f"lib_refetch_{outcome}", f"notice_refetch_{outcome}")

    def _report(self, track_id: str, library_key: str, notice_key: str):
        """작업 결과를 라이브러리에 알리고, 그 화면이 보이지 않아도 알 수 있게 오버레이나 트레이에도 표시"""
        message = tr(library_key, title=self._track_for(track_id).title)
        self._main_window.refresh_library(message)
        is_playing = track_id == self._current_track_id
        if is_playing and self._overlay.isVisible():
            self._overlay.flash_message(tr(notice_key))   # 곡 이름은 오버레이에 이미 있음
        elif is_playing and self._main_window.shows_lyrics():
            self._main_window.flash_status(tr(notice_key))
        elif not self._main_window.shows_library():
            self._tray.notify(message)

    def _tick(self):
        """100ms마다 위치를 읽어 가사 상태를 갱신"""
        pos = self._gsmtc.get_position()
        self._prepare_next_track(pos)
        if not self._sync.has_lyrics():
            return
        state = self._sync.get_state(pos, self._duration())
        self._overlay.update_state(state)
        self._main_window.update_lyrics(state)

    def _duration(self) -> float:
        """재생 중인 곡의 길이 (초). 모르면 0"""
        return self._current_track.duration if self._current_track else 0.0

    def _prepare_next_track(self, position: float):
        """곡이 끝날 무렵 다음 곡의 가사 검색을 미리 준비 (가사를 볼 곳이 없으면 생략)"""
        track = self._current_track
        if self._next_prepared or track is None or not self._are_lyrics_shown():
            return
        if track.duration > 0 and 0 < track.duration - position < _PREPARE_BEFORE_END_SEC:
            self._next_prepared = True
            self._fetcher.prepare_next()

    # ------------------------------------------------------------------
    # 컨트롤 API (단축키/트레이에서 호출)
    # ------------------------------------------------------------------

    def toggle_overlay(self):
        """단축키/트레이 — 화면에 보이는 상태 반전. 일시정지로 숨겨진 동안 누르면 표시"""
        self.set_overlay_visible(not self._overlay.isVisible())

    def set_overlay_visible(self, visible: bool):
        """설정 토글/단축키 공용 — 오버레이 표시를 명시적으로 on/off"""
        self._pause_hider.release()
        if visible:
            self._overlay.show()
            # 숨김 중 트랙이 바뀌어 검색을 건너뛴 경우 지금 검색 시작
            if self._current_track and not self._sync.has_lyrics():
                self._start_fetch(self._current_track)
        else:
            self._overlay.hide()
        self._main_window.sync_state()

    def is_overlay_visible(self) -> bool:
        """사용자가 오버레이를 켜 두었는지. 일시정지로 잠시 숨긴 동안에도 True"""
        return self._overlay.isVisible() or self._pause_hider.is_hiding

    def set_hide_when_paused(self, enabled: bool):
        """설정에서 호출 — 일시정지하면 숨기기"""
        self._cfg.overlay.hide_when_paused = enabled
        self._pause_hider.refresh()

    def open_log(self):
        """설정에서 호출 — 오류 기록을 메모장 등 연결된 앱으로 열기"""
        try:
            os.startfile(log.LOG_PATH)
        except OSError:
            self._main_window.set_status(tr("log_open_failed"))

    # ------------------------------------------------------------------
    # 설정 저장과 되돌리기
    # ------------------------------------------------------------------

    def _save(self):
        """설정 저장. 실패하면 알리고 다음 변경이나 종료 때 다시 시도"""
        self._save_timer.stop()
        try:
            save_config(self._cfg)
        except OSError as e:
            _logger.warning("설정을 저장하지 못함: %s", log.describe(e))
            self._main_window.show_undo_message(tr("autosave_failed"))

    def settings_changed(self):
        """관리 창이나 트레이에서 설정을 바꿈 — 되돌릴 수 있게 기록하고 잠시 뒤 저장"""
        self._history.record()
        self._main_window.set_can_undo(self._history.can_undo())
        self._save_timer.start()

    def _changed_outside(self):
        """단축키나 끌기로 바꿈 — 저장만 하고 되돌리기에는 넣지 않음 (잠금을 풀 때마다 쌓이는 것을 막음)"""
        self._history.absorb()
        self._save_timer.start()

    def undo_setting(self):
        """마지막으로 바꾼 설정을 이전 값으로 되돌림"""
        self._restore(self._history.undo(), "undo_done", "undo_empty")

    def redo_setting(self):
        """되돌린 설정을 다시 적용"""
        self._restore(self._history.redo(), "redo_done", "redo_empty")

    def _restore(self, paths: list[str], done: str, empty: str):
        """설정에 넣은 값을 실제 동작과 화면에 반영하고 무엇이 바뀌었는지 안내"""
        if not paths:
            self._main_window.show_undo_message(tr(empty))
            return
        self._apply_settings(paths)
        self._history.absorb()   # 반영하면서 바뀐 값
        place = place_of(paths)
        self._main_window.show_restored_setting(place)
        self._main_window.set_can_undo(self._history.can_undo())
        self._main_window.show_undo_message(tr(done, name=place.title()))
        self._save_timer.start()

    def _apply_settings(self, paths: list[str]):
        """바뀐 항목마다 필요한 동작 실행. 쓸 때마다 설정을 읽는 항목(소스 순서 등)은 할 일이 없음"""
        cfg = self._cfg
        if "language" in paths:
            I18n.instance().set_language(cfg.language)
        if "launch_on_startup" in paths:
            set_startup_registry(cfg.launch_on_startup)
        if "allowed_services" in paths:
            self._gsmtc.set_allowed_services(cfg.allowed_services)
        if "lyrics.default_offset_ms" in paths:
            self.set_default_offset(cfg.lyrics.default_offset_ms)
        if any(path.startswith("overlay.") for path in paths):
            self._overlay.reload_config()
            self._pause_hider.refresh()
            self._show_style()
        if any(path.startswith("translation.") for path in paths):
            self.refresh_translation()
        hotkeys = [path.split(".")[1] for path in paths if path.startswith("hotkeys.")]
        for action in hotkeys:
            self._hotkeys.change(action, getattr(cfg.hotkeys, action))
        if hotkeys:
            self._tray.rebuild_menu()

    def set_hotkey(self, action: str, hotkey: str):
        """설정에서 호출 — 단축키를 바꿔 바로 적용하고 저장"""
        self._hotkeys.change(action, hotkey)
        self._tray.rebuild_menu()   # 메뉴에 표시된 단축키 갱신
        self.settings_changed()

    def unavailable_hotkeys(self) -> list[str]:
        """다른 프로그램이 쓰고 있어 동작하지 않는 단축키의 동작 이름"""
        return self._hotkeys.unavailable()

    def pause_hotkeys(self, paused: bool):
        """설정에서 새 단축키를 누르는 동안 전역 단축키를 멈춤"""
        self._hotkeys.set_paused(paused)

    def set_language(self, language: str):
        """처음 실행 안내에서 호출 — 화면의 언어를 바꿈"""
        self._cfg.language = language
        I18n.instance().set_language(language)

    def _on_language_changed(self):
        """지금 곡의 번역도 바꾼 언어로 표시. 번역할 필요가 없는 언어일 수 있으므로 이전 번역은 먼저 지움"""
        if self._current_track_id and self._current_lines:
            self._on_translation_ready(self._current_track_id, [(None, None)] * len(self._current_lines))
            self.refresh_translation()

    def set_launch_on_startup(self, enabled: bool):
        """처음 실행 안내에서 호출 — 컴퓨터를 켤 때 자동 실행"""
        self._cfg.launch_on_startup = enabled
        set_startup_registry(enabled)

    def set_allowed_services(self, services: list[str]):
        """설정 체크박스에서 호출 — 가사를 표시할 서비스 변경"""
        self._cfg.allowed_services = services
        self._gsmtc.set_allowed_services(services)

    def refresh_translation(self):
        """번역 서비스/키 변경 시 호출 — 아직 번역이 없는 현재 곡에 바로 적용"""
        self._translator.forget_changed_keys()
        if self._current_track_id and self._current_lines:
            self._request_translation(self._current_lines)

    def set_click_through(self, enabled: bool):
        """설정 UI / 단축키 공용 — 명시적 활성화/비활성화"""
        self._overlay.set_click_through(enabled)
        self._pause_hider.refresh()
        self._main_window.sync_state()
        self._refresh_welcome()

    def toggle_click_through(self):
        """단축키에서 호출 — 현재 상태 반전"""
        self.set_click_through(not self._cfg.overlay.click_through)
        self._changed_outside()

    def increase_font_size(self):
        self.set_font_size(self._cfg.overlay.font_size + 2)
        self._changed_outside()

    def decrease_font_size(self):
        self.set_font_size(self._cfg.overlay.font_size - 2)
        self._changed_outside()

    def adjust_offset(self, delta_ms: int):
        """현재 트랙의 오프셋을 delta_ms만큼 조정하고 즉시 적용"""
        if self._can_change_offset():
            # 현재 적용 중인 값(트랙별 값 또는 기본 오프셋)을 기준으로 조정
            new_offset = self._sync.get_offset() + delta_ms
            self._cfg.track_offsets[self._current_track_id] = new_offset
            self._apply_offset(new_offset)
            self._save()

    def reset_offset(self):
        """단축키/트레이에서 호출 — 현재 트랙에 맞춘 오프셋을 지우고 기본 오프셋으로 되돌림"""
        if self._can_change_offset():
            self._forget_offset(self._current_track_id)
            self._apply_offset(self._cfg.lyrics.default_offset_ms)

    def seek_to_line(self, index: int):
        """재생 중 화면에서 줄을 한 번 눌렀을 때 — 노래를 그 줄이 시작되는 곳으로 옮김"""
        if not self._sync.is_synced():
            return
        start = self._sync.line_start(index)
        if 0 < self._duration() <= start:   # 곡보다 긴 가사. 끝으로 옮기면 다음 곡으로 넘어감
            self._on_seek_failed()
        else:
            self._gsmtc.seek(start)

    def _on_seek_failed(self):
        """광고 중이거나 플레이어가 지원하지 않아 재생 위치를 옮기지 못함"""
        self._flash("seek_unavailable")

    def _on_controls_changed(self, controls: PlaybackControls):
        self._controls = controls
        self._main_window.set_controls(controls)

    def _on_command_failed(self):
        """재생·일시정지·곡 넘기기를 플레이어가 받아 주지 않음"""
        self._flash("control_failed")

    def _on_repeat_failed(self):
        """한 곡 반복을 켰지만 처음으로 옮기지 못해 다음 곡으로 넘어감"""
        self._flash("repeat_failed")
        if not self._are_lyrics_shown():   # 켜 둔 것이 왜 안 되는지 알 수 없으므로
            self._tray.notify(tr("repeat_failed"))

    def _flash(self, key: str):
        """재생 조작의 결과를 재생 중 화면과 오버레이에 잠시 표시"""
        self._main_window.flash_status(tr(key))
        self._overlay.flash_message(tr(key))

    def toggle_playback(self):
        """재생 중 화면의 버튼 — 재생하거나 일시정지"""
        self._gsmtc.toggle_playback()

    def previous_track(self):
        self._gsmtc.previous_track()

    def next_track(self):
        self._gsmtc.next_track()

    def set_repeat(self, mode: RepeatMode):
        """재생 중 화면의 버튼 — 반복 상태를 바꿈. 화면은 바뀌었다고 알려 오면 고침"""
        self._gsmtc.set_repeat(mode)

    def toggle_repeat_one(self):
        """트레이 — 한 곡 반복을 켜거나 끔"""
        self._repeat_asked = RepeatMode.OFF if self.is_repeating_one() else RepeatMode.ONE
        self.set_repeat(self._repeat_asked)

    def can_toggle_repeat_one(self) -> bool:
        """트레이에서 한 곡 반복을 바꿀 수 있는지. 켜 둔 것은 언제든 끌 수 있음"""
        return self.is_repeating_one() or self.has_track() and self._controls.repeat

    def is_repeating_one(self) -> bool:
        return self._repeat is RepeatMode.ONE

    def _on_repeat_changed(self, mode: RepeatMode):
        changed = mode is not self._repeat
        self._repeat = mode
        self._main_window.set_repeat(mode)
        asked, self._repeat_asked = self._repeat_asked, None
        if changed and mode is asked:   # 메뉴는 이미 닫혔으므로 결과를 보여 줌
            self._overlay.flash_message(tr(f"repeat_{mode.value}"))

    def sync_to_line(self, index: int, ago: float = 0.0):
        """재생 중 화면에서 줄을 두 번 눌렀을 때 — 처음 누른 순간(ago초 전)에 그 줄이 시작하도록 맞춤"""
        if self._can_change_offset():
            before = self._cfg.track_offsets.get(self._current_track_id)
            self._change_sync(self._sync.offset_at(index, self._gsmtc.get_position(ago)))
            self._offset_before = before
            self._main_window.set_can_undo_sync(True)

    def undo_sync(self):
        """줄을 잘못 눌렀을 때 — 누르기 전의 오프셋으로 되돌림"""
        if self._can_change_offset():
            self._change_sync(self._offset_before)

    def _change_sync(self, offset_ms: int | None):
        """현재 곡의 오프셋을 정해 저장하고 바로 보여 줌. None이면 맞춘 값을 지움"""
        if offset_ms is None:
            self._forget_offset(self._current_track_id)
            offset_ms = self._cfg.lyrics.default_offset_ms
        else:
            self._cfg.track_offsets[self._current_track_id] = offset_ms
            self._save()
        self._apply_offset(offset_ms)
        self._tick()

    def _can_change_offset(self) -> bool:
        """현재 트랙의 오프셋을 바꿀 수 있는지. 싱크 정보가 없는 가사면 이유를 안내"""
        if not self._current_track_id:
            return False
        if not self._sync.is_synced():
            self._overlay.flash_message(tr("offset_unavailable"))
            return False
        return True

    def _apply_offset(self, offset_ms: int):
        """재생 중인 가사에 오프셋을 적용하고 화면에 표시. 줄을 누른 뒤 따로 바꿨으면 되돌리기를 감춤"""
        self._main_window.set_status(offset_text(offset_ms))
        self._main_window.set_can_undo_sync(False)
        self._sync.set_offset(offset_ms)
        self._overlay.set_offset(offset_ms, flash=True)

    def set_default_offset(self, offset_ms: int):
        """설정 스핀박스에서 호출 — 트랙별 값이 없는 현재 곡에도 즉시 적용"""
        self._cfg.lyrics.default_offset_ms = offset_ms
        if self._sync.is_synced() and self._current_track_id not in self._cfg.track_offsets:
            self._apply_offset(offset_ms)

    def set_overlay_size(self, width: int, height: int):
        """설정 스핀박스에서 호출 — 오버레이 크기 직접 지정"""
        self._overlay.set_size(width, height)

    def overlay_screen(self) -> int:
        """설정 화면용 — 오버레이가 있는 모니터 번호"""
        return self._overlay.screen_index()

    def overlay_area(self) -> QRect:
        """처음 실행 안내용 — 오버레이가 화면에서 실제로 차지하는 자리"""
        return self._overlay.geometry()

    def move_overlay_to_screen(self, index: int):
        """설정에서 호출 — 오버레이를 고른 모니터로 이동"""
        self._overlay.move_to_screen(index)
        self._main_window.sync_state()

    def set_font_size(self, size: int):
        """설정 스핀박스 / 단축키 공용 — 폰트 크기 지정"""
        size = max(10, min(48, size))
        self._cfg.overlay.font_size = size
        self._overlay.set_font_size(size)
        self._main_window.sync_state()

    def apply_overlay_style(self):
        """테마 페이지에서 호출 — 바뀐 모양을 적용하고 저장"""
        self._show_style()
        self.settings_changed()

    def _show_style(self):
        """설정의 모양을 오버레이와 열린 창에 표시"""
        theme.use_theme(self._cfg.overlay.theme)
        self._overlay.apply_style()
        self._main_window.apply_overlay_style()
        for window in (self._picker, self._welcome):
            if window:
                window.apply_colors()

    def use_look(self, choice: looks.Choice, *_):
        """트레이 메뉴에서 고른 테마로 바꿈"""
        looks.use(self._cfg.overlay, choice)
        self.apply_overlay_style()

    def set_overlay_opacity(self, opacity: float):
        """설정 스핀박스에서 호출 — 불투명도 직접 지정"""
        self._overlay.set_opacity(opacity)

    def delete_cache_entry(self, track_id: str):
        """특정 트랙 캐시 항목 삭제"""
        try:
            saved = lyric_cache.read(track_id)
            lyric_cache.delete(track_id)
        except lyric_cache.ERRORS as e:
            _logger.warning("저장된 가사를 지우지 못함: %s", log.describe(e))
            self._main_window.refresh_library(tr("lib_storage_failed"))
            return
        if saved and saved["chosen"]:   # 자동으로 찾은 가사는 같은 것을 다시 찾으므로 맞춰 둔 싱크를 남김
            self._forget_offset(track_id)

    def clear_saved_lyrics(self):
        """저장된 가사와 번역을 모두 지움. 직접 고른 가사에 맞춘 싱크도 지움"""
        chosen = [entry["track_id"] for entry in lyric_cache.list_all() if entry["chosen"]]
        lyric_cache.clear_all()
        for track_id in chosen:
            self._forget_offset(track_id)

    def force_refetch_track(self, track_id: str):
        """가사를 다시 검색 (재생 중이 아닌 곡 포함). 새 가사를 찾을 때까지 기존 가사를 유지"""
        track = self._track_for(track_id)
        if track_id == self._current_track_id and not self._sync.has_lyrics():
            self._overlay.set_searching()
            self._main_window.show_lyrics_message(tr("status_fetching"), "muted")
        self._fetcher.refetch_async(track)
        self._main_window.refresh_library(tr("lib_refetching", title=track.title))
        if track_id == self._current_track_id:
            self._overlay.flash_message(tr("notice_refetching"))

    def has_track(self) -> bool:
        """재생 중인 곡이 있는지"""
        return self._current_track_id is not None

    def refetch_current(self):
        """트레이에서 호출 — 재생 중인 곡을 다시 검색. 직접 고른 가사면 먼저 확인"""
        track_id = self._current_track_id
        if not track_id:
            return
        try:
            saved = lyric_cache.read(track_id)
        except lyric_cache.ERRORS as e:   # 직접 고른 가사인지 모르므로 바꾸지 않음
            _logger.warning("저장된 가사를 읽지 못함: %s", log.describe(e))
            self._tray.notify(tr("lib_storage_failed"))
            return
        if saved and saved["chosen"] and not confirm_refetch_chosen():
            return
        self.force_refetch_track(track_id)

    def retranslate_current(self):
        """관리 창/트레이에서 호출 — 재생 중인 곡의 번역을 선택한 서비스로 새로 받음"""
        if not self._current_track_id:
            return
        if not self._current_lines:
            self._notice(tr("retranslate_no_lyrics"))
        elif self._translator.retranslate_async(
                self._current_track_id, self._current_lines, self._cfg.language):
            self._notice(tr("notice_retranslating"))
        else:
            self._notice(tr("retranslate_not_needed"))

    def choose_current_lyrics(self):
        """단축키/트레이에서 호출 — 관리 창 없이 재생 중인 곡의 가사 고르기 창 열기"""
        if self.has_track():
            self.open_lyrics_picker()
        else:
            self._tray.notify(tr("picker_no_track"))

    def open_lyrics_picker(self, track_id: str | None = None):
        """가사를 직접 고르는 창 열기. 곡을 지정하지 않으면 재생 중인 곡"""
        track_id = track_id or self._current_track_id
        if not track_id:
            return
        if self._picker:
            if self._picker.track_id == track_id:   # 이미 열려 있으면 고르던 상태 유지
                self._picker.bring_to_front()
                return
            self._picker.close()
        # 관리 창이 닫히거나 최소화되어도 따로 보이도록 부모를 지정하지 않음
        picker = LyricsPicker(self._candidates, self._track_for(track_id),
                              self._cfg.lyrics.source_priority)
        picker.picked.connect(self.use_lyrics)
        picker.finished.connect(lambda _result: self._on_picker_closed(picker))
        self._picker = picker
        picker.bring_to_front()

    def _on_picker_closed(self, picker: LyricsPicker):
        """닫힌 창을 정리"""
        if self._picker is picker:
            self._picker = None
        picker.deleteLater()

    def use_lyrics(self, track_id: str, lyrics: dict):
        """사용자가 고른 가사를 저장하고, 재생 중인 곡이면 바로 표시"""
        source, lrc_text, plain_text = lyrics["source"], lyrics["lrc_text"], lyrics["plain_text"]
        try:
            changed = lyric_cache.replace(track_id, source, lrc_text, plain_text, chosen=True)
        except lyric_cache.ERRORS as e:
            _logger.warning("고른 가사를 저장하지 못함: %s", log.describe(e))
            self._report(track_id, "lib_refetch_save_failed", "notice_refetch_save_failed")
            return
        if changed:
            self._forget_offset(track_id)
        self._fetcher.announce(track_id, source, lrc_text, plain_text)
        self._report(track_id, "picker_saved", "notice_picked")

    def import_backup(self, content: backup.Backup) -> bool:
        """설정에서 호출 — 백업의 가사, 싱크, 내 테마를 더하고 재생 중인 곡과 화면에 반영. 저장하지 못하면 False"""
        try:
            touched = backup.apply(content, self._cfg)
        except lyric_cache.ERRORS as e:   # 같은 파일을 다시 불러오면 남은 것이 이어서 들어감
            _logger.warning("백업의 가사를 저장하지 못함: %s", log.describe(e))
            self._save()
            return False
        self.apply_overlay_style()   # 테마 목록을 다시 표시하고 저장
        track_id = self._current_track_id
        saved = lyric_cache.get(track_id) if track_id in touched else None
        if saved:
            self._fetcher.announce(track_id, saved["source"], saved["lrc_text"], saved["plain_text"])
        return True

    def _track_for(self, track_id: str) -> TrackInfo:
        """재생 중인 곡이면 그 정보를, 아니면 저장된 식별자로 만든 정보를 반환"""
        if track_id == self._current_track_id and self._current_track:
            return self._current_track
        return TrackInfo.from_track_id(track_id)

    def _forget_offset(self, track_id: str):
        """곡에 맞춰 저장한 싱크 오프셋을 지움"""
        if self._cfg.track_offsets.pop(track_id, None) is not None:
            self._save()

    # ------------------------------------------------------------------
    # 처음 실행 안내
    # ------------------------------------------------------------------

    def show_welcome(self):
        """처음 실행했을 때와 도움말에서 호출"""
        if self._welcome is None:
            self._welcome = WelcomeDialog(self._cfg, self)
            self._welcome.finished.connect(self._on_welcome_closed)
            self._welcome.move_to_cursor_screen()
        self._welcome.bring_to_front()

    def _on_welcome_closed(self, _result: int):
        """건너뛰어도 다시 묻지 않음"""
        self._welcome.deleteLater()
        self._welcome = None
        self._cfg.welcome_done = True
        self._main_window.sync_state()
        self._changed_outside()

    def guide_moving(self, enabled: bool):
        """안내에서 오버레이를 옮겨 보는 동안 보이게 하고 잠금을 품. 끝나면 다시 잠그고, 꺼 두었던 것이면 숨김"""
        if enabled:
            self._hidden_before_guide = not self.is_overlay_visible()
            self.set_overlay_visible(True)
            self._overlay.set_sample((tr("welcome_sample"), tr("welcome_sample_hint")))
        else:
            self._overlay.set_sample(None)
            if self._hidden_before_guide:
                self.set_overlay_visible(False)
        self.set_click_through(not enabled)

    def _refresh_welcome(self):
        """오버레이를 옮기거나 잠갔으면 안내의 문구도 바꿈"""
        if self._welcome:
            self._welcome.refresh_move()

    # ------------------------------------------------------------------
    # 업데이트
    # ------------------------------------------------------------------

    def update_app(self):
        """설정과 트레이에서 호출 — 새 버전으로 업데이트. 앱에서 할 수 없으면 배포 페이지를 엶"""
        if not self.updater.can_install():
            self.open_release_page()
            return
        self.updater.install()
        if not self._main_window.is_visible():
            self._tray.notify(tr("update_started"), self._show_updates, is_problem=False)

    def open_release_page(self):
        """새 버전의 바뀐 점과 설치 파일이 있는 페이지를 엶"""
        if self.updater.release:
            QDesktopServices.openUrl(QUrl(self.updater.release.page))

    def _on_update_found(self, version: str):
        """새 버전이 나왔음을 버전마다 한 번만 알림"""
        if version == self._cfg.update_notified:
            return
        self._cfg.update_notified = version
        self._changed_outside()
        self._tray.notify(tr("update_found", version=version), self._show_updates, is_problem=False)

    def _on_update_failed(self):
        if not self._main_window.is_visible():
            self._tray.notify(tr("update_state_update_failed"), self._show_updates)

    def notify_updated(self):
        """업데이트를 마치고 다시 켜졌음을 알림"""
        self._tray.notify(tr("update_done", version=VERSION), is_problem=False)

    def _show_updates(self):
        """설정의 업데이트 카드를 보여 줌"""
        self._main_window.open(Place("settings", "general"))

    def show_main_window(self):
        self._main_window.open()
