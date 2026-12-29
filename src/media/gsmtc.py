"""Windows GlobalSystemMediaTransportControls를 통한 미디어 감지.

별도 QThread에서 asyncio 루프를 실행해 GSMTC 이벤트를 처리하고
Qt Signal로 메인 스레드에 전달한다.
"""
import asyncio
import threading
import time
from dataclasses import dataclass
from typing import Any, Iterable, Optional

from PySide6.QtCore import QObject, Signal, QThread

from .base import TrackInfo
from .service_filter import DEFAULT_ALLOWED, Decision, ServiceFilter

try:
    from winsdk.windows.media.control import (
        GlobalSystemMediaTransportControlsSessionManager as _Manager,
        GlobalSystemMediaTransportControlsSessionPlaybackStatus as _PlaybackStatus,
    )
    from winsdk.windows.storage.streams import (
        Buffer,
        InputStreamOptions,
    )
    _AVAILABLE = True
except ImportError:
    _AVAILABLE = False

# 세션 재판정 주기 (초)
_POLL_SEC = 0.5


@dataclass
class _Candidate:
    """허용 판정을 받은 세션"""
    session: Any
    props: Any
    key: tuple      # (앱 ID, 제목, 아티스트)
    service: str
    playing: bool


class GsmtcWorker(QObject):
    """GSMTC 이벤트를 수신해 Qt Signal로 전달하는 워커"""

    track_changed = Signal(object)    # TrackInfo
    playback_changed = Signal(bool)   # is_playing
    thumbnail_ready = Signal(bytes)   # PNG/JPEG bytes
    service_changed = Signal(str)     # 따라가는 서비스 (service_filter 상수)
    media_blocked = Signal()          # 허용되지 않은 재생만 남음

    def __init__(self, allowed_services: Iterable[str] = DEFAULT_ALLOWED):
        super().__init__()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._running = False
        self._lock = threading.Lock()

        # 위치 외삽용 상태
        self._position: float = 0.0
        self._position_ts: float = 0.0   # time.monotonic() 기준
        self._is_playing: bool = False
        # 마지막으로 반영한 타임라인의 last_updated_time (stale 통지 판별용)
        self._timeline_updated = None

        # 현재 연결된 세션 토큰 (정리용)
        self._session = None
        self._session_tokens: list = []

        # 허용 서비스 판정 상태
        self._filter = ServiceFilter(allowed_services)
        self._sessions: list = []
        self._sessions_dirty = True
        self._props_dirty = False
        self._track_key: Optional[tuple] = None
        self._service: Optional[str] = None
        self._blocked = False

    # ------------------------------------------------------------------
    # 공개 API (메인 스레드에서 호출 가능)
    # ------------------------------------------------------------------

    def get_position(self) -> float:
        """재생 위치를 외삽해 초 단위로 반환 (스레드 안전)"""
        with self._lock:
            if not self._is_playing:
                return self._position
            return self._position + (time.monotonic() - self._position_ts)

    def set_allowed_services(self, services: Iterable[str]) -> None:
        """허용 서비스 변경 — 다음 판정 주기에 반영"""
        self._filter.set_allowed(services)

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
            return
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._running = True
        try:
            self._loop.run_until_complete(self._async_main())
        except Exception:
            pass
        finally:
            self._loop.close()

    # ------------------------------------------------------------------
    # 내부 async 로직
    # ------------------------------------------------------------------

    async def _async_main(self):
        manager = await _Manager.request_async()

        def _on_sessions_changed(_sender, _args):
            self._sessions_dirty = True

        token = manager.add_sessions_changed(_on_sessions_changed)

        # 창 제목은 변경 이벤트가 없으므로 주기적으로 세션을 다시 판정
        while self._running:
            try:
                await self._refresh(manager)
            except Exception:
                self._sessions_dirty = True
            await asyncio.sleep(_POLL_SEC)

        try:
            manager.remove_sessions_changed(token)
        except Exception:
            pass

    async def _refresh(self, manager):
        """세션별 허용 여부를 판정하고, 따라갈 세션을 골라 연결"""
        if self._sessions_dirty:
            self._sessions_dirty = False
            self._sessions = self._list_sessions(manager)

        allowed: list[_Candidate] = []
        pending = False   # 곧 판정될 세션이 있으면 전환/차단을 보류
        blocked = False
        for session in self._sessions:
            try:
                props = await session.try_get_media_properties_async()
                playing = (session.get_playback_info().playback_status
                           == _PlaybackStatus.PLAYING)
                app_id = session.source_app_user_model_id or ""
            except Exception:
                # 닫히는 중인 세션 — 다음 주기에 목록을 다시 읽음
                self._sessions_dirty = True
                continue
            if not props:
                continue
            title, artist = props.title or "", props.artist or ""
            decision, service = self._filter.decide(app_id, title, artist, playing)
            is_attached = session is self._session
            if decision is Decision.ALLOW:
                allowed.append(_Candidate(
                    session, props, (app_id, title, artist), service, playing))
            elif decision is Decision.PENDING:
                pending = pending or playing or is_attached
            elif playing or is_attached:
                blocked = True

        best = self._pick(allowed)
        if best and (best.playing or not pending):
            await self._follow(best)
        elif blocked and not pending:
            self._detach_session()
            self._track_key = None
            self._service = None
            if not self._blocked:
                self._blocked = True
                self.media_blocked.emit()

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
        """재생 중인 세션 우선, 같은 조건이면 이미 따라가던 곡 유지"""
        if not allowed:
            return None
        return max(allowed, key=lambda c: (c.playing, c.key == self._track_key))

    async def _follow(self, cand):
        """선택한 세션에 연결하고, 곡이 바뀌었으면 알림"""
        self._blocked = False
        new_track = cand.key != self._track_key
        if cand.session is not self._session:
            self._detach_session()
            if new_track:
                self._reset_position()
            self._attach_session(cand.session)
            # live=False: 재연결 시 stale 위치로 덮어쓰기 방지
            await self._fetch_timeline(cand.session, live=False)
            self._fetch_playback(cand.session)
        if new_track or self._props_dirty:
            self._props_dirty = False
            self._track_key = cand.key
            await self._emit_track(cand.props)
        if cand.service != self._service:
            self._service = cand.service
            self.service_changed.emit(cand.service)

    def _attach_session(self, session):
        """세션 이벤트 핸들러 등록"""
        self._session = session

        def _props_changed(_s, _a):
            # 곡이 바뀌면 허용 여부부터 다시 판정해야 하므로 표시만 남김
            self._props_dirty = True

        def _timeline_changed(s, _a):
            # 라이브 이벤트 — 사용자 seek 포함, 항상 신뢰
            asyncio.run_coroutine_threadsafe(self._fetch_timeline(s, live=True), self._loop)

        def _playback_changed(s, _a):
            self._fetch_playback(s)

        self._session_tokens = [
            session.add_media_properties_changed(_props_changed),
            session.add_timeline_properties_changed(_timeline_changed),
            session.add_playback_info_changed(_playback_changed),
        ]

    def _reset_position(self):
        """다른 곡의 세션으로 옮길 때 이전 세션의 위치 추정값을 버림"""
        with self._lock:
            self._position = 0.0
            self._position_ts = 0.0
            self._is_playing = False
            self._timeline_updated = None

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
        """재생 정보를 TrackInfo로 변환해 알림"""
        track = TrackInfo(
            title=props.title or "",
            artist=props.artist or "",
            album=props.album_title or "",
        )

        # 썸네일 읽기 (별도 emit)
        try:
            if props.thumbnail:
                thumb_bytes = await self._read_thumbnail(props.thumbnail)
                if thumb_bytes:
                    self.thumbnail_ready.emit(thumb_bytes)
                    track.thumbnail_data = thumb_bytes
        except Exception:
            pass

        if track.is_valid():
            self.track_changed.emit(track)

    async def _fetch_timeline(self, session, live: bool = True):
        try:
            tl = session.get_timeline_properties()
        except Exception:
            return
        if not tl:
            return
        try:
            pos = tl.position.total_seconds()
        except Exception:
            return
        # 위치가 실제로 갱신된 시각 — 갱신 없이 위치만 뒤로 점프하면 stale 통지로 판단
        try:
            updated = tl.last_updated_time
        except Exception:
            updated = None

        with self._lock:
            extrapolated = (
                self._position + (time.monotonic() - self._position_ts)
                if self._is_playing else self._position
            )
            # last_updated_time이 직전보다 새로우면 실제 갱신(재생 진행/사용자 seek)
            updated_advanced = (
                updated is not None and self._timeline_updated is not None
                and updated > self._timeline_updated
            )

            if not live and self._position_ts > 0 and pos < extrapolated - 3.0:
                # 세션 재연결 시 초기 읽기 — GSMTC가 stale(0/시작 시점) 위치를
                # 반환할 수 있으므로, 외삽 위치보다 3초 이상 뒤면 무시
                self._advance_timeline_ts(updated)
                return

            if live and not updated_advanced and pos < extrapolated - 1.0:
                # 라이브 이벤트라도 last_updated_time 갱신 없이(=중복/stale 통지)
                # 위치만 뒤로 점프하면 무시 → 가사가 처음으로 튀는 현상 방지.
                # 실제 seek은 last_updated_time이 갱신되므로 아래에서 정상 반영된다.
                self._advance_timeline_ts(updated)
                return

            self._position = pos
            self._position_ts = time.monotonic()
            self._advance_timeline_ts(updated)

    def _advance_timeline_ts(self, updated):
        """last_updated_time을 앞으로만 갱신 (lock 보유 상태에서 호출)"""
        if updated is None:
            return
        if self._timeline_updated is None or updated > self._timeline_updated:
            self._timeline_updated = updated

    def _fetch_playback(self, session):
        try:
            pb = session.get_playback_info()
        except Exception:
            return
        if not pb:
            return
        try:
            is_playing = (pb.playback_status == _PlaybackStatus.PLAYING)
        except Exception:
            return
        with self._lock:
            if not is_playing:
                # 일시정지 시 외삽 없이 현재 위치를 고정
                self._position = self._position + (
                    time.monotonic() - self._position_ts
                ) if self._is_playing else self._position
                self._position_ts = time.monotonic()
            self._is_playing = is_playing
        self.playback_changed.emit(is_playing)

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
