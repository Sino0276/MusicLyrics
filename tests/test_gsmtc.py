"""재생 감지 — 가짜 재생 세션으로 세션 선택, 위치 추정, 감지 속도 확인"""
import asyncio
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import mock

from PySide6.QtCore import Qt

from src.media import gsmtc, rename, service_filter as sf
from src.media.apple_music import split_album
from src.media.base import PlaybackControls, RepeatMode, TrackInfo
from src.media.gsmtc import GsmtcWorker
from src.media.position import PositionTracker
from src.media.service_filter import ServiceFilter
from tests.support import qt_app, record, wait_until
from tests.test_service_filter import FIREFOX, IDLE, browser_windows, youtube, youtube_music

CLOSED, PLAYING, PAUSED = 0, 4, 5


def controls(**changes) -> SimpleNamespace:
    """플레이어가 받아 주는 조작. 따로 정하지 않으면 모두 가능"""
    names = ("is_play_pause_toggle_enabled", "is_play_enabled", "is_pause_enabled", "is_previous_enabled",
             "is_next_enabled", "is_playback_position_enabled")
    values = {name: changes.get(name, True) for name in names}
    return SimpleNamespace(**values, is_repeat_enabled=changes.get("is_repeat_enabled", False))


def now() -> datetime:
    return datetime.now(timezone.utc)


class FakeSession:
    """GSMTC 세션 흉내"""

    def __init__(self, title="A", status=PLAYING, pos=0.0, end=200.0, updated=None, app_id="SpotifyAB"):
        self.title, self.status, self.pos, self.end = title, status, pos, end
        self.artist = "x"
        self.updated = updated
        self.rate = 1.0
        self.source_app_user_model_id = app_id
        self.reads = 0         # 곡 정보를 읽은 횟수
        self._handlers = []
        self._playback_handlers = []

    def on_playback_changed(self, *_args):
        """재생 여부가 바뀌었다고 알림"""
        for handler in list(self._playback_handlers):
            handler(self, None)

    def add_playback_info_changed(self, handler):
        self._playback_handlers.append(handler)
        return handler

    def on_properties_changed(self, *args):
        """곡 정보가 바뀌었다고 알림"""
        for handler in list(self._handlers):
            handler(*args)

    async def try_get_media_properties_async(self):
        self.reads += 1
        return SimpleNamespace(title=self.title, artist=self.artist, album_title="", thumbnail=None)

    def get_playback_info(self):
        return SimpleNamespace(playback_status=self.status, playback_rate=self.rate, controls=controls())

    def get_timeline_properties(self):
        return SimpleNamespace(position=timedelta(seconds=self.pos),
                               end_time=timedelta(seconds=self.end),
                               last_updated_time=self.updated)

    def add_media_properties_changed(self, handler):
        self._handlers.append(handler)
        return handler

    def remove_media_properties_changed(self, handler):
        self._handlers.remove(handler)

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
        patcher = mock.patch.object(gsmtc, "_PlaybackStatus", SimpleNamespace(PLAYING=PLAYING, CLOSED=CLOSED), create=True)
        patcher.start()
        self.addCleanup(patcher.stop)


class SessionChoiceTest(GsmtcCase):
    def test_follows_allowed_session(self):
        """유튜브와 유튜브 뮤직이 함께 있을 때 유튜브 뮤직만 따라감"""
        windows = [IDLE, youtube("Vid")]
        video = FakeSession("Vid", PLAYING, 50, app_id=FIREFOX)
        music = FakeSession("Song A", PAUSED, 20, app_id=FIREFOX)
        worker, log = GsmtcWorker(), []
        worker._filter = ServiceFilter(sf.DEFAULT_ALLOWED, lambda _app: browser_windows(windows))
        worker.track_changed.connect(lambda t: log.append(t.title))
        worker.media_blocked.connect(lambda _: log.append("차단"))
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

        music.title = "Song B"   # 창 제목이 아직 바뀌지 않았어도 이미 확인한 세션이라 바로 알림
        refresh()
        windows[0] = youtube_music("Song B")
        refresh()
        self.assertEqual(log[-2:], [sf.YOUTUBE_MUSIC, "Song B"])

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


class RestartTest(GsmtcCase):
    """감지가 중단된 채로 남지 않아야 함"""

    def _run(self, request, enough, **changes) -> GsmtcWorker:
        """감지 스레드를 실행하고 조건이 참이 되면 종료"""
        worker = GsmtcWorker([sf.SPOTIFY])
        worker.track_changed.connect(lambda t: self.titles.append(t.title), Qt.DirectConnection)
        patches = {"_Manager": SimpleNamespace(request_async=request), "_RESTART_SEC": (0.01,),
                   "_POLL_SEC": 0.01, "_AVAILABLE": True, **changes}
        with mock.patch.multiple(gsmtc, create=True, **patches):
            thread = threading.Thread(target=worker.run)
            thread.start()
            finished = wait_until(enough)
            worker.stop()
            thread.join(5)
        self.assertTrue(finished)
        self.assertFalse(thread.is_alive())
        return worker

    def setUp(self):
        super().setUp()
        self.titles = []

    def test_windows_does_not_answer_at_first(self):
        """앱을 켤 때 Windows가 재생 정보를 주지 못해도 나중에 감지"""
        requests = []

        async def _request():
            requests.append(1)
            if len(requests) < 3:
                raise OSError("준비되지 않음")
            return manager(FakeSession("A"))

        self._run(_request, lambda: self.titles)
        self.assertEqual((self.titles, len(requests)), (["A"], 3))

    def test_connection_breaks_later(self):
        """감지하던 중에 연결이 끊기면 새로 연결하고, 같은 곡을 다시 알리지 않음"""
        first, second = manager(FakeSession("A")), manager(FakeSession("A"))
        waiting = [first, second]

        async def _request():
            return waiting.pop(0)

        def _done():
            if self.titles and waiting:
                first.get_sessions = mock.Mock(side_effect=OSError("연결이 끊김"))
                worker_session = first.get_current_session()
                worker_session.get_playback_info = mock.Mock(side_effect=OSError("연결이 끊김"))
            return not waiting and reconnected()

        def reconnected():
            return len(second.get_current_session()._handlers) > 1

        self._run(_request, _done)
        self.assertEqual(self.titles, ["A"])

    def test_stops_while_waiting_to_restart(self):
        """다시 시작하기를 기다리는 중에도 바로 종료"""
        asked = []

        async def _request():
            asked.append(1)
            raise OSError("준비되지 않음")

        started = time.monotonic()
        self._run(_request, lambda: asked, _RESTART_SEC=(60,))
        self.assertLess(time.monotonic() - started, 3)


