"""가사 소스 — 실제 라이브러리에 가짜 서버 응답을 연결해 확인"""
import json
import unittest
from types import SimpleNamespace
from unittest import mock

import requests

from src.config import LyricsConfig
from src.lyrics import cache, fetcher as fetcher_module
from src.lyrics.availability import SourceUnavailable
from src.lyrics.fetcher import LyricsFetcher
from src.lyrics.matching import TrackMatcher
from src.lyrics.sources import azlyrics, genius
from src.media.base import TrackInfo
from tests.support import CacheCase


def lrc(*lines: str) -> str:
    return "\n".join(f"[00:{i:02}.00]{line}" for i, line in enumerate(lines * 4))


JAPANESE = lrc("あいう", "かきく", "さしす")
CHINESE = lrc("我爱你", "你好吗", "天空")
ENGLISH = lrc("hello", "world", "again")


class FakeServers:
    """소스별 응답. requests.Session.get을 대신함"""

    def __init__(self):
        self.lrclib: list = []
        self.netease: dict = {}
        self.netease_lyrics: dict = {}
        self.musixmatch: list = []
        self.musixmatch_status = 200
        self.lrclib_down = False
        self.lrclib_status = 200

    def get(self, _session, url, params=None, **_kwargs):
        response = requests.Response()
        response.status_code, response.url = 200, url
        response.encoding = "utf-8"
        if "lrclib" in url:
            if self.lrclib_down:
                raise requests.ConnectionError()
            if self.lrclib_status != 200:
                response.status_code, body = self.lrclib_status, {}
            elif url.endswith("/get"):
                response.status_code, body = 404, {}
            else:
                body = self.lrclib
        elif "search/pc" in url:
            body = self.netease
        elif "song/lyric" in url:
            body = {"lrc": {"lyric": self.netease_lyrics[params["id"]]}}
        else:
            if "token.get" in url:
                content = {"user_token": "t"}
            elif "track.search" in url:
                content = {"track_list": self.musixmatch}
            else:
                content = {"subtitle": {"subtitle_body": ENGLISH}}
            status = 200 if "token.get" in url else self.musixmatch_status
            body = {"message": {"header": {"status_code": status}, "body": content}}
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
        self.fetcher = LyricsFetcher(LyricsConfig(source_priority=["lrclib", "musixmatch", "netease"]))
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
        self.servers.lrclib_status = 400
        self.assertEqual(self._search("A", "B"), ("none", None))
        cache.clear_all()
        self.servers.lrclib_status, self.servers.lrclib_down = 200, True
        with self.assertRaises(SourceUnavailable):
            self._search("A", "B")

    def test_musixmatch_request_denied(self):
        self.servers.musixmatch_status = 401
        with self.assertRaises(SourceUnavailable):
            self._search("A", "B")

    def test_musixmatch(self):
        other = {"track": {"track_id": 1, "track_name": "Song", "artist_name": "Other", "track_length": 100}}
        mine = {"track": {"track_id": 2, "track_name": "Song", "artist_name": "Me", "track_length": 200}}
        self.servers.musixmatch = [other]
        self.assertEqual(self._search("Me", "Song"), ("none", None))
        cache.clear_all()   # 실패도 잠시 저장되므로 비우고 다시 검색
        self.servers.musixmatch = [other, mine]
        self.assertEqual(self._search("Me", "Song"), ("musixmatch", ENGLISH))

    def test_lrclib(self):
        self.servers.lrclib = [lrclib_item("Third Day", "Tunnel", ENGLISH, 258),
                               lrclib_item("王", "Tunnel", CHINESE, 200)]
        self.assertEqual(self._search("Kyung Ho Kim", "Tunnel"), ("none", None))
        self.servers.lrclib = [lrclib_item("Kenshi Yonezu", "LADY", ENGLISH, 244),
                               lrclib_item("Kenshi Yonezu", "LADY", JAPANESE, 207)]
        self.assertEqual(self._search("Kenshi Yonezu", "LADY", 207), ("lrclib", JAPANESE))


class PlainSourceTest(unittest.TestCase):
    def test_genius(self):
        hits = [{"result": {"title": "Song", "primary_artist": {"name": n}, "url": n}} for n in ("Other", "Me")]
        response = SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"response": {"hits": hits}})
        session = SimpleNamespace(get=lambda *a, **k: response)
        with mock.patch.object(genius, "_get_session", return_value=session), \
                mock.patch.object(genius, "_scrape_lyrics", side_effect=lambda _s, url: url):
            result = genius.fetch("Me", "Song", "k", TrackMatcher(TrackInfo("Song", "Me")))
        self.assertEqual(result["plain_text"], "Me")

    def test_azlyrics_address(self):
        """맨 앞의 관사 The만 빼고, 로마자가 없는 곡은 요청하지 않음"""
        with mock.patch.object(azlyrics._SESSION, "get", return_value=SimpleNamespace(status_code=404)) as get, \
                mock.patch.object(azlyrics, "_MIN_INTERVAL", 0):
            for artist, expected in {
                "Eminem": "eminem", "Taylor Swift": "taylorswift", "Tones and I": "tonesandi",
                "The Beatles": "beatles", "the beatles": "beatles", "Thelonious Monk": "theloniousmonk",
                "아이유": None, "The": "the",
            }.items():
                with self.subTest(artist):
                    get.reset_mock()
                    self.assertIsNone(azlyrics.fetch(artist, "Song"))
                    urls = [call.args[0] for call in get.call_args_list]
                    self.assertEqual(urls, [f"https://www.azlyrics.com/lyrics/{expected}/song.html"] if expected else [])


if __name__ == "__main__":
    unittest.main()
