"""싱크 없는 가사만 찾았을 때, 가사가 같은 싱크 등록본 찾기 (가사는 시험용으로 지은 문장)"""
import threading
import time
import unittest
from unittest import mock

from src.lyrics import cache
from src.lyrics.availability import SourceUnavailable
from src.lyrics.matching import Candidate, TrackMatcher, is_complete_copy
from src.lyrics.sources import lrclib
from src.media.base import TrackInfo
from tests.test_romaji import JAPANESE as SHORT_JAPANESE, ROMAJI
from tests.test_sources import ServerCase, lrclib_item, netease_song

KOREAN = ["아침 일찍 창문을 열고 바람을 들였다", "어제 사 둔 화분에 물을 조금 주었다", "골목 끝 가게에서 따뜻한 빵을 샀다",
          "돌아오는 길에는 고양이를 만났다", "저녁이 되면 다시 편지를 써야겠다", "책상 위에 놓인 시계가 천천히 움직인다"]
OTHER_KOREAN = ["버스가 늦어서 정류장에 오래 서 있었다", "우산을 두고 나온 날에는 꼭 비가 온다", "새로 산 신발이 아직 발에 맞지 않는다",
                "친구가 빌려 간 책을 돌려받지 못했다", "내일은 도서관이 문을 닫는 날이라고 한다", "라면 물이 끓는 동안 창밖을 보았다"]
ROMANIZED = ["achim iljjik changmuneul yeolgo", "eoje sa dun hwabune mureul", "golmok kkeut gageeseo",
             "doraoneun gireneun goyangireul", "jeonyeogi doemyeon dasi", "chaeksang wie nochin sigyega"]
JAPANESE = [*SHORT_JAPANESE, "まどのそとにはあめがふっていてだれもいない", "つくえのうえにはてがみがひとつおいてある",
            "ゆうがたになればまたでんわをかけてみよう"]


def lrc(lines) -> str:
    return "\n".join(f"[00:{i * 5:02}.00]{line}" for i, line in enumerate(lines))


def unsynced(artist, title, lines, duration=200):
    return {"artistName": artist, "trackName": title, "duration": duration, "syncedLyrics": None,
            "plainLyrics": "\n".join(lines)}


def synced(artist, title, lines, duration=200):
    return lrclib_item(artist, title, lrc(lines), duration)


class CompleteCopyTest(unittest.TestCase):
    def test_is_complete_copy(self):
        mixed = [line for pair in zip(KOREAN, ROMANIZED) for line in pair]
        for name, copy, lyrics, expected in (
            ("같은 가사", KOREAN, KOREAN, True),
            ("줄 나눔이 다름", [" ".join(KOREAN)], KOREAN, True),
            ("발음을 섞어 적음", KOREAN, mixed, True),
            ("서로 다른 말을 섞어 적음", mixed, [line for pair in zip(KOREAN, OTHER_KOREAN) for line in pair], False),
            ("다른 노래", OTHER_KOREAN, KOREAN, False),
            ("일부만 적음", KOREAN[:2], KOREAN, False),
            ("안내문", ["연주곡입니다"], ["연주곡입니다"], False),
            ("빈 가사", [], [], False),
        ):
            with self.subTest(name):
                self.assertEqual(is_complete_copy(copy, lyrics), expected)

    def test_fitting_sync(self):
        """가수가 같은 것, 길이가 가까운 것 순서로 고르고 길이가 맞지 않으면 고르지 않음"""
        def _candidate(artist, duration, quality=2):
            return Candidate(["다른 제목"], [artist], duration, quality)
        chosen = _candidate("아라하시 타비", 203, 0)
        same, near, far = _candidate("아라하시 타비", 210), _candidate("다른 가수", 203), _candidate("아라하시 타비", 230)
        for name, playing, candidates, expected in (
            ("같은 가수 우선", 203, [near, same], same),
            ("가까운 길이 우선", 211, [_candidate("아라하시 타비", 202), same], same),
            ("길이가 많이 다름", 203, [far], None),
            ("재생 길이를 모르면 등록본과 비교", 0, [same, near], near),
            ("싱크 없는 후보", 203, [chosen], None),
            ("길이를 모르는 후보", 203, [_candidate("아라하시 타비", 0)], None),
        ):
            with self.subTest(name):
                matcher = TrackMatcher(TrackInfo("여로", "아라하시 타비", duration=playing))
                self.assertIs(matcher.fitting_sync(candidates, chosen), expected)