class SeekTest(GsmtcCase):
    """재생 위치 옮기기. 성공했다는 답 대신 위치가 바뀌었는지로 판단"""

    def _seek(self, can=True, answer=True, moves=True, change_track=False) -> tuple:
        """90초로 옮긴 뒤 (요청한 위치, 추정 위치, 실패 알림 수)"""
        session = FakeSession(pos=10, updated=now())
        worker, asked, failed = GsmtcWorker([sf.SPOTIFY]), [], []
        worker.seek_failed.connect(lambda: failed.append(1))
        info = SimpleNamespace(playback_status=PLAYING, playback_rate=1.0, controls=controls(is_playback_position_enabled=can))
        session.get_playback_info = lambda: info

        async def _change(ticks):
            asked.append(ticks / 10_000_000)
            if moves:
                session.pos, session.updated = asked[-1], now()
            if change_track:
                worker._track_key = ("다음 곡",)
            return answer

        session.try_change_playback_position_async = _change

        async def _run():
            await worker._refresh(manager(session))
            await worker._seek(90)

        with mock.patch.object(gsmtc, "_SEEK_WAIT_SEC", 0.1):
            asyncio.run(_run())
        return asked, round(worker.get_position(), -1), len(failed)

    def test_moves(self):
        self.assertEqual(self._seek(), ([90.0], 90, 0))

    def test_failures_are_reported(self):
        for name, case, expected in [
            ("지원하지 않음", {"can": False}, ([], 10, 1)),
            ("거절", {"answer": False, "moves": False}, ([90.0], 10, 1)),
            ("광고 중 — 성공했다고 답하지만 그대로", {"moves": False}, ([90.0], 10, 1)),
            ("그사이 곡이 바뀜", {"moves": False, "change_track": True}, ([90.0], 10, 0)),
        ]:
            with self.subTest(name):
                self.assertEqual(self._seek(**case), expected)

    def test_without_a_song(self):
        """감지를 시작하기 전에 요청해도 오류 없이 실패로 알림"""
        worker, failed = GsmtcWorker(), []
        worker.seek_failed.connect(lambda: failed.append(1))
        worker.seek(10)
        asyncio.run(worker._seek(10))
        self.assertEqual(len(failed), 2)


class CommandTest(GsmtcCase):
    """재생·일시정지, 이전 곡, 다음 곡"""

    def _send(self, method: str, can=None, status=PLAYING, answer=True) -> tuple:
        """조작한 뒤 (세션이 받은 요청, 실패 알림 수, 알려 준 가능한 조작)"""
        session, asked, failed, shown = FakeSession(status=status), [], [], []
        session.get_playback_info = lambda: SimpleNamespace(
            playback_status=status, playback_rate=1.0, controls=can or controls())
        for name in ("try_toggle_play_pause", "try_play", "try_pause", "try_skip_previous", "try_skip_next"):
            async def _answer(name=name):
                asked.append(name)
                if isinstance(answer, Exception):
                    raise answer
                return answer
            setattr(session, f"{name}_async", _answer)
        worker = GsmtcWorker([sf.SPOTIFY])
        worker.command_failed.connect(lambda: failed.append(1))
        worker.controls_changed.connect(shown.append)

        async def _run():
            worker._loop = asyncio.get_running_loop()
            await worker._refresh(manager(session))
            getattr(worker, method)()
            await asyncio.sleep(0.02)

        asyncio.run(_run())
        return asked, len(failed), shown[-1]

    def test_commands(self):
        everything = PlaybackControls(True, True, True, repeat=True)
        only_separate = controls(is_play_pause_toggle_enabled=False)
        for name, args, expected in [
            ("재생·일시정지", ("toggle_playback",), ["try_toggle_play_pause"]),
            ("한 번에 바꾸지 못하는 플레이어 — 재생 중", ("toggle_playback", only_separate), ["try_pause"]),
            ("한 번에 바꾸지 못하는 플레이어 — 멈춤", ("toggle_playback", only_separate, PAUSED), ["try_play"]),
            ("이전 곡", ("previous_track",), ["try_skip_previous"]),
            ("다음 곡", ("next_track",), ["try_skip_next"]),
        ]:
            with self.subTest(name):
                self.assertEqual(self._send(*args), (expected, 0, everything))

    def test_failures_are_reported(self):
        for answer in (False, OSError("닫힘")):
            with self.subTest(answer=answer):
                self.assertEqual(self._send("next_track", answer=answer)[:2], (["try_skip_next"], 1))
        worker, failed = GsmtcWorker(), []   # 감지를 시작하기 전
        worker.command_failed.connect(lambda: failed.append(1))
        worker.toggle_playback()
        asyncio.run(worker._send(lambda session: session.try_play_async()))
        self.assertEqual(len(failed), 2)

    def test_supported_controls(self):
        """브라우저의 영상처럼 앞뒤 곡이 없거나, 멈춘 동안 일시정지를 받지 않는 플레이어"""
        video = controls(is_previous_enabled=False, is_next_enabled=False, is_play_pause_toggle_enabled=False,
                         is_pause_enabled=False)
        for status, can_toggle in ((PAUSED, True), (PLAYING, False)):
            self.assertEqual(self._send("toggle_playback", video, status)[2],
                             PlaybackControls(toggle=can_toggle, repeat=True))


