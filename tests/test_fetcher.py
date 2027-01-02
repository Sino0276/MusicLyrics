"""여러 소스 동시 검색의 선택 규칙과 대기 시간, 결과 알림 (네트워크 없음)"""
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

from src.config import LyricsConfig
from src.lyrics import cache, fetcher as fetcher_module
from src.lyrics.availability import SourceUnavailable
from src.lyrics.fetcher import LyricsFetcher
from src.lyrics.matching import RULES_VERSION, romanize_hangul
from src.lyrics.normalizer import extract_cover_source
from src.media.base import TrackInfo
from tests import TEMP
from tests.support import CacheCase, full_disk, locked_once, record, unreadable_cache, wait_until

ARTIST = "A"


def synced(name):
    return {"lrc_text": name, "plain_text": None}


def unverified(name):
    """가수를 확인하지 못한 싱크 가사"""
    return {**synced(name), "verified": False}


def plain(name):
    return {"lrc_text": None, "plain_text": name}


# (설명, {소스: (응답까지 초, 결과)}, 기대 결과, 최소 초, 최대 초, 요청하면 안 되는 소스)
RACES = [
    ("1순위가 오면 바로", {"netease": (.3, synced("n")), "lrclib": (9, synced("l"))},
     ("netease", "n"), .3, .8, ("title",)),
    ("1순위가 멈추면 1.5초에 2순위", {"netease": (9, synced("n")), "lrclib": (.1, synced("l"))},
     ("lrclib", "l"), 1.4, 2.0, ()),
    ("1순위에 없으면 바로 2순위", {"netease": (.4, None), "lrclib": (.1, synced("l"))},
     ("lrclib", "l"), .4, .9, ()),
    ("1순위만 느리게 성공", {"netease": (2.5, synced("n"))}, ("netease", "n"), 2.5, 3.1, ()),
    ("싱크 없는 가사는 싱크 가사를 기다림", {"netease": (.8, synced("n")), "lrclib": (.1, plain("p"))},
     ("netease", "n"), .8, 1.3, ("title",)),
    ("싱크 없는 가사는 3초까지만 기다림", {"lrclib": (.1, plain("p")), "netease": (9, None)},
     ("lrclib", "p"), 2.9, 3.6, ("title",)),
    ("가수까지 같은 가사를 순위보다 우선", {"netease": (0, unverified("n")), "lrclib": (.4, synced("l"))},
     ("lrclib", "l"), .4, .9, ()),
    ("제목만 같은 가사는 1.5초까지 다른 소스를 기다림", {"netease": (0, unverified("n")), "lrclib": (9, synced("l"))},
     ("netease", "n"), 1.4, 2.0, ()),
    ("제목만 같은 가사뿐이면 순위대로", {"netease": (.2, unverified("n")), "lrclib": (0, unverified("l"))},
     ("netease", "n"), .2, .7, ()),
    ("재검색은 lrclib 실패 직후 시작", {"netease": (.9, None), "lrclib": (.2, None), "title": (.3, synced("t"))},
     ("lrclib", "t"), .9, 1.4, ()),
    ("재검색보다 정식 소스 우선", {"netease": (.9, synced("n")), "title": (.1, synced("t"))},
     ("netease", "n"), .9, 1.4, ()),
    ("가사가 같은 싱크 등록본을 기다림", {"netease": (.1, None), "lrclib": (.1, plain("p")), "copy": (.6, synced("c"))},
     ("lrclib", "c"), .7, 1.2, ("title",)),
    ("정식 소스의 싱크 가사가 등록본보다 우선", {"netease": (.6, synced("n")), "lrclib": (.1, plain("p")), "copy": (.1, synced("c"))},
     ("netease", "n"), .6, 1.1, ()),
    ("등록본을 찾는 시간도 3초까지만", {"lrclib": (.1, plain("p")), "copy": (9, synced("c"))},
     ("lrclib", "p"), 3.0, 3.6, ()),
    ("늦게 찾은 싱크 없는 가사는 1.5초만 더 기다림", {"lrclib": (2.5, plain("p")), "copy": (9, synced("c"))},
     ("lrclib", "p"), 4.0, 4.6, ()),
    ("다른 소스에 싱크 가사가 있으면 등록본을 찾지 않음", {"netease": (.5, synced("n")), "lrclib": (.1, plain("p"))},
     ("netease", "n"), .5, 1.0, ("copy",)),
    ("등록본이 없으면 싱크 없는 가사를 바로", {"lrclib": (.1, plain("p")), "copy": (.2, None)},
     ("lrclib", "p"), .3, .8, ()),
    ("등록본을 찾다가 거절당해도 찾은 가사를 사용", {"lrclib": (.1, plain("p")), "copy": (.1, SourceUnavailable)},
     ("lrclib", "p"), .2, .7, ()),
    ("싱크 가사가 이미 있으면 찾지 않음", {"netease": (.1, synced("n")), "lrclib": (.4, plain("p"))},
     ("netease", "n"), .1, .6, ("copy",)),
    ("오류는 실패로 처리", {"netease": (.1, RuntimeError), "lrclib": (.1, RuntimeError)}, None, .1, .8, ()),
    ("응답이 없으면 10초에 포기", {"netease": (14, None)}, "답 없음", 9.9, 10.7, ()),
    ("서버가 답하지 못해도 다른 결과를 사용", {"netease": (0, SourceUnavailable), "lrclib": (.1, synced("l"))},
     ("lrclib", "l"), .1, .8, ()),
    ("하나라도 답하지 못하면 가사가 없다고 하지 않음", {"netease": (.1, SourceUnavailable)}, "답 없음", .1, .8, ()),
]