class SyncedCopyTest(ServerCase):
    """가짜 서버에 검색어별로 다른 결과를 넣어 앱과 같은 경로로 검색"""

    def setUp(self):
        super().setUp()
        self.found: dict[str, list] = {}    # 제목 또는 q → 검색 결과
        self.queries: list[str] = []
        self.refused: set[str] = set()
        answer, lock = self.servers.get, threading.Lock()

        def _get(session, url, params=None, **kwargs):
            with lock:   # 동시에 온 요청의 결과가 섞이지 않게 함
                if url.endswith("/search"):
                    query = params.get("track_name") or params["q"]
                    self.queries.append(query)
                    self.servers.lrclib = self.found.get(query, [])
                    self.servers.lrclib_status = 503 if query in self.refused else 200
                return answer(session, url, params, **kwargs)
        self.servers.get = _get

    def test_found_under_another_title(self):
        """여로가 Voyage로도 등록된 것처럼 제목이 달라도 가수로 찾아 가사로 확인"""
        self.found = {"여로": [unsynced("Arahashi Tabi", "여로", KOREAN, 203)],
                      "Arahashi Tabi": [synced("Arahashi Tabi", "Other", OTHER_KOREAN, 203),
                                        synced("Arahashi Tabi", "Voyage", KOREAN, 202)]}
        self.assertEqual(self._search("아라하시 타비", "여로", 203), ("lrclib", lrc(KOREAN)))
        cache.clear_all()
        self.found["Arahashi Tabi"].pop()   # 같은 가수의 다른 노래만 있으면 싱크 없는 가사를 사용
        self.assertEqual(self._search("아라하시 타비", "여로", 203), ("lrclib", None))

    def test_follows_the_title_of_a_copy(self):
        """가사가 같은 등록본의 제목으로 이어서 검색. 덧붙인 괄호는 뺌"""
        self.found = {"until then": [unsynced("Kim", "until then", KOREAN)],
                      "Kim": [unsynced("Kim", "그날까지(두 번째)", KOREAN)],
                      "그날까지": [synced("김", "그날까지 - 두 번째", KOREAN, 201)]}
        self.assertEqual(self._search("Kim", "until then", 200), ("lrclib", lrc(KOREAN)))

    def test_length_must_fit(self):
        self.found = {"여로": [unsynced("Tabi", "여로", KOREAN)], "Tabi": [synced("Tabi", "Voyage", KOREAN, 218)]}
        self.assertEqual(self._search("Tabi", "여로", 200), ("lrclib", None))

    def test_japanese_copy_of_romaji(self):
        self.found = {"sora": [unsynced("Dazbee", "sora", ROMAJI)], "Dazbee": [synced("ダズビー", "空", SHORT_JAPANESE)]}
        self.assertEqual(self._search("Dazbee", "sora", 200), ("lrclib", lrc(SHORT_JAPANESE)))
        cache.clear_all()
        self.found = {"sora": [unsynced("Dazbee", "sora", JAPANESE)], "Dazbee": [synced("ダズビー", "空", JAPANESE)]}
        self.assertEqual(self._search("Dazbee", "sora", 200), ("lrclib", lrc(JAPANESE)))

    def test_no_extra_requests_when_synced(self):
        """싱크 가사를 찾은 곡에서는 요청이 늘지 않음"""
        self.found = {"여로": [synced("Tabi", "여로", KOREAN)]}
        self.assertEqual(self._search("Tabi", "여로", 200), ("lrclib", lrc(KOREAN)))
        self.assertNotIn("Tabi", self.queries)

    def test_number_of_requests_is_limited(self):
        """가사가 같은 등록본이 서로 다른 제목으로 많아도 계속 요청하지 않음"""
        self.found = {"여로": [unsynced("Tabi", "여로", KOREAN)],
                      "Tabi": [unsynced("Tabi", f"제목{i}", KOREAN) for i in range(20)]}
        self.assertEqual(self._search("Tabi", "여로", 200), ("lrclib", None))
        self.assertLessEqual(len(set(self.queries)), lrclib._MAX_COPY_SEARCHES)

    def test_refused_while_looking_for_a_copy(self):
        """답하지 못해도 찾은 가사는 보여 주고, 다음에 다시 확인하도록 저장"""
        self.found = {"여로": [unsynced("Tabi", "여로", KOREAN)]}
        self.refused = {"Tabi"}
        self.assertEqual(self._search("Tabi", "여로", 200), ("lrclib", None))
        self.assertFalse(cache.is_review_due("tabi::여로", 3600))
        with mock.patch.object(cache.time, "time", return_value=time.time() + 1000):
            self.assertTrue(cache.is_review_due("tabi::여로", 3600))

    def test_source_order_is_kept(self):
        """순위가 높은 NetEase의 싱크 가사가 있으면 그쪽을 사용"""
        self.found = {"여로": [unsynced("Tabi", "여로", KOREAN)], "Tabi": [synced("Tabi", "Voyage", KOREAN)]}
        self.servers.netease = {"result": {"songs": [netease_song(1, "여로", "Tabi", duration=200)]}}
        self.servers.netease_lyrics = {1: lrc(KOREAN[:5])}
        self.assertEqual(self._search("Tabi", "여로", 200), ("netease", lrc(KOREAN[:5])))

    def test_unavailable_only_when_nothing_found(self):
        search = lrclib.LrclibSearch(TrackMatcher(TrackInfo("여로", "Tabi", duration=200)))
        self.found = {"여로": [unsynced("Tabi", "여로", KOREAN)]}
        self.assertIsNotNone(search.search_by_title("여로"))
        self.assertIsNone(search.search_synced_copy())
        self.refused = {"Tabi"}
        search = lrclib.LrclibSearch(TrackMatcher(TrackInfo("여로", "Tabi", duration=200)))
        search.search_by_title("여로")
        with self.assertRaises(SourceUnavailable):
            search.search_synced_copy()