class RepeatTest(GsmtcCase):
    """한 곡 반복 — 곡이 끝나기 직전에 처음으로 옮김"""

    def _watch(self, repeat=True, status=PLAYING, moves=True, answer=True, end=200.0, left=1.3, seconds=0.9,
               then=None, rate=1.0) -> tuple:
        """끝나기 left초 전부터 지켜본 뒤 (옮긴 때의 남은 시간들, 곡 이름과 실패 알림의 순서, 마지막 위치).

        then은 (몇 초 뒤, 세션을 받아 할 일)
        """
        session = FakeSession(status=status, pos=200.0 - left, end=end, updated=now())
        session.rate = rate
        sessions = [session]
        worker, asked, log = GsmtcWorker([sf.SPOTIFY]), [], []
        worker.track_changed.connect(lambda track: log.append(track.title), Qt.DirectConnection)
        worker.repeat_failed.connect(lambda: log.append("실패"), Qt.DirectConnection)

        async def _change(ticks):
            asked.append((ticks, 200.0 - worker.get_position()))
            if moves:
                session.pos, session.updated = 0.0, now()
            return answer

        session.try_change_playback_position_async = _change

        async def _run():
            worker._loop = asyncio.get_running_loop()
            worker._running = True
            worker.set_repeat(RepeatMode.ONE if repeat else RepeatMode.OFF)
            windows = SimpleNamespace(
                get_sessions=lambda: list(sessions), get_current_session=lambda: None,
                add_sessions_changed=lambda _: 1, remove_sessions_changed=lambda _: None)
            with mock.patch.object(gsmtc, "_Manager", create=True) as manager_class:
                manager_class.request_async = mock.AsyncMock(return_value=windows)
                watching = asyncio.create_task(worker._watch_media())
                if then:
                    await asyncio.sleep(then[0])
                    then[1](session, sessions)
                    worker._sessions_dirty = True
                await asyncio.sleep(seconds)
                worker._running = False
                await watching

        asyncio.run(_run())
        return asked, log, worker.get_position()

    @staticmethod
    def _next_song(session, _sessions):
        """플레이어가 다음 곡을 처음부터 재생"""
        session.title, session.pos, session.end, session.updated = "B", 0.0, 180.0, now()
        session.on_properties_changed(session, None)

    def test_goes_back_just_before_the_end(self):
        asked, log, position = self._watch()
        self.assertEqual(([ticks for ticks, _ in asked], log), ([0], ["A"]))
        self.assertAlmostEqual(asked[0][1], 1.0, delta=0.25)
        self.assertLess(position, 2.0)

    def test_fast_playback(self):
        """배속이면 그만큼 일찍 옮김"""
        self.assertAlmostEqual(self._watch(left=2.6, rate=2.0)[0][0][1], 2.0, delta=0.4)

    def test_does_not_go_back(self):
        for name, case in (("반복 꺼짐", {"repeat": False}), ("일시정지", {"status": PAUSED}),
                           ("곡 길이를 모름", {"end": 0.0}), ("아직 남음", {"left": 60.0})):
            with self.subTest(name):
                self.assertEqual(self._watch(**case, seconds=0.5)[:2], ([], ["A"]))

    def test_failure_is_reported_after_next_song(self):
        """옮기지 못하면 되풀이하지 않고, 안내가 바로 지워지지 않게 다음 곡으로 넘어간 뒤에 알림"""
        for name, case in (("성공했다고 답하지만 그대로", {}), ("거절", {"answer": False})):
            with self.subTest(name):
                asked, log, _ = self._watch(moves=False, left=1.1, then=(1.1, self._next_song), seconds=0.5, **case)
                self.assertEqual((len(asked), log), (1, ["A", "B", "실패"]))

    def test_failure_is_reported_when_nothing_follows(self):
        """마지막 곡이라 끝에서 멈춘 때"""
        def _stop(session, _sessions):
            session.status = PAUSED
            session.on_playback_changed(session)

        with mock.patch.object(gsmtc, "_REPEAT_RESULT_SEC", 0.5):
            self.assertEqual(self._watch(moves=False, left=1.1, then=(1.1, _stop), seconds=0.8)[1], ["A", "실패"])

    def test_waking_up_does_not_restart_the_song(self):
        """PC가 잠든 시간까지 재생한 것으로 추정해 노래 중간에 처음으로 옮기면 안 됨"""
        worker = GsmtcWorker([sf.SPOTIFY])
        worker._session, worker._track, worker._repeat = object(), TrackInfo("A", "x", duration=200.0), True
        worker._start_task = lambda work: (work.close(), self.fail("처음으로 옮김"))
        worker._tracker.set_playing(True)
        worker._tracker._set(3690.0)
        self.assertEqual(worker._repeat_if_ending(), float("inf"))

    def test_no_false_failure(self):
        """곡 제목 그대로 광고가 나왔다가 노래가 이어지거나, 플레이어를 닫은 때"""
        def _song_resumes(session, _sessions):
            session.pos, session.updated = 90.0, now()

        with mock.patch.object(gsmtc, "_REPEAT_RESULT_SEC", 0.5), mock.patch.object(gsmtc, "_ENDED_SEC", 0.1):
            for name, case in (("광고", {"then": (1.1, _song_resumes)}),
                               ("옮긴 뒤 닫음", {"then": (0.3, lambda _, sessions: sessions.clear())}),
                               ("옮기기 전에 닫음", {"left": 1.6, "then": (0.1, lambda _, sessions: sessions.clear())})):
                with self.subTest(name):
                    log = self._watch(moves=False, **{"left": 1.1, "seconds": 1.2, **case})[1]
                    self.assertEqual(log, ["A"])

    def test_every_time_the_song_ends(self):
        worker = GsmtcWorker([sf.SPOTIFY])
        worker._session, worker._track, worker._repeat = object(), TrackInfo("A", "x", duration=200.0), True
        started = []
        worker._start_task = lambda work: (work.close(), started.append(1))
        worker._tracker.set_playing(True)
        for position in (199.5, 199.6, 0.0, 100.0, 199.5):
            worker._tracker._set(position)
            worker._repeat_if_ending()
        self.assertEqual(len(started), 2)


