"""Windows GlobalSystemMediaTransportControls를 통한 미디어 감지.

별도 QThread에서 asyncio 루프를 실행해 GSMTC 이벤트를 처리하고
Qt Signal로 메인 스레드에 전달한다.
"""
import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Coroutine, Iterable, Optional

from PySide6.QtCore import QObject, Signal, QThread

from src.log import describe

from .apple_music import split_album
from .base import PlaybackControls, RepeatMode, TrackInfo
from .position import PositionTracker
from .rename import RenameWatch, Verdict
from .service_filter import APPLE_MUSIC, DEFAULT_ALLOWED, Decision, ServiceFilter, service_of_app

log = logging.getLogger(__name__)

try:
    from winrt.windows.media.control import (
        GlobalSystemMediaTransportControlsSessionManager as _Manager,
        GlobalSystemMediaTransportControlsSessionPlaybackStatus as _PlaybackStatus,
    )
    from winrt.windows.storage.streams import (
        Buffer,
        InputStreamOptions,
    )
    _AVAILABLE = True
except ImportError:
    _AVAILABLE = False

try:
    from winrt.windows.media import MediaPlaybackAutoRepeatMode as _AutoRepeat
    _PLAYER_REPEAT = {RepeatMode.OFF: _AutoRepeat.NONE, RepeatMode.ALL: _AutoRepeat.LIST, RepeatMode.ONE: _AutoRepeat.TRACK}
except ImportError:
    _PLAYER_REPEAT = {}   # 플레이어의 반복 기능을 쓰지 못해 한 곡 반복을 직접 처리

# 세션 재판정 주기 (초). 곡 변경은 이벤트로 바로 감지하고, 이 주기는 이벤트가 없는 변화를 확인
_POLL_SEC = 0.5
_PENDING_POLL_SEC = 0.1   # 창 제목이 바뀌기를 기다리는 동안의 주기
_SETTLE_SEC = 0.05        # 연달아 오는 변경 이벤트를 한 번에 처리하기 위한 대기
_FOLLOW_UP_SEC = 2.0      # 변경 이벤트 뒤 값이 늦게 바뀔 수 있어 곡 정보를 계속 다시 읽는 시간
_REREAD_SEC = 5.0         # 변경 이벤트를 놓쳤을 때를 대비해 곡 정보를 다시 읽는 간격
_RESTART_SEC = (2, 5, 15, 60)   # 감지가 중단됐을 때 다시 시작하기까지의 시간. 마지막 값을 되풀이
_MAX_FAILURES = 10        # 연달아 이만큼 읽지 못하면 Windows에 처음부터 다시 연결
_SEEK_WAIT_SEC = 2.0      # 옮긴 위치를 플레이어가 알려 주기를 기다리는 시간
_SEEK_NEAR_SEC = 2.0      # 요청한 위치에서 이만큼 안이면 옮겨진 것으로 봄
_REPEAT_BEFORE_SEC = 1.0  # 한 곡 반복은 끝나기 이만큼 전에 처음으로 옮김. 더 늦으면 플레이어가 다음 곡으로 넘어감
_REPEAT_LATE_SEC = 4.0    # 옮길 때를 이보다 많이 지났으면 추정한 위치를 믿지 않음
_REPEAT_RESULT_SEC = 5.0  # 반복하지 못했을 때 다음 곡으로 넘어가는지 지켜보는 시간
_SAME_LENGTH_SEC = (3.0, 20.0)   # 곡이 바뀌고 이만큼 뒤에 새로 알려 오거나, 새 통지 없이 이만큼 지나도 길이가 이전 곡과 같으면 정말 같은 길이
_ENDED_SEC = 5.0          # 따라가던 재생이 이만큼 보이지 않으면 플레이어를 닫은 것으로 봄 (목록을 다시 읽거나 곡을 넘기는 동안은 잠깐 비기도 함)
_CHANGING_SEC = 2.0       # 이만큼 안에 다시 나타나면 곡을 넘기는 중으로 봄. 그동안 다른 앱의 멈춘 곡으로 옮기지 않음


@dataclass
class _Candidate:
    """허용 판정을 받은 세션"""
    session: Any
    props: Any
    key: tuple      # (앱 ID, 제목, 아티스트)
    service: str
    playing: bool


