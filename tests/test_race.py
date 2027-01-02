"""여러 서버의 가사 중 무엇을 언제 보여 줄지 정하는 규칙"""
import time
import unittest

from src.lyrics.race import SearchRace
from src.media.base import TrackInfo

KOREAN = ["오늘도 너를 기다리는 밤", "창밖에는 비가 내리고", "멀리서 들려오는 노래", "잊었던 약속이 떠올라", "다시 만날 그날까지"]
OTHER = ["바다로 떠나는 기차", "모래 위에 적은 이름", "파도가 지워 버린 하루", "뜨거운 여름의 끝에서", "우리는 손을 흔들었지"]
JAPANESE = ["きょうもきみをまつよる", "まどのそとにはあめがふる", "とおくからきこえるうた", "わすれたやくそくをおもいだす", "またあえるひまで"]


def result(lines, verified=True, synced=True) -> dict:
    """검색 결과 하나"""
    lrc = "\n".join(f"[00:{i + 10:02}.00]{line}" for i, line in enumerate(lines))
    return {"lrc_text": lrc if synced else None, "plain_text": None if synced else "\n".join(lines),
            "verified": verified}


class RaceTest(unittest.TestCase):
    def _choose(self, *plans, title="곡", duration=200.0) -> tuple[str, float]:
        """순위 순서로 (소스, 응답까지 초, 결과)를 시작해 (고른 소스, 걸린 시간)"""
        track = TrackInfo(title, "가수")
        track.duration = duration
        race, started = SearchRace(track), time.monotonic()
        for rank, (source, delay, found) in enumerate(plans):
            race.start(rank, source, rank, lambda d=delay, f=found: time.sleep(d) or f)
        while not (choice := race.choice()):
            self.assertTrue(race.wait())
        return choice[0], time.monotonic() - started

    def _check(self, cases):
        """(설명, 검색들, 옵션, 고를 소스, 최소·최대 시간)"""
        for name, plans, options, expected, shortest, longest in cases:
            with self.subTest(name):
                source, elapsed = self._choose(*plans, **options)
                self.assertEqual(source, expected)
                self.assertTrue(shortest <= elapsed < longest, elapsed)

    def test_servers_agree(self):
        """가수를 확인하지 못했어도 서로 다른 서버의 가사가 같으면 기다리지 않음"""
        a, b, other = result(KOREAN, False), result(KOREAN, False), result(OTHER, False)
        slow = ("c", .8, None)
        self._check((
            ("두 서버가 같음", (("a", 0, a), ("b", 0, b), slow), {}, "a", 0, .5),
            ("순위가 높아도 혼자 다르면 고르지 않음", (("x", 0, other), ("a", 0, a), ("b", .1, b), slow), {}, "a", 0, .6),
            ("같은 서버의 두 결과는 근거가 아님", (("a", 0, a), ("a", 0, b), slow), {}, "a", .7, 1.3),
            ("서로 다르면 기다림", (("a", 0, a), ("b", 0, other), slow), {}, "a", .7, 1.3),
            ("곡 길이를 모르면 기다림", (("a", 0, a), ("b", 0, b), slow), {"duration": 0}, "a", .7, 1.3),
        ))

    def test_verified_plain_lyrics(self):
        """가수까지 확인한 싱크 없는 가사로, 제목만 같은 싱크 가사가 이 곡인지 확인"""
        plain = result(KOREAN, synced=False)
        self._check((
            ("다른 노래의 싱크 가사는 고르지 않음", (("a", 0, result(OTHER, False)), ("b", .1, plain)), {}, "b", 0, .5),
            ("같은 노래면 기다리지 않고 싱크 가사를 고름",
             (("a", 0, result(KOREAN, False)), ("b", 0, plain), ("c", .8, None)), {}, "a", 0, .5),
            ("안내문은 근거가 아님",
             (("a", 0, result(KOREAN, False)), ("b", 0, result(["Instrumental"], synced=False))), {}, "a", 0, .5),
        ))

    def test_marked_japanese_version(self):
        """한글 제목이어도 일본어 버전이라고 적혀 있으면 한국어 가사를 기다리지 않음"""
        self._check([("일본어 버전", [("lrclib", 0, result(JAPANESE)), ("netease", 9, None)],
                      {"title": "여로 (Japanese ver.)"}, "lrclib", 0, .5)])

    def test_japanese_version_of_korean_song(self):
        """제목이 한국어면 같은 가수의 일본어 버전보다 한국어 가사를 고름"""
        plans = (("a", 0, result(JAPANESE)), ("b", .3, result(KOREAN)))
        self._check((
            ("한국어 가사를 기다림", plans, {"title": "Love (사랑)"}, "b", .2, .8),
            ("한국어 가사가 없으면 그대로", (plans[0], ("b", .1, None)), {}, "a", 0, .5),
            ("가수를 확인하지 못한 한국어 가사로는 바꾸지 않음",
             (plans[0], ("b", .1, result(OTHER, False))), {}, "a", 0, .5),
            ("한글 제목이 아니면 기다리지 않음", plans, {"title": "Love"}, "a", 0, .2),
            ("한글은 번역한 제목", plans, {"title": "もう少しだけ (조금만 더)"}, "a", 0, .2),
            ("커버는 원곡의 언어로 부르기도 함", plans, {"title": "사랑 / 누구 cover"}, "a", 0, .2),
        ))


if __name__ == "__main__":
    unittest.main()