class PlayerRepeatTest(GsmtcCase):
    """플레이어의 반복 기능 — 있으면(Spotify) 그것을 쓰고, 없을 때만(브라우저) 직접 처리"""

    def setUp(self):
        super().setUp()
        self.worker, self.modes, self.shown = GsmtcWorker([sf.SPOTIFY, sf.OTHER]), [], []
        self.worker.repeat_changed.connect(self.modes.append)
        self.worker.controls_changed.connect(self.shown.append)
        self.spotify = self._player("SpotifyAB", True)

    def _player(self, app_id, has_repeat) -> FakeSession:
        session = FakeSession(app_id=app_id, pos=199.5, updated=now())
        session.asked, session.mode, session.can = [], 0 if has_repeat else None, has_repeat
        session.get_playback_info = lambda: SimpleNamespace(
            playback_status=PLAYING, playback_rate=1.0, auto_repeat_mode=session.mode,
            controls=controls(is_repeat_enabled=session.can))

        async def _change(mode):
            session.asked.append(int(mode))
            session.mode = int(mode)
            session.on_playback_changed(session)
            return True

        session.try_change_auto_repeat_mode_async = _change
        return session

    def _run(self, session, *steps):
        """세션을 따라가며 차례로 실행"""
        async def _steps():
            self.worker._loop, self.worker._wake = asyncio.get_running_loop(), asyncio.Event()
            self.worker._sessions_dirty = True
            await self.worker._refresh(manager(session))
            for step in steps:
                step()
                await asyncio.sleep(0.02)
        asyncio.run(_steps())

    def test_uses_player_repeat(self):
        choose = [lambda mode=mode: self.worker.set_repeat(mode) for mode in (RepeatMode.ALL, RepeatMode.ONE)]
        self._run(self.spotify, *choose, lambda: self.assertEqual(self.worker._repeat_if_ending(), float("inf")))
        self.assertEqual(self.spotify.asked, [2, 1])   # Windows의 값: 2는 전체, 1은 한 곡
        self.assertEqual(self.modes, [RepeatMode.OFF, RepeatMode.ALL, RepeatMode.ONE])
        self.assertEqual((self.shown[-1].repeat, self.shown[-1].repeat_all), (True, True))
        self.assertFalse(self.worker._repeat or self.worker._repeat_tried)   # 직접 처리하지 않음

    def test_follows_changes_made_in_player(self):
        """플레이어에서 바꾼 것도 따르고, 곡이 바뀌는 순간 반복을 못 한다고 알려 와도 그대로 둠"""
        def _between_songs():
            self.spotify.mode, self.spotify.can = None, False
            self.spotify.on_playback_changed(self.spotify)
            self.worker.set_repeat(RepeatMode.OFF)

        self.spotify.mode = 1
        self._run(self.spotify, _between_songs)
        self.assertEqual(self.modes, [RepeatMode.ONE, RepeatMode.OFF])   # 직접 처리하는 쪽으로 바뀌지 않고 플레이어에 요청
        self.assertEqual(self.spotify.asked, [0])

    def test_browser_repeat_is_separate(self):
        """브라우저에서 켠 한 곡 반복은 플레이어의 반복을 건드리지 않음"""
        browser = self._player("어떤브라우저", False)
        self._run(browser, lambda: self.worker.set_repeat(RepeatMode.ONE))
        self.assertEqual((browser.asked, self.modes[-1], self.worker._repeat), ([], RepeatMode.ONE, True))
        self.assertEqual((self.shown[-1].repeat, self.shown[-1].repeat_all), (True, False))
        self.spotify.title = "B"
        self._run(self.spotify)
        self.assertEqual((self.modes[-1], self.spotify.asked), (RepeatMode.OFF, []))

    def test_closing_player_clears_repeat(self):
        """반복을 켜 둔 Spotify를 닫아도 트레이에 반복이 켜진 것으로 보였음"""
        self.spotify.mode = 1
        self._run(self.spotify, self.worker._stop_following)
        self.assertEqual(self.modes, [RepeatMode.ONE, RepeatMode.OFF])
        self.worker._stop_following()   # 허용하지 않은 재생만 있으면 0.5초마다 불림
        self.assertEqual(len(self.modes), 2)

    def test_without_library(self):
        """반복용 라이브러리가 설치되지 않아도 한 곡 반복은 됨"""
        with mock.patch.object(gsmtc, "_PLAYER_REPEAT", {}):
            self._run(self.spotify, lambda: self.worker.set_repeat(RepeatMode.ONE))
        self.assertEqual((self.spotify.asked, self.modes[-1], self.worker._repeat), ([], RepeatMode.ONE, True))