class FakeSources:
    """제목별로 정해 둔 시간과 결과로 응답"""

    def __init__(self):
        self.plans: dict[str, dict] = {}
        self.called: dict[str, list] = {}

    def fetch(self, source: str):
        def _fetch(_artist, title, *_):
            self.called.setdefault(title, []).append(source)
            delay, result = self.plans.get(title, {}).get(source, (0, None))
            time.sleep(delay)
            if isinstance(result, type):
                raise result
            return result
        return _fetch

    def lrclib_search(self, _matcher):
        """LrclibSearch 대역. 가수가 다르면 원곡 재검색으로 봄"""
        sources = self

        class Search:
            unsynced_title = ""   # 싱크 없는 가사를 찾은 제목

            @property
            def has_unsynced(self):
                return bool(self.unsynced_title)

            def search_synced_copy(self, _is_over):
                return sources.fetch("copy")("", self.unsynced_title)

            def fetch(self, artist, title, *_):
                found = sources.fetch("lrclib" if artist == ARTIST else "original")(artist, title)
                if found and not found["lrc_text"]:
                    self.unsynced_title = title
                return found

            def search_by_title(self, title):
                return sources.fetch("title")("", title)

            def search_guess(self, artist, title, *_):
                return sources.fetch("guess")(artist, title)
        return Search()


