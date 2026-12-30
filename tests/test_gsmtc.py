"""재생 감지 — 가짜 재생 세션으로 세션 선택, 위치 추정, 감지 속도 확인"""
import asyncio
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import mock

from src.media import gsmtc, service_filter as sf
from src.media.base import TrackInfo
from src.media.gsmtc import GsmtcWorker
from src.media.service_filter import ServiceFilter
from tests.support import qt_app, record, wait_until
from tests.test_service_filter import FIREFOX, IDLE, youtube, youtube_music

PLAYING, PAUSED = 4, 5


def now() -> datetime:
    return datetime.now(timezone.utc)


class FakeSession:
    """GSMTC 세션 흉내"""

    def __init__(self, title="A", status=PLAYING, pos=0.0, end=200.0, updated=None, app_id="SpotifyAB"):
        self.title, self.status, self.pos, self.end = title, status, pos, end
        self.updated = updated
        self.source_app_user_model_id = app_id
        self.on_properties_changed = None

    async def try_get_media_properties_async(self):
        return SimpleNamespace(title=self.title, artist="x", album_title="", thumbnail=None)

    def get_playback_info(self):
        return SimpleNamespace(playback_status=self.status)

    def get_timeline_properties(self):
        return SimpleNamespace(position=timedelta(seconds=self.pos),
                               end_time=timedelta(seconds=self.end),
                               last_updated_time=self.updated)

    def add_media_properties_changed(self, handler):
        self.on_properties_changed = handler
        return 1

    def __getattr__(self, name):
        if name.startswith(("add_", "remove_")):
            return lambda *_: 1
        raise AttributeError(name)


def manager(*sessions):
    return SimpleNamespace(
        get_sessions=lambda: list(sessions), get_current_session=lambda: sessions[0],
        add_sessions_changed=lambda _: 1, remove_sessions_changed=lambda _: None)


class GsmtcCase(unittest.TestCase):
    def setUp(self):
        qt_app()
        patcher = mock.patch.object(gsmtc, "_PlaybackStatus", SimpleNamespace(PLAYING=PLAYING), create=True)
        patcher.start()
        self.addCleanup(patcher.stop)


class SessionChoiceTest(GsmtcCase):
    def test_follows_allowed_session(self):
        """유튜브와 유튜브 뮤직이 함께 있을 때 유튜브 뮤직만 따라감"""
        windows = [IDLE, youtube("Vid")]
        video = FakeSession("Vid", PLAYING, 50, app_id=FIREFOX)
        music = FakeSession("Song A", PAUSED, 20, app_id=FIREFOX)
        worker, log = GsmtcWorker(), []
        worker._filter = ServiceFilter(sf.DEFAULT_ALLOWED, lambda: list(windows))
        worker.track_changed.connect(lambda t: log.append(t.title))
        worker.media_blocked.connect(lambda: log.append("차단"))
        worker.service_changed.connect(log.append)

        def refresh():
            asyncio.run(worker._refresh(manager(video, music)))

        refresh()
        refresh()
        self.assertIn(log, ([], ["차단"]))   # 유튜브만 재생 중 — 알림은 많아야 한 번

        video.status, music.status = PAUSED, PLAYING
        windows[0] = youtube_music("Song A")
        refresh()
        self.assertEqual(log[-2:], ["Song A", sf.YOUTUBE_MUSIC])
        self.assertAlmostEqual(worker.get_position(), 20, delta=0.5)

        video.status = PLAYING   # 둘 다 재생해도 유지
        refresh()
        self.assertEqual(log[-1], sf.YOUTUBE_MUSIC)

        music.title = "Song B"   # 창 제목이 아직 바뀌지 않음
        refresh()
        self.assertEqual(log[-1], sf.YOUTUBE_MUSIC)
        windows[0] = youtube_music("Song B")
        refresh()
        self.assertEqual(log[-1], "Song B")

        worker.set_allowed_services([sf.SPOTIFY])
        refresh()
        self.assertEqual(log[-1], "차단")

    def test_duration_of_previous_track_is_ignored(self):
        worker = GsmtcWorker()
        worker._track, worker._previous_end = TrackInfo("a", "b"), 200.0
        worker._fill_duration(200.0)
        self.assertEqual(worker._track.duration, 0.0)
        worker._fill_duration(180.0)
        self.assertEqual(worker._track.duration, 180.0)