class AppleMusicTest(GsmtcCase):
    """Apple Music 앱은 가수 칸에 "가수 — 앨범"을 넣고 앨범 칸은 비워 보냄"""

    def test_album_is_split_from_artist(self):
        for artist, album, expected in (
                ("Queen \u2014 Jazz", "", ("Queen", "Jazz")),
                ("Queen \u2013 Jazz", "", ("Queen", "Jazz")),
                ("Queen \u2014 Live \u2014 1979", "", ("Queen", "Live \u2014 1979")),
                ("Queen \u2014 Jazz", "Jazz", ("Queen", "Jazz")),
                ("A \u2014 B", "Jazz", ("A \u2014 B", "Jazz")),   # 이름에 줄표가 있는 가수
                ("AC-DC", "", ("AC-DC", "")), ("Queen", "", ("Queen", "")), ("", "", ("", ""))):
            with self.subTest(artist, album=album):
                self.assertEqual(split_album(artist, album), expected)

    def test_track_has_only_artist(self):
        """검색과 저장에 쓰는 곡 정보에도 가수만 들어감. 다른 앱의 가수는 그대로 둠"""
        for app_id, expected in (("AppleInc.AppleMusicWin_nzyj5cx40ttqa!App", ("Queen", "Jazz")),
                                 ("SpotifyAB", ("Queen \u2014 Jazz", ""))):
            with self.subTest(app_id):
                worker, tracks, services = GsmtcWorker(), [], []
                worker.track_changed.connect(tracks.append)
                worker.service_changed.connect(services.append)
                session = FakeSession(app_id=app_id)

                async def _props():
                    return SimpleNamespace(title="A", artist="Queen \u2014 Jazz", album_title="", thumbnail=None)

                session.try_get_media_properties_async = _props
                worker._sessions_dirty = True
                asyncio.run(worker._refresh(manager(session)))
                self.assertEqual((tracks[-1].artist, tracks[-1].album), expected)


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

    def test_playback_speed(self):
        """배속으로 들으면 가사가 15초마다 몇 초씩 밀렸다가 돌아왔음"""
        clock = [100.0]
        utc = now()
        tracker = PositionTracker(lambda: clock[0], lambda: utc + timedelta(seconds=clock[0] - 100))
        tracker.set_playing(True)
        tracker.update(60, 200, utc)
        clock[0] += 10
        tracker.set_rate(1.5)                # 바꾸기 전까지는 보통 속도로 흐름
        clock[0] += 10
        self.assertAlmostEqual(tracker.position(), 85)
        self.assertAlmostEqual(tracker.position(ago=0.2), 84.7)
        tracker.update(90, 200, utc + timedelta(seconds=18))   # 2초 전의 위치를 이제 받음
        self.assertAlmostEqual(tracker.position(), 93)
        tracker.set_playing(False)
        tracker.set_rate(0.0)                # 멈추면 0으로 알려 오는 플레이어가 있음
        clock[0] += 5
        self.assertAlmostEqual(tracker.position(ago=0.2), 93)
        tracker.set_playing(True)
        for rate in (0.0, None):             # 재생 중에 알려 주지 않으면 보통 속도
            tracker.set_rate(rate)
            clock[0] += 1
        self.assertAlmostEqual(tracker.position(), 95)

    def test_speed_comes_from_player(self):
        self._start(pos=60)
        self.session.rate = 2.0
        self.worker._fetch_playback(self.session)
        self.worker._tracker._position_ts -= 10
        self._assert_position(80)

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