@dataclass
class _Props:
    """플레이어가 알려 준 곡 정보"""
    title: str
    artist: str
    album_title: str
    thumbnail: Any

    @classmethod
    def read(cls, app_id: str, props: Any) -> "_Props":
        """Windows의 곡 정보를 옮겨 담음. 가수 칸에 앨범까지 넣는 앱은 나눔"""
        artist, album = props.artist or "", props.album_title or ""
        if service_of_app(app_id) == APPLE_MUSIC:
            artist, album = split_album(artist, album)
        return cls(props.title or "", artist, album, props.thumbnail)


class _Watched:
    """재생 세션 하나와 마지막으로 읽은 곡 정보.

    곡 정보 읽기는 재생 감지에서 가장 비싼 호출이라 바뀌었을 때만 다시 읽는다.
    """

    def __init__(self, session, on_change: Callable[[], None]):
        self.session = session
        self._props = None
        self._read_at = 0.0
        self._changed_at = time.monotonic()

        def _props_changed(_s, _a):
            self._changed_at = time.monotonic()
            on_change()

        self._props_token = session.add_media_properties_changed(_props_changed)
        self._playback_token = session.add_playback_info_changed(lambda _s, _a: on_change())

    async def props(self):
        """곡 정보. 바뀐 직후이거나 비어 있거나 읽은 지 오래됐으면 다시 읽음"""
        now = time.monotonic()
        if (self._props is None or not self._props.title
                or now - self._changed_at < _FOLLOW_UP_SEC or now - self._read_at >= _REREAD_SEC):
            props = await self.session.try_get_media_properties_async()
            self._props = props and _Props.read(self.session.source_app_user_model_id or "", props)
            self._read_at = now
        return self._props

    def close(self):
        """변경 알림을 그만 받음"""
        for remove, token in ((self.session.remove_media_properties_changed, self._props_token),
                              (self.session.remove_playback_info_changed, self._playback_token)):
            try:
                remove(token)
            except Exception:
                pass   # 이미 닫힌 세션


