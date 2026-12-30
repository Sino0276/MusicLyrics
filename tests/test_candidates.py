"""가사 직접 고르기 — 후보 검색과 정렬, 고른 가사의 저장"""
import sqlite3
import unittest
from unittest import mock

import requests

from src.lyrics import cache
from src.lyrics.candidates import CandidateSearch, FoundLyrics, default_queries, sort_found
from src.lyrics.matching import Candidate
from src.media.base import TrackInfo
from tests import TEMP
from tests.support import CacheCase, record, wait_until
from tests.test_sources import CHINESE, JAPANESE, FakeServers, lrclib_item, netease_song

TRACK = TrackInfo("LADY", "Kenshi Yonezu", duration=207)


class QueryTest(unittest.TestCase):
    def test_default_queries(self):
        """제목에 적힌 원곡 정보로도 함께 검색"""
        for artist, title, expected in [
            ("김경호", "비밀", [("김경호", "비밀")]),
            ("아이랑", "릴파 - Dance Hall", [("아이랑", "릴파 - Dance Hall"), ("릴파", "Dance Hall")]),
            ("isegye idol", "이세계아이돌(isegye idol) 'nameless' official performance mv",
             [("isegye idol", "이세계아이돌(isegye idol) 'nameless' official performance"), ("이세계아이돌", "nameless")]),
        ]:
            with self.subTest(title):
                self.assertEqual(default_queries(TrackInfo(title, artist)), expected)

    def test_track_id_round_trip(self):
        self.assertEqual(TrackInfo.from_track_id(TRACK.track_id()).track_id(), TRACK.track_id())


class SortTest(unittest.TestCase):
    def test_keeps_every_candidate_in_order(self):
        """맞지 않아 보이는 후보도 버리지 않고 뒤에 둠. 똑같은 등록본은 하나만"""
        def found(title, artist, duration, data):
            return FoundLyrics("netease", Candidate([title], [artist], duration, data=data))
        other = found("다른 노래", "陈卓", 100, 1)
        same_artist = found("다른 노래", "Kenshi Yonezu", 207, 4)
        cover = found("LADY", "陈卓", 207, 5)
        far = found("LADY", "Kenshi Yonezu", 300, 2)
        close = found("LADY", "Kenshi Yonezu", 207, 3)
        again = found("LADY", "Kenshi Yonezu", 207, 3)
        self.assertEqual(sort_found([other, same_artist, cover, far, close, again], TRACK),
                         [close, far, cover, same_artist, other])


class SearchTest(CacheCase):
    def setUp(self):
        super().setUp()
        self.servers = servers = FakeServers()
        patcher = mock.patch.object(
            requests.Session, "get", lambda s, url, **k: servers.get(s, url, **k))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.search, self.log = CandidateSearch(), []
        for name in ("found", "failed", "loaded"):
            record(self.log, name, getattr(self.search, name))

    def _run(self, *sources) -> dict:
        """{소스: 후보 목록, 접속하지 못했으면 None}"""
        number = self.search.start([("a", "b"), ("c", "d")], sources)
        self.assertTrue(wait_until(lambda: len(self.log) == len(sources)))
        self.assertEqual({entry[1] for entry in self.log}, {number})
        result = {e[2]: e[3] if e[0] == "found" else None for e in self.log}
        self.log.clear()
        return result

    def _load(self, found) -> dict | None:
        self.search.load(found)
        self.assertTrue(wait_until(lambda: self.log))
        _, loaded, lyrics = self.log.pop()
        self.assertIs(loaded, found)
        return lyrics

    def test_rejected_songs_are_listed(self):
        """자동 검색이 버리는 다른 가수의 곡도 고를 수 있어야 함"""
        self.servers.lrclib = [lrclib_item("陈卓", "LADY", CHINESE, 100)]
        self.servers.netease = {"result": {"songs": [netease_song(7, "千鳥", "ヨルシカ", duration=252)]}}
        self.servers.netease_lyrics = {7: JAPANESE}
        result = self._run("lrclib", "netease")
        lrclib, netease = result["lrclib"][0], result["netease"][0]
        self.assertEqual((lrclib.title, lrclib.artist, lrclib.duration), ("LADY", "陈卓", 100))
        self.assertEqual(self._load(lrclib)["lrc_text"], CHINESE)
        self.assertEqual((netease.title, netease.artist, netease.duration), ("千鳥", "ヨルシカ", 252))
        self.assertEqual(self._load(netease),
                         {"lrc_text": JAPANESE, "plain_text": None, "source": "netease"})

    def test_unavailable_source(self):
        """접속할 수 없는 소스와 결과가 없는 소스를 구분"""
        self.servers.lrclib_down = True
        self.servers.netease = {"code": 405}
        self.assertEqual(self._run("lrclib", "netease"), {"lrclib": None, "netease": None})
        self.servers.lrclib_down = False
        self.servers.netease = {"code": 200, "result": {}}
        self.assertEqual(self._run("lrclib", "netease"), {"lrclib": [], "netease": []})

    def test_lyrics_cannot_be_loaded(self):
        song = FoundLyrics("netease", Candidate(["곡"], ["가수"], data=404))
        self.assertIsNone(self._load(song))


class ChosenLyricsTest(CacheCase):
    def test_automatic_search_keeps_chosen_lyrics(self):
        cache.replace("a::b", "netease", "[00:01.00]고른 가사", None, chosen=True)
        cache.put("a::b", "lrclib", "[00:01.00]자동", None)
        cache.put("a::b", "none", None, None)
        self.assertEqual(cache.get("a::b"), {
            "source": "netease", "lrc_text": "[00:01.00]고른 가사", "plain_text": None, "chosen": True})

    def test_translation_is_removed_only_when_lyrics_change(self):
        cache.put("a::b", "lrclib", "[00:01.00]x", None)
        cache.put_translation("a::b", "ko", [["", "번역"]])
        self.assertFalse(cache.replace("a::b", "lrclib", "[00:01.00]x", None, chosen=True))
        self.assertTrue(cache.get_translation("a::b", "ko"))
        self.assertTrue(cache.replace("a::b", "lrclib", "[00:01.00]y", None))
        self.assertIsNone(cache.get_translation("a::b", "ko"))

    def test_opens_file_of_previous_version(self):
        """직접 선택 표시가 없던 저장 파일도 가사를 잃지 않고 사용"""
        path = TEMP / "old.db"
        con = sqlite3.connect(path)
        con.execute("CREATE TABLE lyrics (track_id TEXT PRIMARY KEY, source TEXT NOT NULL,"
                    " lrc_text TEXT, plain_text TEXT, fetched_at INTEGER NOT NULL)")
        con.execute("INSERT INTO lyrics VALUES ('a::b', 'lrclib', 'x', NULL, 1)")
        con.commit()
        con.close()
        with mock.patch.object(cache, "CACHE_PATH", path), mock.patch.object(cache, "_con", None):
            saved = cache.get("a::b")
            cache._con.close()
        self.assertEqual((saved["lrc_text"], saved["chosen"]), ("x", False))


if __name__ == "__main__":
    unittest.main()