class RenameTest(GsmtcCase):
    """유튜브 뮤직이 재생 중에 제목을 다른 언어로 바꿔도 같은 곡으로 이어 감"""

    def setUp(self):
        super().setUp()
        self.clock, self.utc, self.log = 1000.0, now(), []
        for target, name, value in ((gsmtc.time, "monotonic", lambda: self.clock),
                                    (rename, "datetime", SimpleNamespace(now=lambda _tz: self.utc))):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.session = FakeSession("怪獣", pos=0, end=200.0, updated=self.utc)
        self.worker = GsmtcWorker([sf.SPOTIFY])
        self.worker._rename._clock = self.worker._tracker._clock = lambda: self.clock
        self.worker._tracker._utc_now = lambda: self.utc
        self.worker._tracker.reset()
        self.worker.track_changed.connect(lambda t: self.log.append(("곡", t.title)))
        self.worker.track_renamed.connect(lambda t: self.log.append(("이름", t.title, t.duration)))
        self._pass(0)
        self.log.clear()

    def _pass(self, seconds, **changes):
        """시간을 보낸 뒤 재생 정보를 바꾸고 다시 판정"""
        self.clock += seconds
        self.utc += timedelta(seconds=seconds)
        for name, value in changes.items():
            setattr(self.session, name, value)
        if "pos" in changes:   # 플레이어가 위치를 새로 알려 줌
            self.session.updated = self.utc
            self.worker._fetch_timeline(self.session)
        if "title" in changes:
            self.session.on_properties_changed(self.session, None)
        asyncio.run(self.worker._refresh(manager(self.session)))

    def test_renamed_soon_after_start(self):
        """곡이 시작되고 2~10초 만에 바뀌는 경우가 가장 많음"""
        self._pass(2, title="Kaiju")
        self._pass(1)
        self.assertEqual(self.log, [])   # 확실해질 때까지 보여 주던 가사를 유지
        self._pass(12, pos=15)
        self.assertEqual(self.log, [("이름", "Kaiju", 200.0)])
        self._pass(10)
        self._pass(1, title="怪獣")      # 다시 돌아와도 같은 곡
        self._pass(5, pos=31)
        self.assertEqual(self.log[1:], [("이름", "怪獣", 200.0)])

    def test_renamed_without_new_position(self):
        """플레이어가 위치를 새로 알려 주지 않아도 길이가 계속 같으면 같은 곡"""
        self._pass(2, title="Kaiju")
        self._pass(21)
        self.assertEqual(self.log, [("이름", "Kaiju", 200.0)])

    def test_next_song_of_same_artist(self):
        """같은 가수의 다음 곡. 제목과 길이 중 무엇이 먼저 오든 새 곡이고, 길이도 새 곡의 것"""
        self._pass(60, title="Idol")
        self.assertEqual(self.log, [])
        self._pass(0.3, pos=0, end=150.0)
        self.assertEqual(self.log, [("곡", "Idol")])
        self.assertEqual(self.worker._track.duration, 150.0)

        self._pass(60, pos=0, end=180.0)
        self._pass(0.3, title="夜")
        self.assertEqual(self.log[1:], [("곡", "夜")])
        self.assertEqual(self.worker._track.duration, 180.0)

    def test_not_a_rename(self):
        """이름만 바뀐 것일 수 없으면 기다리지 않음"""
        artist = "x"

        async def _props():
            return SimpleNamespace(title=self.session.title, artist=artist, album_title="", thumbnail=None)

        self.session.try_get_media_properties_async = _props
        self._pass(60, title="怪物")   # 같은 언어의 다른 제목
        self._pass(60, pos=1, end=190.0)
        artist = "y"
        self._pass(30, title="Idol")   # 다른 가수
        self._pass(1, pos=188, end=190.0)
        self._pass(0, title="夜")      # 곡이 끝날 무렵
        self.assertEqual(self.log, [("곡", "怪物"), ("곡", "Idol"), ("곡", "夜")])


class ReadingTest(GsmtcCase):
    """곡 정보는 바뀌었을 때만 읽어 평소 CPU 사용을 줄임"""

    def setUp(self):
        super().setUp()
        self.now = 1000.0
        patcher = mock.patch.object(gsmtc.time, "monotonic", lambda: self.now)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.titles = []
        self.session = FakeSession("A")
        self.worker = GsmtcWorker()
        self.worker.track_changed.connect(lambda track: self.titles.append(track.title))

    def _pass(self, seconds):
        """0.5초마다 다시 판정하며 시간을 보냄. 그동안 곡 정보를 읽은 횟수를 반환"""
        before = self.session.reads
        for _ in range(int(seconds / gsmtc._POLL_SEC)):
            self.now += gsmtc._POLL_SEC
            asyncio.run(self.worker._refresh(manager(self.session)))
        return self.session.reads - before

    def test_reads_rarely_while_nothing_changes(self):
        self._pass(5)
        self.assertLessEqual(self._pass(60), 60 / gsmtc._REREAD_SEC)
        self.assertEqual(self.titles, ["A"])

    def test_late_value_after_event_is_found(self):
        """바뀌었다는 알림이 먼저 오고 값이 나중에 바뀌는 경우"""
        self._pass(10)
        self.session.on_properties_changed(self.session, None)
        self._pass(1)
        self.session.title = "B"
        self._pass(0.5)
        self.assertEqual(self.titles[-1], "B")

    def test_missed_event_is_recovered(self):
        self._pass(10)
        self.session.title = "B"
        self._pass(gsmtc._REREAD_SEC)
        self.assertEqual(self.titles[-1], "B")

    def test_handlers_do_not_pile_up(self):
        """세션 목록을 다시 읽어도 이전 알림은 해제"""
        for _ in range(5):
            self.worker._sessions_dirty = True
            self._pass(0.5)
        self.assertLessEqual(len(self.session._handlers), 2)   # 지켜보기와 따라가기