class FetcherCase(CacheCase):
    def setUp(self):
        super().setUp()
        self.sources = FakeSources()
        for patcher in (
            mock.patch.object(fetcher_module, "_WARM_UPS", {}),
            mock.patch.object(fetcher_module.lrclib, "LrclibSearch", self.sources.lrclib_search),
            mock.patch.object(fetcher_module.netease, "fetch", self.sources.fetch("netease")),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.config = LyricsConfig(source_priority=["netease", "lrclib"])
        self.fetcher = LyricsFetcher(self.config)
        self.addCleanup(self.fetcher.shutdown)


class SearchOnlineTest(FetcherCase):
    def _race(self, title, plan):
        """(결과, 걸린 시간)"""
        self.sources.plans[title] = plan
        started = time.monotonic()
        try:
            found = self.fetcher.search_online(ARTIST, title, TrackInfo(title, ARTIST))
        except SourceUnavailable:
            return "답 없음", time.monotonic() - started
        elapsed = time.monotonic() - started
        return found and (found[0], found[1]["lrc_text"] or found[1]["plain_text"]), elapsed

    def test_choice_and_waiting_time(self):
        with ThreadPoolExecutor(len(RACES)) as pool:
            results = list(pool.map(lambda i: self._race(f"song{i}", RACES[i][1]), range(len(RACES))))
        for i, (name, _, expected, shortest, longest, unwanted) in enumerate(RACES):
            with self.subTest(name):
                found, elapsed = results[i]
                self.assertEqual(found, expected)
                self.assertGreaterEqual(elapsed, shortest - 0.02)
                self.assertLessEqual(elapsed, longest)
                self.assertFalse(set(unwanted) & set(self.sources.called[f"song{i}"]))

    def test_cover_looks_for_synced_original(self):
        """커버곡은 싱크 없는 가사만 있으면 원곡의 싱크 가사를 확인"""
        track = TrackInfo("무희 (vaundy) / 린 cover", ARTIST)
        title = extract_cover_source(track.title)[1]
        self.sources.plans[title] = {"original": (.2, synced("o")), "lrclib": (.1, plain("p"))}
        self.assertEqual(self.fetcher.search_online(ARTIST, title, track), ("lrclib", synced("o")))
        # 같은 커버의 싱크 등록본이 원곡보다 먼저
        self.sources.plans[title]["copy"] = (.3, synced("c"))
        self.assertEqual(self.fetcher.search_online(ARTIST, title, track), ("lrclib", synced("c")))

    def test_song_name_buried_in_video_title(self):
        """영상 제목 그대로는 찾지 못하면 곡명만 골라 두 소스에서 다시 검색. 첫 검색에 있으면 하지 않음"""
        track = TrackInfo("이세계아이돌(isegye idol) 'nameless' official performance mv", ARTIST)
        for source in ("guess", "netease"):
            with self.subTest(source):
                self.sources.called.clear()
                self.sources.plans["nameless"] = {source: (.1, synced("s"))}
                found = self.fetcher.search_online(ARTIST, track.title, track)
                self.assertEqual(found, ("netease" if source == "netease" else "lrclib", synced("s")))
                self.assertEqual(sorted(self.sources.called["nameless"]), ["guess", "netease"])
        self.sources.called.clear()
        self.sources.plans[track.title] = {"lrclib": (0, synced("first"))}
        self.assertEqual(self.fetcher.search_online(ARTIST, track.title, track)[1], synced("first"))
        self.assertNotIn("nameless", self.sources.called)

    def test_foreign_singer_written_in_hangul(self):
        """한글로 적힌 외국 가수는 로마자로도 검색. 한국 노래와 커버는 하지 않음"""
        def _calls(artist, title):
            self.sources.called.clear()
            with mock.patch.object(fetcher_module.netease, "fetch", side_effect=lambda a, *_: asked.append(a)):
                asked = []
                self.fetcher.search_online(artist, title, TrackInfo(title, artist))
            return asked
        self.assertCountEqual(_calls("아도", "overdose"), ["아도", "ado"])
        for artist, title in (("ado", "overdose"), ("아도", "비밀"), ("아이리 칸나", "overdose (ado) cover")):
            with self.subTest(artist=artist, title=title):
                self.assertNotIn(romanize_hangul(artist) if artist != "ado" else "", _calls(artist, title))

    def test_plain_title_is_not_searched_again(self):
        """덧붙은 말이 없는 제목은 추정할 것이 없어 요청을 더 보내지 않음"""
        self.fetcher.search_online(ARTIST, "곡", TrackInfo("곡", ARTIST))
        self.assertEqual(self.sources.called["곡"].count("netease"), 1)
        self.assertNotIn("guess", self.sources.called["곡"])


class SkippingTest(FetcherCase):
    """곡을 계속 넘기면 검색 요청이 몰려 서버가 거절하던 문제"""

    def setUp(self):
        super().setUp()
        self.log = []
        for name in ("lyrics_ready", "fetch_failed"):
            record(self.log, name, getattr(self.fetcher, name))

    def test_skipped_songs_are_not_searched(self):
        """첫 곡은 바로 찾고, 이어서 넘긴 곡은 찾지 않고, 멈춘 곡은 찾음"""
        for i in range(8):
            self.fetcher.fetch_async(TrackInfo(f"곡 {i}", ARTIST))
            time.sleep(.1)
        self.assertTrue(wait_until(lambda: len(self.log) == 2))
        time.sleep(.3)
        self.assertEqual([e[1] for e in self.log], ["a::곡 0", "a::곡 7"])
        self.assertEqual(set(self.sources.called), {"곡 0", "곡 7"})
        self.assertIsNone(cache.get("a::곡 3"))   # "가사 없음"으로 저장하지 않음

    def test_saved_lyrics_are_shown_at_once(self):
        """넘기는 중이라도 저장된 가사는 기다리지 않음"""
        for i in range(4):
            cache.put(f"a::곡 {i}", "lrclib", "[00:01.00]가", None)
        for i in range(4):
            started = time.monotonic()
            self.fetcher.fetch_async(TrackInfo(f"곡 {i}", ARTIST))
            self.assertTrue(wait_until(lambda: len(self.log) == i + 1))
            self.assertLess(time.monotonic() - started, .4)

    def test_skipped_songs_are_not_rechecked(self):
        """저장된 곡은 잠시 들은 뒤에만 다시 확인"""
        checked = []
        with mock.patch.object(self.fetcher, "_recheck", side_effect=lambda t: checked.append(t.title)), \
                mock.patch.object(fetcher_module, "_RECHECK_DELAY", .3):
            for i in range(4):
                cache.put(f"a::곡 {i}", "lrclib", "[00:01.00]가", None)
                self.fetcher.fetch_async(TrackInfo(f"곡 {i}", ARTIST))
            self.assertTrue(wait_until(lambda: checked))
            time.sleep(.3)
        self.assertEqual(checked, ["곡 3"])

    def test_normal_listening_is_not_delayed(self):
        """끝까지 듣거나 한 곡씩 넘길 때, 같은 곡을 다시 찾을 때는 미루지 않음"""
        track = TrackInfo("곡", ARTIST)
        self.fetcher.fetch_async(TrackInfo("앞 곡", ARTIST))
        self.fetcher._changed_at -= fetcher_module._SKIP_SEC
        for _ in range(2):
            self.fetcher.fetch_async(track)
            self.assertEqual(self.fetcher._skips, 0)


class NotificationTest(FetcherCase):
    """검색이 어떻게 끝나든 화면에 결과를 알려야 함"""

    def setUp(self):
        super().setUp()
        for name in ("_SKIP_WAIT_SEC", "_RECHECK_DELAY"):   # 같은 곡을 연달아 찾으므로 기다리지 않게 함
            patcher = mock.patch.object(fetcher_module, name, 0)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.log = []
        for name in ("lyrics_ready", "plain_ready", "fetch_failed", "fetch_interrupted"):
            record(self.log, name, getattr(self.fetcher, name))

    def _fetch(self, title="곡") -> str:
        """알림 이름"""
        self.fetcher.fetch_async(TrackInfo(title, ARTIST))
        self.assertTrue(wait_until(lambda: self.log))
        self.assertEqual(self.log[0][1], TrackInfo(title, ARTIST).track_id())
        return self.log.pop()[0]

    def test_found(self):
        self.sources.plans["곡"] = {"netease": (0, synced("[00:01.00]a"))}
        self.assertEqual(self._fetch(), "lyrics_ready")
        self.assertEqual(cache.get("a::곡")["source"], "netease")

    def test_not_found(self):
        self.assertEqual(self._fetch(), "fetch_failed")
        self.assertEqual(cache.get("a::곡")["source"], "none")

    def test_unavailable_is_not_saved_as_missing(self):
        """서버가 답하지 못하면 "가사 없음"으로 저장하지 않아, 서버가 돌아오면 바로 찾음"""
        self.sources.plans["곡"] = {"lrclib": (0, SourceUnavailable)}
        self.assertEqual(self._fetch(), "fetch_interrupted")
        self.assertIsNone(cache.get("a::곡"))
        record(log := [], "refetched", self.fetcher.refetched)
        self.fetcher.refetch_async(TrackInfo("곡", ARTIST))
        self.assertTrue(wait_until(lambda: log))
        self.assertEqual(log[0][2], "unavailable")
        self.assertIsNone(cache.get("a::곡"))
        self.sources.plans["곡"] = {"lrclib": (0, synced("[00:01.00]a"))}
        self.assertEqual(self._fetch(), "lyrics_ready")

    def test_unexpected_error(self):
        """예상하지 못한 오류로 끝나도 "검색 중"에 머물지 않음"""
        with mock.patch.object(self.fetcher, "search_online", side_effect=RuntimeError):
            self.assertEqual(self._fetch(), "fetch_failed")
        self.assertIsNone(cache.get("a::곡"))   # 다음에 다시 검색할 수 있어야 함

    def _refetch(self) -> list:
        """재검색이 보낸 알림"""
        record(log := [], "refetched", self.fetcher.refetched)
        self.log.clear()
        self.fetcher.refetch_async(TrackInfo("곡", ARTIST))
        self.assertTrue(wait_until(lambda: log and (log[0][2] == "not_found" or self.log)))
        return [log[0][2], *(e[0] for e in self.log)]

    def test_refetch_keeps_lyrics_until_new_ones_are_found(self):
        """재검색에 실패하면 저장된 가사가 사라지던 문제"""
        cache.put("a::곡", "lrclib", "[00:01.00]이전", None)
        self.assertEqual(self._refetch(), ["not_found"])
        with mock.patch.object(self.fetcher, "search_online", side_effect=RuntimeError):
            self.assertEqual(self._refetch(), ["not_found"])
        self.assertEqual(cache.get("a::곡")["lrc_text"], "[00:01.00]이전")
        self.sources.plans["곡"] = {"netease": (0, synced("[00:01.00]새"))}
        self.assertEqual(self._refetch(), ["changed", "lyrics_ready"])
        self.assertEqual(cache.get("a::곡")["source"], "netease")
        self.assertEqual(self._refetch(), ["same", "lyrics_ready"])

    def test_lyrics_chosen_during_search_win(self):
        """검색하는 사이 직접 고른 가사를 자동 검색 결과가 덮지 않음"""
        def choose_meanwhile(*_args):
            cache.replace("a::곡", "netease", "[00:01.00]고른 가사", None, chosen=True)
            return "lrclib", synced("[00:01.00]자동")
        with mock.patch.object(self.fetcher, "search_online", side_effect=choose_meanwhile):
            result = self.fetcher._fetch_blocking(TrackInfo("곡", ARTIST))
            self.assertEqual(result[1], "[00:01.00]고른 가사")
            cache.delete("a::곡")
            self.assertEqual(self.fetcher._refetch_blocking(TrackInfo("곡", ARTIST)), ("same", None))
        self.assertTrue(cache.get("a::곡")["chosen"])

    def _recheck(self, age_days: float, **saved) -> str:
        """저장한 지 오래된 곡을 재확인한 뒤의 가사"""
        entry = {"source": "lrclib", "lrc_text": None, "plain_text": "가사", "chosen": False, **saved}
        cache.delete("a::곡")
        with mock.patch.object(cache.time, "time", return_value=time.time() - age_days * 86400):
            cache.replace("a::곡", *entry.values())
        self.fetcher._recheck(TrackInfo("곡", ARTIST))
        now = cache.get("a::곡")
        return now["lrc_text"] or now["plain_text"]

    def test_plain_lyrics_are_rechecked_weekly(self):
        """싱크 없는 가사를 저장한 곡은 일주일마다 싱크 가사가 올라왔는지 확인"""
        self.assertEqual(self._recheck(8), "가사")   # 아직 싱크 가사가 없음
        self.assertFalse(cache.is_recheck_due("a::곡", 7 * 86400))   # 곧바로 되풀이하지 않음
        self.sources.plans["곡"] = {"netease": (0, plain("다른 가사"))}
        self.assertEqual(self._recheck(8), "가사")   # 싱크 가사가 아니면 바꾸지 않음
        self.sources.plans["곡"] = {"netease": (0, synced("[00:01.00]새"))}
        for age, saved, expected in [
            (6, {}, "가사"), (8, {"chosen": True}, "가사"), (8, {"source": "local"}, "가사"),
            (8, {}, "[00:01.00]새"),
        ]:
            with self.subTest(age=age, **saved):
                self.assertEqual(self._recheck(age, **saved), expected)

    def _review(self, found, rules=0, duration=200.0, **saved) -> tuple[str, bool]:
        """이전 규칙으로 저장한 싱크 가사를 재생할 때 확인. (남은 가사, 확인할 일이 남았는지) 반환"""
        entry = {"source": "netease", "lrc_text": self.OLD, "plain_text": None, "chosen": False, **saved}
        cache.delete("a::곡")
        cache.replace("a::곡", *entry.values())
        with cache._lock:
            cache._get_con().execute("UPDATE lyrics SET rules = ?", (rules,))
        cache.put_translation("a::곡", "ko", [["발음", "번역"]])
        self.sources.called.clear()
        self.sources.plans["곡"] = {"netease": (0, found)}
        with mock.patch.object(fetcher_module, "_DURATION_WAIT_SEC", .3):
            self.fetcher._recheck(TrackInfo("곡", ARTIST, duration=duration))
        return cache.get("a::곡")["lrc_text"], cache.is_review_due("a::곡", -1)

    OLD = "[00:01.00]처음 저장된 노래의 가사\n[00:05.00]두 번째 줄도 있음"
    OTHER = "[00:01.00]전혀 다른 곡에서 가져온 내용\n[00:05.00]겹치는 부분이 없는 문장"

    def test_wrong_song_saved_by_old_rules_is_replaced(self):
        """이전 규칙으로 저장한 다른 노래의 가사는 재생할 때 바꾸고 번역도 버림"""
        self.assertEqual(self._review(synced(self.OTHER)), (self.OTHER, False))
        self.assertIsNone(cache.get_translation("a::곡", "ko"))
        self.assertTrue(wait_until(lambda: [entry[0] for entry in self.log] == ["lyrics_ready"]))

    def test_unverified_song_does_not_replace_saved_lyrics(self):
        """가수를 확인하지 못한 다른 노래로는 저장된 가사를 바꾸지 않음. 싱크 없는 가사도 같은 노래일 때만 바꿈"""
        self.assertEqual(self._review(unverified(self.OTHER)), (self.OLD, True))
        self.assertFalse(cache.is_review_due("a::곡", 7 * 86400))
        # 답하지 못한 서버가 있었으면 7일을 기다리지 않음
        with mock.patch.object(self.fetcher, "search_online", return_value=(
                "netease", {**unverified(self.OTHER), "interrupted": True})):
            self.assertEqual(self._review(None), (self.OLD, True))
        self.assertTrue(cache.is_review_due("a::곡", 7 * 86400))
        text = "처음 저장된 노래의 가사\n두 번째 줄도 있음"
        self.sources.plans["곡"] = {"netease": (0, unverified(self.OTHER))}
        self.assertEqual(self._recheck(8, plain_text=text), text)
        self.sources.plans["곡"] = {"netease": (0, unverified(self.OLD))}
        self.assertEqual(self._recheck(8, plain_text=text), self.OLD)

    def _saved_while_refusing(self, result, plan) -> dict:
        """서버 하나가 거절할 때 찾아 저장하고, 서버가 돌아온 뒤 다시 재생했을 때의 가사"""
        cache.delete("a::곡")
        track = TrackInfo("곡", ARTIST, duration=200.0)
        self.sources.plans["곡"] = {"netease": (0, SourceUnavailable), "lrclib": (0, result)}
        self.fetcher._fetch_blocking(track)
        self.sources.plans["곡"] = plan
        self.sources.called.clear()
        self.fetcher._recheck(track)
        self.assertEqual(self.sources.called, {})   # 방금 찾았으면 되풀이하지 않음
        with mock.patch.object(cache.time, "time", return_value=time.time() + 700):
            self.fetcher._recheck(track)
            return cache.get("a::곡")

    def test_lyrics_found_while_refusing_are_checked_again(self):
        """서버가 거절할 때 저장한 덜 확실한 가사가 굳어지던 문제"""
        answer = {"netease": (0, synced(self.OTHER))}
        for name, result, changes in [
            ("가수를 확인하지 못함", unverified(self.OLD), True),
            ("싱크가 없음", plain("처음 저장된 노래의 가사"), True),
            ("가수까지 확인한 싱크 가사", synced(self.OLD), False),
        ]:
            with self.subTest(name):
                saved = self._saved_while_refusing(result, answer)
                self.assertEqual(saved["lrc_text"] == self.OTHER, changes)
                self.assertEqual(bool(self.sources.called), changes)
                self.assertFalse(cache.is_review_due("a::곡", -1))

    def test_still_refusing_keeps_waiting(self):
        """다시 재생했을 때도 답하지 않으면 다음에 또 확인. 모두 답했으면 일주일 뒤에 확인"""
        later = mock.patch.object(cache.time, "time", return_value=time.time() + 2000)
        refusing = {"netease": (0, SourceUnavailable), "lrclib": (0, unverified(self.OLD + "\n[00:09.00]다른 줄"))}
        self._saved_while_refusing(plain("가사"), {"netease": (0, SourceUnavailable)})
        with later:
            self.assertTrue(cache.is_review_due("a::곡", 7 * 86400))
        self._saved_while_refusing(unverified(self.OTHER), refusing)
        with later:
            self.assertTrue(cache.is_review_due("a::곡", 7 * 86400))
        self._saved_while_refusing(plain("가사"), {})
        with later:
            self.assertFalse(cache.is_review_due("a::곡", 7 * 86400))

    def test_refetch_while_refusing_keeps_saved_lyrics(self):
        """재검색할 때 답하지 못한 서버가 있으면 덜 확실한 가사로 바꾸지 않음"""
        cache.put("a::곡", "netease", self.OLD, None)
        for result in (unverified(self.OTHER), plain("싱크 없는 가사")):
            self.sources.plans["곡"] = {"netease": (0, SourceUnavailable), "lrclib": (0, result)}
            self.assertEqual(self.fetcher._refetch_blocking(TrackInfo("곡", ARTIST)), ("unavailable", None))
        self.assertEqual(cache.get("a::곡")["lrc_text"], self.OLD)
        cache.delete("a::곡")   # 저장된 가사가 없으면 우선 사용
        self.assertEqual(self.fetcher._refetch_blocking(TrackInfo("곡", ARTIST))[0], "changed")

    def test_right_song_saved_by_old_rules_is_kept(self):
        """같은 노래면 저장된 가사와 번역을 그대로 두고 다시 확인하지 않음"""
        shifted = self.OLD.replace("00:0", "00:1")
        self.assertEqual(self._review(synced(shifted)), (self.OLD, False))
        self.assertIsNotNone(cache.get_translation("a::곡", "ko"))
        self.assertEqual(self.log, [])

    def test_review_not_finished_keeps_lyrics(self):
        """찾지 못하거나 로마자 표기라 비교할 수 없으면 가사를 두고 일주일 뒤에 다시 확인"""
        romanized = synced("[00:01.00]cheoeum jeojangdoen noraeui gasa")
        self.assertEqual(self._review(SourceUnavailable), (self.OLD, True))
        self.assertTrue(cache.is_review_due("a::곡", 7 * 86400))   # 확인하지 못했으면 다음 재생 때 다시 확인
        for found in (None, plain("싱크 없는 가사"), romanized):
            with self.subTest(found=found):
                self.assertEqual(self._review(found), (self.OLD, True))
                self.assertFalse(cache.is_review_due("a::곡", 7 * 86400))

    def test_review_is_skipped(self):
        """확인을 마쳤거나, 사용자가 정했거나, 곡 길이를 모르면 검색하지 않음"""
        for case in ({"rules": RULES_VERSION}, {"chosen": True}, {"source": "local"}, {"duration": 0}):
            with self.subTest(**case):
                self.assertEqual(self._review(synced(self.OTHER), **case)[0], self.OLD)
                self.assertEqual(self.sources.called, {})

    def test_recheck_after_showing_saved_lyrics(self):
        with mock.patch.object(cache.time, "time", return_value=time.time() - 8 * 86400):
            cache.put("a::곡", "lrclib", None, "가사")
        self.sources.plans["곡"] = {"netease": (0, synced("[00:01.00]새"))}
        self.fetcher.fetch_async(TrackInfo("곡", ARTIST))
        self.assertTrue(wait_until(lambda: len(self.log) == 2))
        self.assertEqual([entry[0] for entry in self.log], ["plain_ready", "lyrics_ready"])

    def test_unreadable_synced_lyrics(self):
        """시각을 하나도 읽지 못하면 싱크 없는 가사나 실패로 처리"""
        cache.put("a::곡", "lrclib", "[ti:x]", "가사")
        self.assertEqual(self._fetch(), "plain_ready")
        cache.put("a::곡", "lrclib", "[ti:x]", None)
        self.assertEqual(self._fetch(), "fetch_failed")

    def test_lyrics_are_shown_when_they_cannot_be_saved(self):
        """디스크가 가득 차거나 저장 파일을 열지 못해도 찾은 가사를 보여 줌 (가사 없음으로 나왔음)"""
        self.sources.plans["곡"] = {"netease": (0, synced("[00:01.00]a"))}
        told = []
        with mock.patch.object(cache, "on_save_failed", lambda: told.append(1)):
            for broken in (full_disk, unreadable_cache):
                with self.subTest(broken.__name__), broken():
                    self.assertEqual(self._fetch(), "lyrics_ready")
        self.assertEqual(told, [1])   # 곡마다 알리지 않음
        self.assertIsNone(cache.get("a::곡"))

    def test_briefly_locked_file_keeps_saved_lyrics(self):
        """잠깐 읽지 못했다고 저장된 가사를 "가사 없음"이나 다른 가사로 덮지 않음"""
        track = TrackInfo("곡", ARTIST)
        for found in (None, synced("[00:01.00]새")):
            for chosen in (False, True):
                cache.replace("a::곡", "local", "[00:01.00]이전", None, chosen=chosen)
                cache.put_translation("a::곡", "ko", [["발음", "번역"]])
                saved = cache.get("a::곡")
                self.sources.plans["곡"] = {"netease": (0, found)}
                with self.subTest(found=found, chosen=chosen):
                    with locked_once():
                        self.assertEqual(self.fetcher._fetch_blocking(track), ("a::곡", "[00:01.00]이전", None, "local"))
                    self.assertEqual(cache.get("a::곡"), saved)
                    self.assertEqual(cache.get_translation("a::곡", "ko"), [["발음", "번역"]])

    def test_locked_file_without_saved_lyrics(self):
        """잠깐 읽지 못했지만 저장된 가사가 없던 곡은 찾은 가사를 저장"""
        self.sources.plans["곡"] = {"netease": (0, synced("[00:01.00]새"))}
        with locked_once():
            self.assertEqual(self.fetcher._fetch_blocking(TrackInfo("곡", ARTIST))[1], "[00:01.00]새")
        self.assertEqual(cache.get("a::곡")["lrc_text"], "[00:01.00]새")

    def test_refetch_while_locked(self):
        """재검색할 때 저장된 가사를 읽지 못하면 바꾸거나 지우지 않음"""
        cache.replace("a::곡", "netease", "[00:01.00]고름", None, chosen=True)
        track = TrackInfo("곡", ARTIST)
        for found, expected in ((None, "not_found"), (synced("[00:01.00]새"), "save_failed")):
            self.sources.plans["곡"] = {"netease": (0, found)}
            with self.subTest(expected), unreadable_cache():
                self.assertEqual(self.fetcher._refetch_blocking(track), (expected, None))
        with locked_once():   # 시작할 때만 읽지 못했으면, 그사이 고른 가사인지 알 수 없어 그대로 둠
            self.assertEqual(self.fetcher._refetch_blocking(track), ("same", None))
        self.assertEqual(cache.get("a::곡")["lrc_text"], "[00:01.00]고름")

    def test_missing_lyrics_are_not_reported_as_unsaved(self):
        """가사를 찾지 못한 곡은 저장하지 못해도 "찾은 가사를 저장하지 못함"이라고 알리지 않음"""
        with mock.patch.object(cache, "on_save_failed") as told:
            for broken in (full_disk, unreadable_cache):
                with broken():
                    self.assertEqual(self.fetcher._fetch_blocking(TrackInfo("없는 곡", ARTIST))[3], "none")
            told.assert_not_called()
            self.sources.plans["곡"] = {"netease": (0, synced("[00:01.00]a"))}
            with unreadable_cache():
                self.fetcher._fetch_blocking(TrackInfo("곡", ARTIST))
            told.assert_called_once()

    def test_wrong_language_is_replaced(self):
        """제목에 적힌 언어가 아닌 가사를 저장했으면, 영어 가사이거나 후렴이 같아도 바꿈"""
        chorus = [f"oh my love {i}" for i in range(8)]
        korean, japanese = [f"오늘도 너를 {i}" for i in range(6)], [f"きょうもきみを {i}" for i in range(6)]

        def lrc(lines):
            return "\n".join(f"[00:{i + 10}.00]{line}" for i, line in enumerate(lines))
        for title, old, new in [("노래 (English Ver.)", korean, [f"walking with you {i}" for i in range(6)]),
                                ("노래 (KR Ver.)", japanese + chorus, korean + chorus)]:
            track = TrackInfo(title, ARTIST, duration=200.0)
            cache.put(track.track_id(), "netease", lrc(old), None)
            with cache._lock:
                cache._get_con().execute("UPDATE lyrics SET rules = 3")
            with self.subTest(title), mock.patch.object(
                    self.fetcher, "search_online", return_value=("netease", {**synced(lrc(new)), "verified": True})):
                self.fetcher._recheck(track)
                self.assertEqual(cache.get(track.track_id())["lrc_text"], lrc(new))

    def test_refetch_when_lyrics_cannot_be_saved(self):
        """저장된 가사가 있으면 번역과 어긋나지 않게 바꾸지 않고, 없으면 찾은 가사를 보여 줌"""
        track, new = TrackInfo("곡", ARTIST), synced("[00:01.00]새")
        self.sources.plans["곡"] = {"netease": (0, new)}
        with full_disk():
            self.assertEqual(self.fetcher._refetch_blocking(track), ("changed", ("netease", new["lrc_text"], None)))
        cache.put("a::곡", "lrclib", "[00:01.00]이전", None)
        with full_disk():
            self.assertEqual(self.fetcher._refetch_blocking(track), ("save_failed", None))
        self.assertEqual(cache.get("a::곡")["lrc_text"], "[00:01.00]이전")

    def test_local_file(self):
        folder = TEMP / "lrc"
        folder.mkdir(exist_ok=True)
        (folder / "곡.lrc").write_text("[00:01.00]a", encoding="utf-8")
        self.config.use_local_folder, self.config.local_folder = True, str(folder)
        self.assertEqual(self._fetch(), "lyrics_ready")
        self.assertEqual(cache.get("a::곡")["source"], "local")

    def test_local_file_without_times(self):
        """시각이 없는 .lrc는 싱크 없는 가사로 쓰고, 빈 파일은 온라인에서 찾음. 둘 다 계속 실패로 나왔음"""
        folder = TEMP / "lrc_plain"
        folder.mkdir(exist_ok=True)
        self.config.use_local_folder, self.config.local_folder = True, str(folder)
        for number, (suffix, text, expected, saved) in enumerate((
                ("lrc", "[ar:가수]\n첫 줄\n둘째 줄", "plain_ready", ("local", "첫 줄\n둘째 줄")),
                ("lrc", "", "lyrics_ready", ("netease", None)),
                ("txt", " \n", "lyrics_ready", ("netease", None)),
                ("lrc", "[ar:가수]\n[00:01.00]", "lyrics_ready", ("netease", None)))):
            title = f"파일 곡{number}"
            (folder / f"{title}.{suffix}").write_text(text, encoding="utf-8")
            self.sources.plans[title] = {"netease": (0, synced("[00:01.00]a"))}
            with self.subTest(number):
                self.assertEqual(self._fetch(title), expected)
                found = cache.get(f"a::{title}")
                self.assertEqual((found["source"], found["plain_text"]), saved)

    def test_local_file_saved_without_times(self):
        """0.2.1에서 실패로 저장한 시각 없는 .lrc는 업데이트한 뒤 저절로 풀림"""
        cache.put("a::곡", "local", "[ar:가수]\n첫 줄", None)
        self.sources.plans["곡"] = {"netease": (0, synced("[00:01.00]a"))}
        self.assertEqual(self._fetch(), "lyrics_ready")
        self.assertEqual(cache.get("a::곡")["source"], "netease")


class ReadTextTest(unittest.TestCase):
    """로컬 가사 파일의 글자 형식"""

    def test_encodings(self):
        """옛 한글 형식(CP949)의 파일에서 한글이 사라지던 문제"""
        path, text = TEMP / "encoding.lrc", "[00:01.00]새벽 산책 똠방각하\n[00:05.00]Paper 夜の観覧車"
        korean = text.replace("夜の観覧車", "")
        for encoding, written in [("cp949", korean), ("euc-kr", "[00:01.00]새벽 산책"), ("utf-8", text),
                                  ("utf-8-sig", text), ("utf-16", text), ("ascii", "[00:01.00]Paper")]:
            with self.subTest(encoding):
                path.write_bytes(written.encode(encoding))
                self.assertEqual(fetcher_module.read_text(path), written)

    def test_partly_broken_utf8(self):
        """몇 글자만 깨진 UTF-8 파일을 다른 형식으로 잘못 읽지 않음"""
        path = TEMP / "encoding.lrc"
        path.write_bytes("[00:01.00]새벽 산책".encode() + b"\xec\xff" + "\n[00:05.00]첫눈 오는 거리".encode())
        self.assertEqual(fetcher_module.read_text(path), "[00:01.00]새벽 산책\n[00:05.00]첫눈 오는 거리")