class GsmtcWorker(QObject):
    """GSMTC 이벤트를 수신해 Qt Signal로 전달하는 워커"""

    track_changed = Signal(object)    # TrackInfo
    track_renamed = Signal(object)    # 재생 중인 곡의 이름만 바뀜. 새 이름의 TrackInfo
    playback_changed = Signal(bool)   # is_playing
    thumbnail_ready = Signal(bytes)   # PNG/JPEG bytes
    service_changed = Signal(str)     # 따라가는 서비스 (service_filter 상수)
    media_blocked = Signal(str)       # 허용되지 않은 재생만 남음. 판별한 서비스
    media_ended = Signal()            # 따라가던 재생이 사라짐 (플레이어를 닫음)
    seek_failed = Signal()            # 재생 위치를 옮기지 못함
    controls_changed = Signal(object) # 플레이어가 받아 주는 조작 (PlaybackControls)
    repeat_changed = Signal(object)   # 지금의 반복 상태 (RepeatMode). 플레이어에서 바꿔도 알림
    command_failed = Signal()         # 재생·일시정지·이전 곡·다음 곡·반복을 하지 못함
    repeat_failed = Signal()          # 한 곡 반복을 켰지만 처음으로 옮기지 못함

    def __init__(self, allowed_services: Iterable[str] = DEFAULT_ALLOWED,
                 is_known_song: Callable[[str, str], bool] = lambda _title, _artist: False):
        super().__init__()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._running = False
        self._wake: Optional[asyncio.Event] = None   # 다음 판정을 앞당기는 신호
        self._connected = False   # 연결한 뒤 재생 정보를 한 번이라도 읽었는지

        # 재생 위치 추정 (자체 잠금으로 스레드 안전)
        self._tracker = PositionTracker()

        # 현재 곡의 길이를 채우기 위한 상태
        self._track: Optional[TrackInfo] = None
        self._timeline_end = 0.0    # 마지막으로 받은 길이
        self._previous_end = 0.0    # 직전 곡의 길이
        self._track_since = (time.monotonic(), datetime.now(timezone.utc))   # 곡이 바뀐 시각 (monotonic, UTC)
        self._rename = RenameWatch()

        # 현재 연결된 세션 토큰 (정리용)
        self._session = None
        self._session_tokens: list = []
        self._left: tuple = (None, None)   # 그만 따라간 (세션, 곡)

        # 허용 서비스 판정 상태
        self._filter = ServiceFilter(allowed_services, is_known_song=is_known_song)
        self._sessions: list[_Watched] = []
        self._sessions_dirty = True
        self._props_dirty = False
        self._track_key: Optional[tuple] = None
        self._service: Optional[str] = None
        self._blocked = ""          # 차단됐다고 알린 서비스
        self._blocked_at = 0.0      # 차단된 재생이 마지막으로 있던 시각
        self._missing_since: Optional[float] = None   # 따라가던 재생이 보이지 않기 시작한 시각
        self._seek_task: Optional[asyncio.Task] = None
        self._tasks: set[asyncio.Task] = set()   # 진행 중인 조작. 참조가 없으면 도중에 사라질 수 있음
        self._repeat_apps: set[str] = set()   # 반복 기능이 있는 플레이어의 앱 ID
        self._repeat = False         # 반복 기능이 없는 플레이어에서 직접 처리하는 한 곡 반복
        self._repeat_tried = False   # 이번에 곡이 끝날 때 이미 처음으로 옮겨 봤는지

    # ------------------------------------------------------------------
    # 공개 API (메인 스레드에서 호출 가능)
    # ------------------------------------------------------------------

    def get_position(self, ago: float = 0.0) -> float:
        """재생 위치를 외삽해 초 단위로 반환 (스레드 안전). ago가 있으면 그만큼 전의 위치"""
        return self._tracker.position(ago)

    def set_allowed_services(self, services: Iterable[str]) -> None:
        """허용 서비스 변경 — 다음 판정 주기에 반영"""
        self._filter.set_allowed(services)

    def seek(self, seconds: float) -> None:
        """따라가는 곡의 재생 위치를 옮김. 옮기지 못하면 seek_failed로 알림"""
        def _start():
            if self._seek_task:
                self._seek_task.cancel()   # 연달아 요청하면 마지막 위치만 확인
            self._seek_task = self._loop.create_task(self._seek(seconds))

        try:
            self._loop.call_soon_threadsafe(_start)
        except (AttributeError, RuntimeError):
            self.seek_failed.emit()   # 시작 전이거나 종료 중

    def toggle_playback(self) -> None:
        """재생과 일시정지를 바꿈. 아래 조작들도 하지 못하면 command_failed로 알림"""
        self._request(self._toggle_playback)

    def previous_track(self) -> None:
        """이전 곡. 곡 중간이면 처음으로 돌아가는 플레이어가 많음"""
        self._request(lambda session: session.try_skip_previous_async())

    def next_track(self) -> None:
        self._request(lambda session: session.try_skip_next_async())

    def set_repeat(self, mode: RepeatMode) -> None:
        """반복 상태를 바꿈. 결과는 repeat_changed로 알림"""
        try:
            self._loop.call_soon_threadsafe(self._set_repeat, mode)
        except (AttributeError, RuntimeError):
            self.command_failed.emit()   # 시작 전이거나 종료 중

    def _request(self, command: Callable[[Any], Any]) -> None:
        """따라가는 세션에 조작을 요청 (메인 스레드에서 호출)"""
        try:
            self._loop.call_soon_threadsafe(lambda: self._start_task(self._send(command)))
        except (AttributeError, RuntimeError):
            self.command_failed.emit()   # 시작 전이거나 종료 중

    def stop(self):
        """워커 종료 요청"""
        self._running = False
        if self._loop and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._loop.stop)

    # ------------------------------------------------------------------
    # QThread.started에 연결되는 진입점
    # ------------------------------------------------------------------

    def run(self):
        """asyncio 루프를 시작해 GSMTC를 구독"""
        if not _AVAILABLE:
            log.error("winrt를 불러올 수 없어 재생 중인 곡을 감지하지 못함")
            return
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._running = True
        try:
            self._loop.run_until_complete(self._keep_watching())
        except Exception:
            if self._running:   # 종료할 때 루프를 멈춰 생기는 오류는 정상
                log.exception("재생 감지가 중단됨")
        finally:
            self._loop.close()

    # ------------------------------------------------------------------
    # 내부 async 로직
    # ------------------------------------------------------------------

    async def _keep_watching(self):
        """재생을 감지하고, 중단되면 잠시 뒤 다시 시작 (PC를 켠 직후에는 Windows가 응답하지 못할 수 있음)"""
        failures = 0
        while self._running:
            self._connected = False
            try:
                await self._watch_media()
            except Exception as e:
                if self._connected:   # 한동안 되다가 중단됨
                    failures = 0
                seconds = _RESTART_SEC[min(failures, len(_RESTART_SEC) - 1)]
                log.warning("재생 감지가 중단되어 다시 시작함: %s", describe(e))
                failures += 1
                self._sessions_dirty = True
                await asyncio.sleep(seconds)

    async def _watch_media(self):
        """Windows에 연결해 종료할 때까지 재생을 감지. 연결하지 못하거나 계속 읽지 못하면 예외로 끝남"""
        self._wake = asyncio.Event()
        manager = await _Manager.request_async()

        def _on_sessions_changed(_sender, _args):
            self._sessions_dirty = True
            self._request_refresh()

        token = manager.add_sessions_changed(_on_sessions_changed)

        # 창 제목은 변경 이벤트가 없으므로 주기적으로 세션을 다시 판정
        failures = 0
        try:
            while self._running:
                self._wake.clear()
                pending = False
                try:
                    pending = await self._refresh(manager)
                    failures, self._connected = 0, True
                except Exception:
                    log.exception("재생 정보를 읽지 못함")
                    self._sessions_dirty = True
                    self._missing_since = None   # 읽지 못한 시간은 사라진 시간으로 세지 않음
                    failures += 1
                    if failures >= _MAX_FAILURES:
                        raise
                await self._wait_for_change(min(_PENDING_POLL_SEC if pending else _POLL_SEC, self._repeat_if_ending()))
        finally:
            try:
                manager.remove_sessions_changed(token)
            except Exception:
                pass
            self._watch([])

    async def _wait_for_change(self, timeout: float):
        """변경 이벤트가 오거나 시간이 지날 때까지 대기"""
        try:
            await asyncio.wait_for(self._wake.wait(), timeout)
            await asyncio.sleep(_SETTLE_SEC)
        except asyncio.TimeoutError:
            pass

    def _request_refresh(self):
        """이벤트 핸들러(다른 스레드)에서 호출 — 주기를 기다리지 않고 바로 다시 판정"""
        try:
            self._loop.call_soon_threadsafe(self._wake.set)
        except (AttributeError, RuntimeError):
            pass   # 시작 전이거나 종료 중

    async def _refresh(self, manager) -> bool:
        """세션별 허용 여부를 판정하고, 따라갈 세션을 골라 연결. 재생 중인 곡의 판정이 보류됐으면 True"""
        if self._sessions_dirty:
            self._sessions_dirty = False
            self._watch(self._list_sessions(manager))

        allowed: list[_Candidate] = []
        pending = False   # 곧 판정될 세션이 있으면 전환/차단을 보류
        pending_playing = False
        blocked = ""          # 차단된 재생의 서비스
        blocked_here = False  # 따라가던 플레이어의 재생이 차단됐는지
        present = False   # 따라가던 재생이 아직 있는지
        for watched in self._sessions:
            session = watched.session
            try:
                status = session.get_playback_info().playback_status
                if status == _PlaybackStatus.CLOSED:
                    continue   # 목록을 조금 일찍 읽으면 닫힌 세션이 남아, 마지막 곡을 계속 답함
                props = await watched.props()
                playing = status == _PlaybackStatus.PLAYING
                app_id = session.source_app_user_model_id or ""
            except Exception:
                # 닫히는 중인 세션 — 다음 주기에 목록을 다시 읽음
                self._sessions_dirty = True
                continue
            if not props:
                continue
            title, artist = props.title or "", props.artist or ""
            is_attached = session is self._session
            if not (title and artist) and not playing:
                # 곡을 넘기는 중이거나, 플레이어를 닫아 빈 채로 남음. 곡을 열지 않은 유튜브 뮤직은
                # 가수 없이 "YouTube Music"이라고 알려 오는데, 이것을 따라가면 닫은 곡의 가사가 남음
                pending = pending or is_attached
                continue
            # 목록을 다시 읽으면 같은 재생도 새 객체로 오므로 곡으로도 비교
            present = present or is_attached or (app_id, title, artist) == self._track_key
            decision, service = self._filter.decide(app_id, title, artist, playing, watched)
            if decision is Decision.ALLOW:
                allowed.append(_Candidate(
                    session, props, (app_id, title, artist), service, playing))
            elif decision is Decision.PENDING:
                pending = pending or playing or is_attached
                pending_playing = pending_playing or playing
            elif playing or is_attached:
                if playing or not blocked:   # 이유를 알릴 때는 재생 중인 것이 먼저
                    blocked = service
                blocked_here = blocked_here or is_attached or bool(self._track_key) and app_id == self._track_key[0]

        best = self._pick(allowed)
        changing = not blocked_here and self._is_changing(best, present)
        if best and (best.playing or not pending) and not changing:
            self._missing_since = None
            await self._follow(best)
        elif blocked and not pending and not changing:
            self._stop_following()
            self._blocked_at = time.monotonic()
            if blocked != self._blocked:
                self._blocked = blocked
                self.media_blocked.emit(blocked)
        elif self._has_ended(present) or self._blocked and time.monotonic() - self._blocked_at >= _ENDED_SEC:
            self._stop_following()
            self._blocked = ""   # 꺼 둔 서비스의 재생이 끝났으면 이유도 지움
            self.media_ended.emit()
        return pending_playing

    def _is_changing(self, best: Optional[_Candidate], present: bool) -> bool:
        """따라가던 재생이 곡을 넘기느라 잠깐 사라졌는지 (크롬은 0.3초쯤). best는 그동안 고를 수 있는 세션"""
        if present or self._track_key is None or best and (best.playing or best.key[0] == self._track_key[0]):
            return False
        return not self._has_ended(present, _CHANGING_SEC)

    def _has_ended(self, present: bool, seconds: Optional[float] = None) -> bool:
        """따라가던 재생이 seconds초(기본은 _ENDED_SEC) 넘게 보이지 않는지"""
        if present or self._track_key is None:
            self._missing_since = None
            return False
        if self._missing_since is None:
            self._missing_since = time.monotonic()
        return time.monotonic() - self._missing_since >= (_ENDED_SEC if seconds is None else seconds)

    def _stop_following(self):
        """따라가던 곡을 잊음. 같은 곡이 다시 재생되면 새로 알림"""
        if self._session is not None:
            self._left = (self._session, self._track_key)
        self._detach_session()
        was_following, self._track_key = self._track_key is not None, None
        self._service = None
        self._missing_since = None
        if was_following:
            self.repeat_changed.emit(self._own_repeat())   # 닫은 플레이어의 반복 상태가 켜진 채로 보이지 않게 함

    def _watch(self, sessions: list):
        """지켜볼 세션을 바꿈"""
        for watched in self._sessions:
            watched.close()
            self._filter.forget_session(watched)
        self._sessions = []
        for session in sessions:
            try:
                self._sessions.append(_Watched(session, self._request_refresh))
            except Exception:
                self._sessions_dirty = True   # 닫히는 중인 세션 — 다음 주기에 목록을 다시 읽음

    @staticmethod
    def _list_sessions(manager) -> list:
        """세션 목록 — Windows가 고른 현재 세션의 앱을 앞에 둠"""
        sessions = list(manager.get_sessions())
        current = manager.get_current_session()
        if current is not None:
            app_id = current.source_app_user_model_id
            sessions.sort(key=lambda s: s.source_app_user_model_id != app_id)
        return sessions

    def _pick(self, allowed: list):
        """재생 중인 세션 우선, 같은 조건이면 이미 따라가던 곡, 세션, 앱 순으로 유지.

        파이어폭스는 다음 곡을 잠깐 멈춘 상태로 알리므로, 곡만 비교하면 다른 앱에 멈춰 둔 곡으로 옮겨 감
        """
        if not allowed:
            return None
        app_id = self._track_key[0] if self._track_key else None
        return max(allowed, key=lambda c: (
            c.playing, c.key == self._track_key, c.session is self._session, c.key[0] == app_id))

    async def _follow(self, cand):
        """선택한 세션에 연결하고, 곡이 바뀌었으면 알림"""
        self._blocked = ""
        new_track = cand.key != self._track_key
        if new_track and self._track and cand.session is self._session and self._is_renamed(cand):
            return
        if new_track:
            self._track = None
            self._track_since = (time.monotonic(), datetime.now(timezone.utc))
            left_session, left_key = self._left
            self._left = (None, None)
            # 그만 따라간 세션에서 다른 곡을 틀어도 이전 곡의 길이가 남아 있을 수 있음
            is_same_session = cand.session is (self._session or left_session) and cand.key != left_key
            self._previous_end = (self._rename.finished_end() or self._timeline_end) if is_same_session else 0.0
            self._rename.start(cand.props.title or "", cand.props.artist or "", self._previous_end)
            if is_same_session:
                self._rename.timeline(self._timeline_end, None)   # 새 곡의 길이가 제목보다 먼저 왔을 수 있음
        if cand.session is not self._session:
            self._detach_session()
            if new_track:
                self._tracker.reset()
            self._attach_session(cand.session)
            # 재생 여부를 먼저 알아야 위치에 흐른 시간을 보정할 수 있음
            self._fetch_playback(cand.session)
            self._fetch_timeline(cand.session)
        elif new_track:
            self._tracker.track_changed()
        if new_track or self._props_dirty:
            self._props_dirty = False
            self._track_key = cand.key
            await self._emit_track(cand.props)
        elif self._track and not self._track.duration:
            self._fill_duration(self._timeline_end)   # 이전 곡과 길이가 같아 미뤄 둔 것
        if cand.service != self._service:
            self._service = cand.service
            self.service_changed.emit(cand.service)

    def _is_renamed(self, cand) -> bool:
        """재생 중인 곡의 이름만 바뀌었으면 알림. 아직 알 수 없을 때도 True를 반환해 보여 주던 가사를 유지"""
        self._fetch_timeline(cand.session)
        verdict = self._rename.check(cand.props.title or "", cand.props.artist or "", self.get_position())
        if verdict is Verdict.RENAMED:
            log.info("재생 중인 곡의 이름만 바뀌어 같은 곡으로 이어 감")
            self._track_key = cand.key
            self._props_dirty = False
            self._track = TrackInfo(cand.props.title, cand.props.artist, cand.props.album_title or "",
                                    self._track.duration)
            self.track_renamed.emit(self._track)
        return verdict is not Verdict.NEW_SONG

    def _attach_session(self, session):
        """세션 이벤트 핸들러 등록"""
        self._session = session

        def _props_changed(_s, _a):
            # 곡이 바뀌면 허용 여부부터 다시 판정해야 하므로 표시만 남김
            self._props_dirty = True
            self._request_refresh()

        def _timeline_changed(s, _a):
            self._fetch_timeline(s)
            if self._rename.is_waiting():
                self._request_refresh()   # 다음 곡이면 바로 알 수 있게 함

        def _playback_changed(s, _a):
            self._fetch_playback(s)

        self._session_tokens = [
            session.add_media_properties_changed(_props_changed),
            session.add_timeline_properties_changed(_timeline_changed),
            session.add_playback_info_changed(_playback_changed),
        ]

    def _detach_session(self):
        """이전 세션의 이벤트 핸들러 해제"""
        if self._session is None:
            return
        removers = [
            self._session.remove_media_properties_changed,
            self._session.remove_timeline_properties_changed,
            self._session.remove_playback_info_changed,
        ]
        for remover, token in zip(removers, self._session_tokens):
            try:
                remover(token)
            except Exception:
                pass
        self._session = None
        self._session_tokens = []

    async def _emit_track(self, props):
        """재생 정보를 TrackInfo로 변환해 알림. 가사 검색이 늦지 않도록 썸네일은 나중에 읽음.

        같은 곡의 정보가 다시 오면(앨범 그림 등) 알려 둔 객체를 고침. 새로 만들면 늦게 온 곡 길이가 전해지지 않음
        """
        track = self._track or TrackInfo(title=props.title or "", artist=props.artist or "")
        track.album = props.album_title or ""

        if track.is_valid() and self._track is None:
            self._track = track
            self._fill_duration(self._timeline_end)
            self.track_changed.emit(track)

        # 썸네일 읽기 (별도 emit)
        try:
            if props.thumbnail:
                thumb_bytes = await self._read_thumbnail(props.thumbnail)
                if thumb_bytes:
                    self.thumbnail_ready.emit(thumb_bytes)
                    track.thumbnail_data = thumb_bytes
        except Exception:
            pass

    def _fill_duration(self, end: float, updated: Optional[datetime] = None):
        """현재 곡의 길이를 채움. 곡이 바뀐 직후에는 이전 곡의 길이가 남아 있으므로 제외"""
        if self._track is not None and end > 0 and (end != self._previous_end or self._is_same_length(updated)):
            self._track.duration = end

    def _is_same_length(self, updated: Optional[datetime]) -> bool:
        """이전 곡과 같은 길이가 남아 있던 값이 아니라 정말 이 곡의 길이인지"""
        since, since_utc = self._track_since
        after_update, after_change = _SAME_LENGTH_SEC
        return (time.monotonic() - since >= after_change
                or updated is not None and updated > since_utc + timedelta(seconds=after_update))

    def _fetch_timeline(self, session):
        """플레이어가 알려 준 위치를 추정기에 반영"""
        try:
            tl = session.get_timeline_properties()
            pos = tl.position.total_seconds()
            end = tl.end_time.total_seconds()
        except Exception:
            return
        try:
            updated = tl.last_updated_time
        except Exception:
            updated = None
        self._tracker.update(pos, end, updated)
        self._timeline_end = end
        self._rename.timeline(end, updated)
        if not self._rename.is_waiting():   # 다음 곡의 길이일 수 있음
            self._fill_duration(end, updated)

    async def _seek(self, seconds: float):
        """재생 위치를 옮기고 결과를 확인. 그사이 곡이 바뀌었으면 실패를 알리지 않음"""
        track_key = self._track_key
        try:
            moved = await self._change_position(self._session, seconds)
        except Exception as e:
            log.warning("재생 위치를 옮기지 못함: %s", describe(e))
            moved = False
        if not moved and track_key == self._track_key:
            self.seek_failed.emit()

    def _start_task(self, work: Coroutine) -> None:
        task = self._loop.create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _send(self, command: Callable[[Any], Any]):
        """따라가는 세션에 조작을 보내고, 거절당하면 알림"""
        try:
            done = self._session is not None and await command(self._session)
        except Exception as e:
            log.warning("재생을 조작하지 못함: %s", describe(e))
            done = False
        if not done:
            self.command_failed.emit()

    @staticmethod
    def _toggle_playback(session):
        """재생과 일시정지를 한 번에 바꾸는 조작이 없는 플레이어에는 지금 상태에 맞는 것을 보냄"""
        playback = session.get_playback_info()
        if playback.controls.is_play_pause_toggle_enabled:
            return session.try_toggle_play_pause_async()
        if playback.playback_status == _PlaybackStatus.PLAYING:
            return session.try_pause_async()
        return session.try_play_async()

    def _set_repeat(self, mode: RepeatMode) -> None:
        """플레이어의 반복 기능을 쓰고, 없으면(브라우저 등) 곡이 끝나기 직전에 처음으로 옮기게 함"""
        if self._has_player_repeat():
            self._start_task(self._send(
                lambda session: session.try_change_auto_repeat_mode_async(_PLAYER_REPEAT[mode])))
            return
        self._repeat = mode is RepeatMode.ONE
        self.repeat_changed.emit(self._own_repeat())
        self._request_refresh()

    def _own_repeat(self) -> RepeatMode:
        return RepeatMode.ONE if self._repeat else RepeatMode.OFF

    def _has_player_repeat(self) -> bool:
        """따라가는 플레이어에 반복 기능이 있는지. 닫힌 세션은 앱 ID를 읽다 오류가 나므로 기억해 둔 것을 사용"""
        return self._track_key is not None and self._track_key[0] in self._repeat_apps

    def _read_repeat(self, session, playback) -> Optional[RepeatMode]:
        """지금의 반복 상태. 알 수 없으면 None.

        곡이 바뀌는 순간에는 반복도 못 한다고 알려 오므로, 반복 기능이 있는 앱인지는 기억해 둠
        """
        app_id = session.source_app_user_model_id
        if _PLAYER_REPEAT and playback.controls.is_repeat_enabled:
            self._repeat_apps.add(app_id)
        if app_id not in self._repeat_apps:
            return self._own_repeat()
        mode = playback.auto_repeat_mode
        return next((ours for ours, theirs in _PLAYER_REPEAT.items() if theirs == mode), None)

    def _repeat_if_ending(self) -> float:
        """직접 처리하는 한 곡 반복을 켰고 곡이 곧 끝나면 처음으로 옮김. 그때까지 남은 시간(초)을 반환하고, 할 일이 없으면 무한대.

        옮기지 못하면 되풀이하지 않고 다음 곡으로 넘어가게 둠
        """
        left = float("inf")
        handles_repeat = self._repeat and self._session is not None and not self._has_player_repeat()
        if handles_repeat and self._track and self._track.duration > 0:
            left = self._tracker.time_until(self._track.duration) - _REPEAT_BEFORE_SEC
        if left > 0:
            self._repeat_tried = False
            return left
        # 끝을 한참 지난 추정은 PC가 잠들었다 깨어난 것. 노래 중간일 수 있으므로 플레이어가 위치를 알려 줄 때까지 기다림
        if not self._repeat_tried and left > -_REPEAT_LATE_SEC:
            self._repeat_tried = True
            self._start_task(self._restart_track())
        return float("inf")

    async def _restart_track(self):
        """한 곡 반복 — 노래를 처음으로 옮김. 옮기지 못해 다음 곡으로 넘어가거나 멈췄을 때만 실패를 알림"""
        track_key = self._track_key
        try:
            # 곡이 끝난 뒤까지 기다리면 처음부터 시작한 다음 곡을 옮겨진 것으로 잘못 봄
            if await self._change_position(self._session, 0.0, _REPEAT_BEFORE_SEC * 0.8):
                return
        except Exception as e:
            log.warning("한 곡 반복을 하지 못함: %s", describe(e))
        deadline = time.monotonic() + _REPEAT_RESULT_SEC
        while self._repeat and time.monotonic() < deadline:
            if self._track_key != track_key:
                if self._track_key is not None:   # None이면 플레이어를 닫음
                    self.repeat_failed.emit()
                return
            await asyncio.sleep(0.05)
        if self._repeat and not self._tracker.is_playing():   # 다음 곡이 없어 끝에서 멈춤
            self.repeat_failed.emit()

    async def _change_position(self, session, seconds: float, wait: Optional[float] = None) -> bool:
        """재생 위치를 옮기고 정말 옮겨졌는지 wait초(기본 _SEEK_WAIT_SEC)까지 지켜보고 반환. 유튜브 광고 중에는 무시하면서도 성공했다고 답함"""
        if session is None or not session.get_playback_info().controls.is_playback_position_enabled:
            return False
        before = session.get_timeline_properties().last_updated_time
        if not await session.try_change_playback_position_async(int(seconds * 10_000_000)):
            return False
        deadline = time.monotonic() + (_SEEK_WAIT_SEC if wait is None else wait)
        while time.monotonic() < deadline:
            timeline = session.get_timeline_properties()
            if (timeline.last_updated_time != before
                    and abs(timeline.position.total_seconds() - seconds) < _SEEK_NEAR_SEC):
                self._fetch_timeline(session)
                return True
            await asyncio.sleep(0.05)
        return False

    def _fetch_playback(self, session):
        try:
            pb = session.get_playback_info()
        except Exception:
            return
        if not pb:
            return
        try:
            is_playing = (pb.playback_status == _PlaybackStatus.PLAYING)
            rate = pb.playback_rate
            can = pb.controls
            repeat = self._read_repeat(session, pb)
            has_repeat = session.source_app_user_model_id in self._repeat_apps
            controls = PlaybackControls(
                toggle=(can.is_play_pause_toggle_enabled
                        or (can.is_pause_enabled if is_playing else can.is_play_enabled)),
                previous=can.is_previous_enabled, next=can.is_next_enabled,
                repeat=can.is_repeat_enabled if has_repeat else can.is_playback_position_enabled,
                repeat_all=has_repeat and can.is_repeat_enabled)
        except Exception:
            return
        self._tracker.set_playing(is_playing)
        self._tracker.set_rate(rate)
        self.playback_changed.emit(is_playing)
        self.controls_changed.emit(controls)
        if repeat is not None:
            self.repeat_changed.emit(repeat)

    @staticmethod
    async def _read_thumbnail(thumbnail_ref) -> Optional[bytes]:
        """IRandomAccessStreamReference에서 이미지 bytes 읽기"""
        try:
            stream = await thumbnail_ref.open_read_async()
            size = stream.size
            buf = Buffer(size)
            await stream.read_async(buf, size, InputStreamOptions.NONE)
            return bytes(memoryview(buf))
        except Exception:
            return None
