"""로마자로 적은 일본어 가사보다 일본어 가사를 우선 (가사는 시험용으로 지은 문장)"""
import time
import unicodedata
import unittest
from unittest import mock

from src.lyrics import cache, fetcher as fetcher_module
from src.lyrics.matching import GuessMatcher, RULES_VERSION
from src.lyrics.race import SearchRace
from src.lyrics.romaji import is_japanese_version, is_romaji, is_same_song
from src.lyrics.sources.lrclib import LrclibSearch
from src.media.base import TrackInfo
from tests.test_sources import ServerCase, lrclib_item, netease_song

JAPANESE = ["きょうはとてもいい天気ですね", "ちょっとそこまで歩いてみましょう", "あしたもまたここで会えるといいな",
            "シャツを洗ってからでかけたい", "ずっとまえからしっていたんだ"]
ROMAJI = ["Kyou wa totemo ii tenki desu ne", "Chotto soko made aruite mimashou", "Ashita mo mata koko de aeru to ii na",
          "Shatsu wo aratte kara dekaketai", "Zutto mae kara shitte itanda"]
# 표기법이 다른 로마자
KUNREI = ["Kyō wa totemo ī tenki desu ne", "Tyotto soko made aruite mimasyō", "Asita mo mata koko de aeru to ī na",
          "Syatu o aratte kara dekaketai", "Zutto mae kara sitte itanda"]
OTHER_JAPANESE = ["ねこがまどからそとをみている", "おなかがすいたらかえっておいで", "ゆうやけぞらにふねがうかぶよ"]
ENGLISH = ["The weather is so nice today", "Let us take a little walk over there", "I hope we meet again tomorrow",
           "I want to wash my shirt before going out", "I have known it for a long time"]
KOREAN = ["Oneureun nalssiga cham jonneyo", "Jeogikkaji jamkkan georeobolkkayo", "Naeildo yeogiseo mannamyeon jokesseo",
          "Syeocheureul ppalgo naseo nagago sipeo", "Oraejeonbuteo algo isseosseo"]


def lrc(lines, step=10) -> str:
    return "\n".join(f"[00:{i * step:02}.00]{line}" for i, line in enumerate(lines))


class RomajiTest(unittest.TestCase):
    def test_is_romaji(self):
        for lines, expected in ((ROMAJI, True), (KUNREI, True), (["作词 : 某某", *ROMAJI], True),
                                (JAPANESE, False), (ENGLISH, False), (KOREAN, False), (ROMAJI[:1], False), ([], False)):
            with self.subTest(lines[:1]):
                self.assertEqual(is_romaji(lines), expected)

    def test_same_song(self):
        for romaji in (ROMAJI, KUNREI):
            self.assertTrue(is_japanese_version(JAPANESE, romaji))
            self.assertFalse(is_japanese_version(OTHER_JAPANESE, romaji))
        self.assertFalse(is_japanese_version(ROMAJI, JAPANESE))
        # 가나가 조금 섞인 가사는 우연히 맞을 수 있음
        self.assertFalse(is_same_song(ROMAJI, ["오늘은 とても 좋은 날", "totemo"]))


class RaceTest(unittest.TestCase):
    def _choose(self, *plans) -> tuple[str, float]:
        """순위 순서로 (소스, 응답까지 초, 가사)를 시작해 (고른 소스, 걸린 시간)"""
        race, started = SearchRace(TrackInfo("曲", "歌手")), time.monotonic()
        for rank, (source, delay, lines) in enumerate(plans):
            race.start(source, source, rank, lambda d=delay, l=lines: time.sleep(d) or (
                l and {"lrc_text": lrc(l), "plain_text": None}))
        while not (choice := race.choice()):
            self.assertTrue(race.wait())
        return choice[0], time.monotonic() - started

    def test_japanese_wins_over_romaji(self):
        for name, plans, expected, longest in (
            ("순위가 낮은 일본어 가사를 기다림", (("a", 0, ROMAJI), ("b", .4, JAPANESE)), "b", .9),
            ("일본어 가사가 순위도 높음", (("a", .2, JAPANESE), ("b", 0, ROMAJI)), "a", .7),
            ("다른 노래의 일본어 가사는 고르지 않음", (("a", 0, ROMAJI), ("b", .1, OTHER_JAPANESE)), "a", .6),
            ("로마자뿐이면 그대로 사용", (("a", 0, ROMAJI), ("b", .1, None)), "a", .6),
            ("오래 기다리지 않음", (("a", 0, ROMAJI), ("b", 4, JAPANESE)), "a", 2.0),
            ("영어 가사는 기다리지 않음", (("a", 0, ENGLISH), ("b", 1, JAPANESE)), "a", .5),
        ):
            with self.subTest(name):
                source, elapsed = self._choose(*plans)
                self.assertEqual(source, expected)
                self.assertLess(elapsed, longest)


