"""가사 소스 — 실제 라이브러리에 가짜 서버 응답을 연결해 확인"""
import json
import unittest
from unittest import mock

import requests

from src.config import LyricsConfig
from src.lyrics import cache, fetcher as fetcher_module
from src.lyrics.availability import Server, SourceUnavailable
from src.lyrics.fetcher import LyricsFetcher
from src.lyrics.sources import lrclib, netease
from src.media.base import TrackInfo
from src.version import REPO, VERSION
from tests.support import CacheCase, wake_servers


def lrc(*lines: str) -> str:
    return "\n".join(f"[00:{i:02}.00]{line}" for i, line in enumerate(lines * 4))


JAPANESE = lrc("あいう", "かきく", "さしす")
CHINESE = lrc("我爱你", "你好吗", "天空")
ENGLISH = lrc("hello", "world", "again")


class FakeServers:
    """소스별 응답. requests.Session.get을 대신함"""

    def __init__(self):
        self.lrclib: list = []
        self.lrclib_exact: dict | None = None   # 가수와 제목으로 바로 찾은 등록본
        self.netease: dict = {}
        self.netease_lyrics: dict = {}
        self.netease_lyrics_code = 200
        self.asked: list[str] = []   # 요청받은 주소
        self.lrclib_down = False
        self.lrclib_status = 200

    def get(self, _session, url, params=None, **_kwargs):
        self.asked.append(url)
        response = requests.Response()
        response.status_code, response.url = 200, url
        response.encoding = "utf-8"
        if "lrclib" in url:
            if self.lrclib_down:
                raise requests.ConnectionError()
            if self.lrclib_status != 200:
                response.status_code, body = self.lrclib_status, {}
            elif url.endswith("/get"):
                response.status_code, body = (200, self.lrclib_exact) if self.lrclib_exact else (404, {})
            else:
                body = self.lrclib
        elif "search/pc" in url:
            body = self.netease
        else:
            body = ({"lrc": {"lyric": self.netease_lyrics[params["id"]]}} if self.netease_lyrics_code == 200
                    else {"code": self.netease_lyrics_code})
        response._content = json.dumps(body).encode()
        return response


def netease_song(song_id, title, artist, alias=(), duration=0):
    return {"id": song_id, "name": title, "alias": [], "duration": duration * 1000,
            "artists": [{"name": artist, "alias": list(alias)}]}


def lrclib_item(artist, title, synced, duration=0):
    return {"artistName": artist, "trackName": title, "duration": duration, "syncedLyrics": synced,
            "plainLyrics": "\n".join(line[10:] for line in synced.splitlines())}