class ClosedPlayerTest(GsmtcCase):
    """플레이어를 닫아도 마지막 곡의 가사가 남던 문제"""

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(gsmtc, "_ENDED_SEC", .2)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.worker, self.log = GsmtcWorker(), []
        self.worker.track_changed.connect(lambda t: self.log.append(t.title), Qt.DirectConnection)
        self.worker.media_ended.connect(lambda: self.log.append("끝"), Qt.DirectConnection)
        self.worker.media_blocked.connect(lambda _: self.log.append("차단"), Qt.DirectConnection)
        self.session = FakeSession("곡")
        self._refresh(self.session)
        self.assertEqual(self.log, ["곡"])

    def _refresh(self, *sessions, seconds=0.0):
        """이 세션들만 있는 상태로 seconds 동안 판정을 되풀이"""
        deadline = time.monotonic() + seconds
        while True:
            self.worker._sessions_dirty = True
            asyncio.run(self.worker._refresh(SimpleNamespace(
                get_sessions=lambda: list(sessions), get_current_session=lambda: None)))
            if time.monotonic() >= deadline:
                return
            time.sleep(.05)

    def test_closed(self):
        """사라지거나 제목 없이 남으면 한 번만 알리고, 같은 곡을 다시 틀면 새로 알림"""
        other = FakeSession("영상", PAUSED, app_id="Unknown.App")
        for name, left in [("사라짐", []), ("멈춘 다른 재생만 남음", [other]), ("제목 없이 남음", None)]:
            with self.subTest(name):
                self.log.clear()
                if left is None:
                    self.session.title, self.session.status = "", PAUSED
                    left = [self.session]
                self._refresh(*left, seconds=.5)
                self.assertEqual(self.log, ["끝"])
                self.session = FakeSession("곡")
                self._refresh(self.session)
                self.assertEqual(self.log, ["끝", "곡"])

    def test_closed_session_left_in_list(self):
        """멈춘 채로 창을 닫으면 목록에 남은 닫힌 세션이 마지막 곡을 계속 답해, 가사가 사라지지 않았음"""
        self.session.status = PAUSED
        self._refresh(self.session)
        self.session.status = CLOSED
        self._refresh(self.session, seconds=.5)
        self.assertEqual(self.log, ["곡", "끝"])

    def test_paused_without_artist_is_not_followed(self):
        """곡을 열지 않은 유튜브 뮤직은 가수 없이 이름만 알려 옴. 이것을 따라가 닫은 플레이어의 가사가 남았음"""
        empty, song = FakeSession("YouTube Music", PAUSED), FakeSession("다른 곡", PAUSED)
        empty.artist = ""
        self._refresh(empty, seconds=.5)
        self.assertEqual(self.log, ["곡", "끝"])
        self._refresh(empty, song)
        self.assertEqual(self.log, ["곡", "끝", "다른 곡"])

    def test_paused_song_of_other_app_while_skipping(self):
        """곡을 넘기는 짧은 동안 다른 앱에 멈춰 둔 곡의 가사가 나왔음"""
        other = FakeSession("멈춰 둔 곡", PAUSED, app_id="SpotifyAB.2")
        self._refresh(other, self.session)
        # 파이어폭스: 다음 곡을 멈춘 상태로 먼저 알림 (세션 객체가 그대로일 때와 바뀔 때)
        self.session.title, self.session.status = "곡 2", PAUSED
        self._refresh(other, self.session)
        self.session.status = PLAYING
        self._refresh(other, self.session)
        self._refresh(other, FakeSession("곡 3", PAUSED))
        # 크롬: 세션이 사라졌다가 다시 나타남
        self._refresh(other, seconds=.1)
        self._refresh(other, FakeSession("곡 4"))
        self.assertEqual(self.log, ["곡", "곡 2", "곡 3", "곡 4"])
        # 돌아오지 않으면 닫은 것이므로 멈춰 둔 곡으로 옮김
        with mock.patch.object(gsmtc, "_CHANGING_SEC", .1):
            self._refresh(other, seconds=.3)
        self.assertEqual(self.log[4:], ["멈춰 둔 곡"])

    def test_blocked_video_of_other_app_while_skipping(self):
        """꺼 둔 서비스의 영상이 함께 재생 중이면, 곡을 넘길 때 멈춰 둔 곡이나 빈 화면이 잠깐 나왔음"""
        video, paused = FakeSession("영상", app_id="Unknown.App"), FakeSession("멈춰 둔 곡", PAUSED, app_id="SpotifyAB.2")
        for name, others in (("멈춘 곡도 있음", (video, paused)), ("영상만 있음", (video,))):
            with self.subTest(name):
                self.log.clear()
                self._refresh(*others, seconds=.1)
                self._refresh(*others, FakeSession(name))
                self.assertEqual(self.log, [name])
        # 듣던 플레이어에서 꺼 둔 것을 재생하면 기다리지 않고 바로 비움
        self._refresh(FakeSession("영상", app_id="Unknown.App"), self.session)
        with mock.patch.object(self.worker._filter, "decide", return_value=(sf.Decision.BLOCK, sf.YOUTUBE)):
            self._refresh(self.session)
        self.assertEqual(self.log[-1], "차단")

    def test_reason_of_blocked_media(self):
        """판별한 서비스를 함께 알리고, 이유가 바뀌면 다시 알리고, 재생이 끝나면 지움"""
        reasons = []
        self.worker.media_blocked.connect(reasons.append, Qt.DirectConnection)
        video = FakeSession("영상", app_id="Unknown.App")
        with mock.patch.object(gsmtc, "_CHANGING_SEC", 0):
            for service in (sf.OTHER, sf.OTHER, sf.YOUTUBE):
                with mock.patch.object(self.worker._filter, "decide", return_value=(sf.Decision.BLOCK, service)):
                    self._refresh(video)
            self.assertEqual(reasons, [sf.OTHER, sf.YOUTUBE])
            self.log.clear()
            self._refresh(seconds=.4)
            self.assertEqual(self.log, ["끝"])

    def test_playing_song_of_other_app_is_followed_at_once(self):
        """다른 앱이 재생 중이면 기다리지 않고 바로 옮김"""
        self._refresh(FakeSession("다른 곡", app_id="SpotifyAB.2"))
        self.assertEqual(self.log, ["곡", "다른 곡"])

    def test_ad_without_artist(self):
        """가수 없는 광고가 나오는 동안 멈춰 있는 다른 플레이어로 넘어가거나 닫은 것으로 보지 않음"""
        self.session.title, self.session.artist = "광고", ""
        self._refresh(self.session, FakeSession("다른 곡", PAUSED, app_id="SpotifyAB.2"), seconds=.5)
        self.assertEqual(self.log, ["곡"])
        self.assertIs(self.worker._session, self.session)   # 놓으면 다음 곡이 광고의 길이를 받음

    def test_next_song_does_not_get_old_length(self):
        """제목 없이 남은 플레이어에서 다른 곡을 틀면, 아직 남은 이전 곡의 길이를 쓰지 않음"""
        tracks = []
        self.worker.track_changed.connect(tracks.append, Qt.DirectConnection)
        for title, expected in [("다음 곡", 0.0), ("다음 곡", 300.0)]:
            self.session.title, self.session.status = "", PAUSED
            self._refresh(self.session, seconds=.4)
            self.session.title, self.session.status = title, PLAYING
            self._refresh(self.session)
            self.assertEqual(tracks[-1].duration, expected)
            self.session.end = 300.0
            self.worker._fetch_timeline(self.session)
            self.assertEqual(tracks[-1].duration, 300.0)

    def test_failed_reads_are_not_counted(self):
        """Windows가 답하지 못한 시간은 플레이어가 사라진 시간으로 세지 않음"""
        steps = iter(["없음", *["오류"] * 6, "없음"])

        async def refresh(_manager):
            step = next(steps, None)
            if step is None:
                self.worker._running = False
            elif step == "오류":
                raise OSError
            elif self.worker._has_ended(False):
                self.log.append("끝")
            return False

        async def request_async():
            return manager(self.session)

        self.worker._running = True
        with mock.patch.object(gsmtc, "_Manager", SimpleNamespace(request_async=request_async), create=True), \
                mock.patch.object(gsmtc, "_POLL_SEC", .05), mock.patch.object(self.worker, "_refresh", refresh), \
                mock.patch.object(gsmtc.log, "exception"):
            asyncio.run(self.worker._watch_media())
        self.assertEqual(self.log, ["곡"])

    def test_not_closed(self):
        """일시정지했거나, 잠깐 비었거나, 목록을 다시 읽어 객체만 바뀐 것은 닫은 것이 아님"""
        self.session.status = PAUSED
        self._refresh(self.session, seconds=.4)
        for _ in range(3):
            self._refresh()
            time.sleep(.1)
            self._refresh(FakeSession("곡", PAUSED))
        self.assertEqual(self.log, ["곡"])