class SearchRomajiTest(ServerCase):
    """실제 소스 코드로 검색하고, 저장된 로마자 가사를 재생할 때 바꿈"""

    def _lrclib(self, *items):
        self.servers.lrclib = [lrclib_item(*item) for item in items]

    def test_lrclib_prefers_japanese(self):
        # 가수 표기가 달라 순위가 낮아도 가사가 같은 노래면 선택
        self._lrclib(("natori", "propose", lrc(ROMAJI), 170), ("なとり", "プロポーズ", lrc(JAPANESE), 171))
        self.assertEqual(self._search("natori", "propose", 170), ("lrclib", lrc(JAPANESE)))

    def test_lrclib_keeps_romaji_without_a_match(self):
        for name, other in (("다른 노래", ("natori", "propose", lrc(OTHER_JAPANESE), 172)),
                            ("길이가 다른 음원", ("natori", "propose", lrc(JAPANESE), 240))):
            with self.subTest(name):
                cache.delete("natori::propose")
                self._lrclib(("natori", "propose", lrc(ROMAJI), 170), other)
                self.assertEqual(self._search("natori", "propose", 170), ("lrclib", lrc(ROMAJI)))

    def test_netease_japanese_replaces_lrclib_romaji(self):
        self._lrclib(("natori", "propose", lrc(ROMAJI), 170))
        self.servers.netease = {"result": {"songs": [netease_song(1, "propose", "natori", duration=170)]}}
        self.servers.netease_lyrics = {1: lrc(JAPANESE)}
        self.assertEqual(self._search("natori", "propose", 170), ("netease", lrc(JAPANESE)))

    def test_translated_cover_is_not_chosen(self):
        """NetEase를 먼저 보는 설정에서 propose에 다른 가수의 러시아어 버전이 나오던 문제"""
        self.fetcher._cfg.source_priority = ["netease", "lrclib"]
        self._lrclib(("natori", "Propose", lrc(ROMAJI), 178), ("なとり / natori", "Propose", lrc(JAPANESE), 178))
        self.servers.netease_lyrics = {1: lrc(["Это совсем другая песня", "Здесь нет японского текста"])}
        for title in ("Propose (Russian ver.)", "Propose"):   # 제목에 표시가 없으면 가사의 문자로 구분
            with self.subTest(title):
                cache.delete("natori::propose")
                self.servers.netease = {"result": {"songs": [netease_song(1, title, "Sati Akura", duration=177)]}}
                self.assertEqual(self._search("natori", "propose", 178), ("lrclib", lrc(JAPANESE)))

    def test_same_singer_wins_over_source_order(self):
        """곡 길이를 모를 때 NetEase의 이름만 같은 노래가 lrclib의 같은 가수 노래를 이기던 문제"""
        self.fetcher._cfg.source_priority = ["netease", "lrclib"]
        self.servers.netease = {"result": {"songs": [netease_song(1, "Propose", "安七炫", duration=264)]}}
        self.servers.netease_lyrics = {1: lrc(ENGLISH)}
        self._lrclib(("natori", "Propose", lrc(ROMAJI), 178), ("なとり", "プロポーズ", lrc(JAPANESE), 178))
        self.assertEqual(self._search("natori", "propose"), ("lrclib", lrc(JAPANESE)))
        cache.clear_all()
        self.servers.lrclib = []
        self.assertEqual(self._search("natori", "propose"), ("netease", lrc(ENGLISH)))   # 다른 결과가 없으면 사용

    def test_only_song_with_the_title(self):
        """원곡 가수를 알 수 없는 커버는 그 제목의 노래가 하나뿐일 때만 채택"""
        def _songs(title, *lyrics):
            self._lrclib(*((f"가수{i}", title, lrc(lines), 203) for i, lines in enumerate(lyrics)))
        for artist, title, name, lyrics, duration, expected in (
            ("비챤 VIichan", "유령도쿄／Cover ✦", "유령도쿄(Ayase) / 아오쿠모 린 Cover", [JAPANESE] * 3, 0, JAPANESE),
            ("비챤 VIichan", "유령도쿄／Cover ✦", "유령도쿄(Ayase) / 아오쿠모 린 Cover", [JAPANESE] * 3, 215, JAPANESE),
            ("비챤 VIichan", "유령도쿄／Cover ✦", "유령도쿄(Ayase) / 아오쿠모 린 Cover", [JAPANESE] * 3, 300, None),   # 길이가 다름
            ("비챤 VIichan", "유령도쿄／Cover ✦", "유령도쿄", [JAPANESE, JAPANESE, KOREAN], 0, None),   # 동명이곡이 있음
            ("비챤 VIichan", "유령도쿄／Cover ✦", "유령도쿄", [JAPANESE] * 2, 0, None),   # 등록이 적어 알 수 없음
            ("비챤 VIichan", "appetite／Cover ✦", "appetite", [JAPANESE] * 3, 0, None),   # 흔한 제목
            ("내가 듣고 싶은 노래", "괴수의 꽃노래 (Vaundy) - 아이리 칸나", "괴수의 꽃노래 (怪獣の花唄)", [JAPANESE] * 3, 0, JAPANESE),
            ("isegye idol", "이세계아이돌 '유령도쿄' Special Clip", "유령도쿄", [KOREAN] * 3, 0, None),   # 자기 노래
        ):
            with self.subTest(title, duration=duration, lyrics=len(lyrics), expected=bool(expected)):
                _songs(name, *lyrics)
                matcher = GuessMatcher(TrackInfo(title, artist, duration=duration))
                found = LrclibSearch(matcher).search_only_song(name, matcher)
                self.assertEqual(found and (found["lrc_text"], found["verified"]), expected and (lrc(expected), False))
        # 자음과 모음으로 풀린 제목도 합쳐서 검색
        with mock.patch.object(LrclibSearch, "search_only_song", return_value=None) as search:
            self._lrclib()
            self._search("오덕게이머", unicodedata.normalize("NFD", "우르릉 쾅쾅쾅 아이네 cover | 가사/lyrics"))
        self.assertIn("우르릉 쾅쾅쾅", [call.args[0] for call in search.call_args_list])
        cache.clear_all()   # 앞의 검색이 모두 실패했을 때 사용되는지
        _songs("괴수의 꽃노래 (怪獣の花唄)", *[JAPANESE] * 3)
        self.assertEqual(self._search("내가 듣고 싶은 노래", "괴수의 꽃노래 (Vaundy) - 아이리 칸나"), ("lrclib", lrc(JAPANESE)))

    def _replay(self, saved, found, rules=RULES_VERSION, age_days=8, chosen=False) -> str:
        """저장된 가사가 있는 곡을 재생한 뒤 남은 가사"""
        with mock.patch.object(cache.time, "time", return_value=time.time() - age_days * 86400):
            cache.replace("natori::propose", "lrclib", lrc(saved), None, chosen=chosen)
        with cache._lock:
            cache._get_con().execute("UPDATE lyrics SET rules = ?", (rules,))
        self._lrclib(("natori", "propose", lrc(found, 9), 170))
        with mock.patch.object(fetcher_module, "_DURATION_WAIT_SEC", .1):
            self.fetcher._recheck(TrackInfo("propose", "natori", duration=170))
        return cache.get("natori::propose")["lrc_text"]

    def test_saved_romaji_is_replaced_when_played(self):
        new = lrc(JAPANESE, 9)
        self.assertEqual(self._replay(ROMAJI, JAPANESE), new)
        self.assertEqual(self._replay(ROMAJI, JAPANESE, rules=0, age_days=0), new)   # 이전 버전이 저장한 곡은 바로

    def test_saved_lyrics_are_kept(self):
        for name, saved, found, options in (
            ("직접 고른 가사", ROMAJI, JAPANESE, {"chosen": True}),
            ("찾아본 지 얼마 안 됨", ROMAJI, JAPANESE, {"age_days": 1}),
            ("여전히 로마자뿐", ROMAJI, ROMAJI, {}),
            ("확인을 마친 곡에 다른 노래", ROMAJI, OTHER_JAPANESE, {}),
            ("로마자 대신 번역한 가사를 쓰지 않음", ROMAJI, ENGLISH, {"rules": 0}),
            ("일본어를 로마자로 바꾸지 않음", JAPANESE, ROMAJI, {"rules": 0}),
        ):
            with self.subTest(name):
                self.assertEqual(self._replay(saved, found, **options), lrc(saved))
        self.assertFalse(cache.is_review_due("natori::propose", -1))   # 같은 노래임을 확인했으므로 끝