class PositionTest(GsmtcCase):
    """가사가 처음으로 튀거나 밀리지 않도록 위치를 추정"""

    def _start(self, **kwargs):
        self.session = FakeSession(**{"updated": now(), **kwargs})
        self.worker = GsmtcWorker()
        self._refresh()

    def _refresh(self):
        asyncio.run(self.worker._refresh(manager(self.session)))

    def _timeline(self, pos, end=200.0):
        """플레이어가 새 위치를 알려 줌"""
        self.session.pos, self.session.end, self.session.updated = pos, end, now()
        self.worker._fetch_timeline(self.session)

    def _change_track(self):
        self.session.title = "B"
        self._refresh()

    def _long_after_track_change(self):
        self.worker._tracker._track_ts -= 60

    def _assert_position(self, expected):
        self.assertAlmostEqual(self.worker.get_position(), expected, delta=0.5)

    def test_old_position_is_corrected_on_connect(self):
        self._start(pos=50, updated=now() - timedelta(seconds=14))
        self._assert_position(64)

    def test_blank_timeline_is_ignored(self):
        self._start(pos=60)
        self._long_after_track_change()
        self._timeline(0, 0)
        self._assert_position(60)

    def test_pause_does_not_advance(self):
        self._start(pos=60)
        self.session.status = PAUSED
        self.worker._fetch_playback(self.session)
        time.sleep(1.2)
        self.session.status = PLAYING
        self.worker._fetch_playback(self.session)
        self._assert_position(60)

    def test_reconnect_to_same_track(self):
        self._start(pos=60)
        time.sleep(1)
        self.session = FakeSession(pos=60, updated=self.session.updated)
        self.worker._sessions_dirty = True
        self._refresh()
        self._assert_position(61)

    def test_seek(self):
        for target in (0, 30, 150):
            with self.subTest(target):
                self._start(pos=90)
                self._timeline(target)
                self._assert_position(target)

    def test_track_change_starts_from_zero(self):
        """곡 변경과 빈 통지, 정상 통지가 어떤 순서로 와도 새 곡은 처음부터"""
        self._start(pos=190)
        self._long_after_track_change()
        self._timeline(0, 0)
        self._change_track()
        self._assert_position(0)
        for end in (0, 150):
            with self.subTest(end=end):
                self._start(pos=190)
                self._change_track()
                self._timeline(0, end)
                self._assert_position(0)


class DetectionSpeedTest(GsmtcCase):
    def test_track_change_is_detected_quickly(self):
        """곡 변경 이벤트나 창 제목 변경 뒤 곧바로 알림 (주기 0.5초를 기다리지 않음)"""
        windows = [youtube_music("A")]
        session = FakeSession("A", pos=1, app_id=FIREFOX)

        async def request_async():
            return manager(session)

        worker, log = GsmtcWorker(), []
        worker._filter = ServiceFilter(sf.DEFAULT_ALLOWED, lambda: list(windows))
        record(log, "track", worker.track_changed)
        found = lambda title: any(t.title == title for _, t in log)

        with mock.patch.object(gsmtc, "_Manager", SimpleNamespace(request_async=request_async), create=True), \
                mock.patch.object(gsmtc, "_AVAILABLE", True):
            threading.Thread(target=worker.run, daemon=True).start()
            self.addCleanup(worker.stop)
            self.assertTrue(wait_until(lambda: found("A")))
            for i, title_delay in enumerate((0, 0, 0, 0.3, 0.35, 0.4)):
                with self.subTest(title_delay=title_delay):
                    time.sleep(0.13)
                    session.title = title = f"S{i}"
                    session.on_properties_changed(session, None)
                    time.sleep(title_delay)
                    windows[0] = youtube_music(title)
                    started = time.monotonic()
                    self.assertTrue(wait_until(lambda: found(title)))
                    self.assertLess(time.monotonic() - started, 0.3)


if __name__ == "__main__":
    unittest.main()