class ServerCase(CacheCase):
    """가짜 서버에 연결한 검색"""

    def setUp(self):
        super().setUp()
        self.servers = FakeServers()
        servers = self.servers
        for patcher in (
            mock.patch.object(requests.Session, "get", lambda s, url, **k: servers.get(s, url, **k)),
            mock.patch.object(requests.Session, "head", lambda *a, **k: None),
            mock.patch.object(fetcher_module, "_WARM_UPS", {}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.fetcher = LyricsFetcher(LyricsConfig(source_priority=["lrclib", "netease"]))
        self.addCleanup(self.fetcher.shutdown)

    def _search(self, artist, title, duration=0):
        """(소스, 싱크 가사)"""
        _, lrc_text, _, source = self.fetcher._fetch_blocking(TrackInfo(title, artist, duration=duration))
        return source, lrc_text


class SearchTest(ServerCase):
    def test_netease_picks_the_right_song(self):
        self.servers.lrclib_down = True
        wrong = netease_song(1, "LADY", "陈卓", duration=207)
        right = netease_song(2, "LADY", "米津玄師", ["Kenshi Yonezu"], 207)
        self.servers.netease = {"result": {"songs": [wrong, right]}}
        self.servers.netease_lyrics = {1: CHINESE, 2: JAPANESE}
        self.assertEqual(self._search("Kenshi Yonezu", "LADY", 207), ("netease", JAPANESE))

    def test_netease_only_wrong_song(self):
        self.servers.netease = {"result": {"songs": [netease_song(1, "LADY", "陈卓", duration=207)]}}
        self.servers.netease_lyrics = {1: CHINESE}
        self.assertEqual(self._search("Kenshi Yonezu", "LADY", 207), ("none", None))

    def test_netease_request_denied(self):
        self.servers.netease = {"code": 405, "msg": "x"}
        with self.assertRaises(SourceUnavailable):
            self._search("A", "B")
        self.servers.lrclib = [lrclib_item("A", "B", ENGLISH)]
        self.assertEqual(self._search("A", "B"), ("lrclib", ENGLISH))

    def test_no_answer_is_not_missing_lyrics(self):
        """거절·서버 오류·연결 끊김만 구분하고, 기다려도 같은 오류는 가사 없음으로 처리"""
        for status in (403, 429, 503):
            with self.subTest(status), self.assertRaises(SourceUnavailable):
                self.servers.lrclib_status = status
                self._search("A", "B")
            self.assertIsNone(cache.get("a::b"))
            wake_servers()
        self.servers.lrclib_status = 400
        self.assertEqual(self._search("A", "B"), ("none", None))
        cache.clear_all()
        self.servers.lrclib_status, self.servers.lrclib_down = 200, True
        with self.assertRaises(SourceUnavailable):
            self._search("A", "B")

    def test_lrclib(self):
        self.servers.lrclib = [lrclib_item("Third Day", "Tunnel", ENGLISH, 258),
                               lrclib_item("王", "Tunnel", CHINESE, 200)]
        self.assertEqual(self._search("Kyung Ho Kim", "Tunnel"), ("none", None))
        self.servers.lrclib = [lrclib_item("Kenshi Yonezu", "LADY", ENGLISH, 244),
                               lrclib_item("Kenshi Yonezu", "LADY", JAPANESE, 207)]
        self.assertEqual(self._search("Kenshi Yonezu", "LADY", 207), ("lrclib", JAPANESE))


    def test_language_version(self):
        """제목에 적힌 언어로 부른 가사만 사용. 같은 제목의 일본어 가사가 먼저 나와도 다음 후보를 봄"""
        korean = lrc("가나다", "라마바", "사아자")
        title = "To Be Continued (KR Version)"
        self.servers.lrclib = [lrclib_item("QWER", "To Be Continued", JAPANESE, 198)]
        self.assertEqual(self._search("QWER", title, 198), ("none", None))
        cache.clear_all()
        self.servers.lrclib.append(lrclib_item("QWER", "To Be Continued", korean, 196))
        self.assertEqual(self._search("QWER", title, 198), ("lrclib", korean))
        self.servers.netease = {"result": {"songs": [netease_song(1, "To Be Continued", "QWER", duration=198),
                                                     netease_song(2, "To Be Continued", "QWER", duration=196)]}}
        self.servers.netease_lyrics = {1: JAPANESE, 2: korean}
        cache.clear_all()
        self.servers.lrclib = []
        self.assertEqual(self._search("QWER", title, 198), ("netease", korean))

    def test_exact_answer_in_other_language(self):
        """서버가 곧바로 준 등록본이 다른 언어로 부른 가사면 쓰지 않고 더 찾음"""
        korean = lrc("가나다", "라마바", "사아자")
        self.servers.lrclib_exact = lrclib_item("QWER", "To Be Continued (KR Version)", JAPANESE, 198)
        self.servers.lrclib = [lrclib_item("QWER", "To Be Continued (KR Ver.)", korean, 198)]
        self.assertEqual(self._search("QWER", "To Be Continued (KR Version)", 198), ("lrclib", korean))


class IdentityTest(unittest.TestCase):
    def test_lrclib_knows_the_app(self):
        """LRCLIB에 앱의 버전과 실제 저장소 주소를 알림"""
        agent = lrclib._SESSION.headers["User-Agent"]
        self.assertEqual(agent, f"LyricsOverlay/{VERSION} (https://github.com/{REPO})")


class RefusalTest(ServerCase):
    """요청을 거절한 서버를 쉬게 하기"""

    def _count(self, part: str) -> int:
        """주소에 part가 들어간 요청 수. 세고 나면 비움"""
        count = sum(part in url for url in self.servers.asked)
        self.servers.asked.clear()
        return count

    def test_refused_lyrics_are_not_missing(self):
        """곡은 찾았는데 가사를 받을 때 거절당하면 가사 없음으로 저장하지 않음"""
        self.servers.netease = {"result": {"songs": [netease_song(1, "B", "A")]}}
        self.servers.netease_lyrics = {1: ENGLISH}
        self.servers.netease_lyrics_code = 405
        with self.assertRaises(SourceUnavailable):
            self._search("A", "B")
        self.assertIsNone(cache.get("a::b"))
        wake_servers()
        self.servers.netease_lyrics_code = 404   # 이 곡만 가사가 없음
        self.assertEqual(self._search("A", "B"), ("none", None))

    def test_refusing_server_is_left_alone(self):
        """거절한 서버에는 한동안 요청하지 않고, 다른 서버에서는 계속 찾음"""
        self.servers.netease = {"code": 405}
        with self.assertRaises(SourceUnavailable) as refused:
            self._search("A", "B")
        self.assertAlmostEqual(refused.exception.retry_after, 300, delta=5)
        self.assertEqual(self._count("163.com"), 1)
        self.servers.lrclib = [lrclib_item("A", "C", ENGLISH)]
        self.assertEqual(self._search("A", "C"), ("lrclib", ENGLISH))
        self.assertEqual(self._count("163.com"), 0)

    def test_user_can_ask_resting_server(self):
        """직접 고르기는 쉬는 서버에도 요청하고, 서버가 답하면 자동 검색도 다시 요청"""
        self.servers.netease = {"code": 405}
        with self.assertRaises(SourceUnavailable):
            self._search("A", "B")
        with self.assertRaises(SourceUnavailable):
            netease.list_candidates("A", "B")
        self.servers.netease = {"result": {"songs": [netease_song(1, "B", "A")]}}
        self.servers.netease_lyrics = {1: ENGLISH}
        self.assertEqual(len(netease.list_candidates("A", "B")), 1)
        self.assertEqual(self._search("A", "B"), ("netease", ENGLISH))

    def test_connection_error_is_not_refusal(self):
        """인터넷이 끊긴 것은 거절이 아니므로 다시 연결되면 바로 요청"""
        self.servers.lrclib_down = True
        with self.assertRaises(SourceUnavailable) as failed:
            self._search("A", "B")
        self.assertEqual(failed.exception.retry_after, 0)
        self.servers.lrclib_down = False
        self.servers.lrclib = [lrclib_item("A", "B", ENGLISH)]
        self.assertEqual(self._search("A", "B"), ("lrclib", ENGLISH))

    def test_rests_longer_when_refused_again(self):
        """다시 요청해도 거절당하면 점점 오래 쉬고, 서버가 정한 시간이 더 길면 따름"""
        def _refuse(headers=None):
            response = requests.Response()
            response.status_code = 429
            response.headers.update(headers or {})
            return response

        def _rest(**kwargs) -> int:
            with self.assertRaises(SourceUnavailable) as refused:
                server.ask(lambda: _refuse(**kwargs))
            return round(refused.exception.retry_after)

        clock = mock.patch("src.lyrics.availability.time.monotonic", side_effect=lambda: now[0])
        now, server = [1000.0], Server("시험")
        with clock:
            for expected in (300, 600, 1200, 1800, 1800):
                self.assertEqual(_rest(), expected)
                now[0] += 100   # 쉬는 동안에는 요청하지 않고 남은 시간만 알림
                self.assertEqual(_rest(), expected - 100)
                now[0] += expected
            self.assertEqual(server.ask(lambda: "답"), "답")
            self.assertEqual(_rest(headers={"Retry-After": "900"}), 900)   # 답한 뒤에는 처음부터 다시 셈


if __name__ == "__main__":
    unittest.main()