class LateDurationTest(GsmtcCase):
    def test_same_length_as_previous_song(self):
        """길이가 같은 곡이 이어지면 곡 길이를 끝까지 알 수 없어, 한 곡 반복도 되지 않았음"""
        for name, pass_time in (
                ("새로 알려 온 길이", lambda s: setattr(s, "updated", now() + timedelta(seconds=4))),
                ("새 통지 없이 시간이 지남", lambda _: setattr(self, "waited", 21.0))):
            with self.subTest(name):
                self.waited = 0.0
                session, worker, tracks = FakeSession("A", updated=now()), GsmtcWorker([sf.SPOTIFY]), []
                worker.track_changed.connect(tracks.append, Qt.DirectConnection)
                clock = time.monotonic
                with mock.patch.object(gsmtc.time, "monotonic", lambda: clock() + self.waited):
                    asyncio.run(worker._refresh(manager(session)))
                    session.title = "B"
                    session.on_properties_changed(session, None)
                    asyncio.run(worker._refresh(manager(session)))
                    self.assertEqual([track.duration for track in tracks], [200.0, 0.0])   # 아직 이전 곡의 것일 수 있음
                    pass_time(session)
                    worker._fetch_timeline(session)
                    asyncio.run(worker._refresh(manager(session)))
                    self.assertEqual(tracks[-1].duration, 200.0)

    def test_length_after_second_notice(self):
        """곡 정보가 한 번 더 온 뒤에 길이가 오면, 처음 알린 객체에 채워지지 않던 문제"""
        for second_notice_first in (True, False):
            with self.subTest(second_notice_first=second_notice_first):
                worker, tracks, session = GsmtcWorker(), [], FakeSession("곡", end=0.0)
                worker.track_changed.connect(tracks.append, Qt.DirectConnection)

                def length():
                    session.end, session.updated = 150.0, now()
                    worker._fetch_timeline(session)

                def notice():
                    session.on_properties_changed(session, None)
                    asyncio.run(worker._refresh(manager(session)))

                asyncio.run(worker._refresh(manager(session)))
                for step in (notice, length) if second_notice_first else (length, notice):
                    step()
                self.assertEqual([t.duration for t in tracks], [150.0])


class DetectionSpeedTest(GsmtcCase):
    def test_track_change_is_detected_quickly(self):
        """곡 변경 이벤트나 창 제목 변경 뒤 곧바로 알림 (주기 0.5초를 기다리지 않음)"""
        windows = [youtube_music("A")]
        session = FakeSession("A", pos=1, app_id=FIREFOX)

        async def request_async():
            return manager(session)

        worker, log = GsmtcWorker(), []
        worker._filter = ServiceFilter(sf.DEFAULT_ALLOWED, lambda _app: browser_windows(windows))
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
