"""Windows GlobalSystemMediaTransportControls를 통한 미디어 감지.

별도 QThread에서 asyncio 루프를 실행해 GSMTC 이벤트를 처리하고
Qt Signal로 메인 스레드에 전달한다.
"""
import asyncio
import threading
import time
from typing import Optional

from PySide6.QtCore import QObject, Signal, QThread

from .base import TrackInfo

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


class GsmtcWorker(QObject):
    """GSMTC 이벤트를 수신해 Qt Signal로 전달하는 워커"""

    track_changed = Signal(object)    # TrackInfo
    playback_changed = Signal(bool)   # is_playing
    thumbnail_ready = Signal(bytes)   # PNG/JPEG bytes

    def __init__(self):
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

    # ------------------------------------------------------------------
    # 공개 API (메인 스레드에서 호출 가능)
    # ------------------------------------------------------------------

    def get_position(self) -> float:
        """재생 위치를 외삽해 초 단위로 반환 (스레드 안전)"""
        with self._lock:
            if not self._is_playing:
                return self._position
            return self._position + (time.monotonic() - self._position_ts)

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

        def _on_sessions_changed(sender, _args):
            asyncio.run_coroutine_threadsafe(
                self._attach_current_session(sender), self._loop
            )

        token = manager.add_sessions_changed(_on_sessions_changed)
        await self._attach_current_session(manager)

        # 루프 유지
        while self._running:
            await asyncio.sleep(0.5)

        try:
            manager.remove_sessions_changed(token)
        except Exception:
            pass

    async def _attach_current_session(self, manager):
        """활성 세션을 찾아 이벤트 핸들러를 등록"""
        self._detach_session()
        session = manager.get_current_session()
        if session is None:
            return
        self._session = session
        await self._on_session_active(session)

        def _props_changed(s, _a):
            asyncio.run_coroutine_threadsafe(self._fetch_props(s), self._loop)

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

    async def _on_session_active(self, session):
        """세션 연결 직후 초기 상태를 읽어옴"""
        await self._fetch_props(session)
        # initial=True: 재연결 시 stale 위치로 덮어쓰기 방지
        await self._fetch_timeline(session, live=False)
        self._fetch_playback(session)

    async def _fetch_props(self, session):
        try:
            props = await session.try_get_media_properties_async()
        except Exception:
            return
        if not props:
            return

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
