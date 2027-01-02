"""번역 조율 — 서비스 자동 전환, 저장, 곡을 빨리 넘길 때의 처리"""
import threading
import unittest
from unittest import mock

from src.config import TranslationConfig
from src.lyrics import cache, translator as translator_module
from src.lyrics.translator import LyricsTranslator
from src.lyrics.translators import deepl, fallback_order
from src.lyrics.translators.base import (
    AUTH, BUSY, LIMITED, NO_KEY, NOT_INSTALLED, QUOTA, REFUSED, TranslationError, TranslationRequest, has_other_lines,
)
from tests.support import CacheCase, full_disk, record, unreadable_cache, wait_until

TRACK = "a::t"


class TranslatorCase(CacheCase):
    def setUp(self):
        super().setUp()
        self.calls = []      # 요청을 받은 서비스
        self.failures = {}   # 서비스 → 오류 종류 또는 예외
        self.log = []
        providers = {name: self._provider(name) for name in ("deepl", "claude", "google")}
        patcher = mock.patch.object(translator_module, "PROVIDERS", providers)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _provider(self, name):
        def translate(request, api_key):
            if name != "google" and not api_key:
                raise TranslationError(NO_KEY)
            self.calls.append(name)
            failure = self.failures.get(name)
            if isinstance(failure, Exception):
                raise failure
            if failure:
                raise TranslationError(failure)
            return [name] * len(request.lines)
        return translate

    def _make(self, deepl="", claude="", provider="deepl") -> LyricsTranslator:
        translator = LyricsTranslator(TranslationConfig(provider, deepl, claude))
        self.addCleanup(translator.shutdown)
        for name in ("ready", "fallback", "failed"):
            record(self.log, name, getattr(translator, f"translation_{name}"))
        return translator

    def _translate(self, translator):
        """번역이 끝날 때까지 기다려 (요청한 서비스, 알림) 반환"""
        self.calls.clear()
        self.log.clear()

        def finished():
            return any(e[0] == "failed" or e[0] == "ready" and e[2][0][1] for e in list(self.log))

        translator.translate_async(TRACK, ["空"], "ko")
        self.assertTrue(wait_until(finished, 20))   # 첫 실행은 일본어 사전을 불러옴
        return self.calls, [e[2][0][1] if e[0] == "ready" else (e[0], e[2]) for e in self.log]


class StorageTest(TranslatorCase):
    def test_translation_is_shown_when_it_cannot_be_saved(self):
        for broken in (full_disk, unreadable_cache):
            with self.subTest(broken.__name__), broken():
                self.assertEqual(self._translate(self._make(deepl="d")), (["deepl"], [None, "deepl"]))


class FallbackTest(TranslatorCase):
    def test_order(self):
        self.assertEqual(fallback_order("deepl"), ["deepl", "claude", "google"])
        self.assertEqual(fallback_order("claude"), ["claude", "deepl", "google"])

    def test_switches_to_next_service(self):
        for name, failures, keys, calls, used in [
            ("DeepL 실패", {"deepl": QUOTA}, {"deepl": "d", "claude": "c"}, ["deepl", "claude"], "claude"),
            ("둘 다 실패", {"deepl": QUOTA, "claude": AUTH}, {"deepl": "d", "claude": "c"},
             ["deepl", "claude", "google"], "google"),
            ("Claude 키 없음", {"deepl": BUSY}, {"deepl": "d"}, ["deepl", "google"], "google"),
            ("키가 전혀 없음", {}, {}, ["google"], "google"),
            ("Claude 선택", {"claude": REFUSED}, {"deepl": "d", "claude": "c", "provider": "claude"},
             ["claude", "deepl"], "deepl"),
            ("예상 못 한 오류", {"deepl": RuntimeError()}, {"deepl": "d"}, ["deepl", "google"], "google"),
        ]:
            with self.subTest(name):
                cache.clear_all()
                self.failures = failures
                self.assertEqual(self._translate(self._make(**keys)), (calls, [None, ("fallback", used), used]))

    def test_no_switch_when_selected_works(self):
        translator = self._make(deepl="d", claude="c")
        self.assertEqual(self._translate(translator), (["deepl"], [None, "deepl"]))
        # 저장된 번역은 다시 요청하지 않고 발음과 함께 한 번에 표시
        self.assertEqual(self._translate(translator), ([], ["deepl"]))

    def test_all_failed(self):
        """모두 실패하면 고칠 수 있는 오류를 알리고, 저장하지 않으며, 잠시 다시 요청하지 않음"""
        self.failures = {"deepl": QUOTA, "google": QUOTA}
        translator = self._make(deepl="d")
        self.assertEqual(self._translate(translator), (["deepl", "google"], [None, ("failed", QUOTA)]))
        self.assertIsNone(cache.get_translation(TRACK, "ko"))
        self.failures = {}
        self.assertEqual(self._translate(translator), ([], [None, ("failed", QUOTA)]))
        translator._cfg.claude_api_key = "new"   # 키를 추가하면 바로 사용
        self.assertEqual(self._translate(translator), (["claude"], [None, ("fallback", "claude"), "claude"]))

    def test_failure_without_key(self):
        """키 없이 쓰는 Google이 잠시 실패했을 때 키를 넣으라고 하지 않음. Google을 쓸 수 없을 때만 안내"""
        for kind, reported in [(LIMITED, LIMITED), (BUSY, BUSY), (NOT_INSTALLED, NO_KEY)]:
            with self.subTest(kind):
                self.failures = {"google": kind}
                self.assertEqual(self._translate(self._make()), (["google"], [None, ("failed", reported)]))

    def test_key_problem_is_reported_once(self):
        """키가 틀리거나 한도를 다 쓰면 다른 서비스로 번역하더라도 한 번 알리고, 풀리면 다시 알림"""
        translator, seen = self._make(deepl="d", claude="c"), []
        record(seen, "problem", translator.key_problem)
        self.failures = {"deepl": QUOTA, "claude": BUSY}   # 연결 실패는 사용자가 고칠 것이 아님
        for _ in range(2):
            cache.clear_all()
            translator._recent_errors.clear()
            self._translate(translator)
        self.assertEqual((seen, translator.key_problems()), ([("problem", "deepl", QUOTA)], {"deepl": QUOTA}))
        self.failures = {}
        cache.clear_all()
        translator._recent_errors.clear()
        self._translate(translator)
        self.assertEqual((seen[1:], translator.key_problems()), ([("problem", "deepl", "")], {}))

    def test_problem_of_old_key_is_not_reported(self):
        """요청하는 사이에 키를 바꿨으면 이전 키의 문제는 알리지 않음"""
        translator = self._make(deepl="d")
        self.failures = {"deepl": AUTH}
        old = TranslationConfig("deepl", "옛-키", "")
        with self.assertRaises(TranslationError):
            translator._request("deepl", old.api_key("deepl"), TranslationRequest(["空"], "ja", "ko"))
        self.assertEqual(translator.key_problems(), {})

    def test_restored_bad_key_is_reported_again(self):
        """틀린 키를 지웠다가 되돌리면, 요청을 쉬는 동안에도 이유를 다시 표시"""
        translator, seen = self._make(deepl="d"), []
        record(seen, "problem", translator.key_problem)
        self.failures = {"deepl": AUTH}
        self._translate(translator)
        for key in ("", "d"):
            translator._cfg.deepl_api_key = key
            translator.forget_changed_keys()
            cache.clear_all()
            self._translate(translator)
        self.assertEqual([kind for *_, kind in seen], [AUTH, "", AUTH])

    def test_unsendable_key(self):
        """한글이나 공백이 섞인 키는 연결 오류가 아니라 잘못된 키로 알림"""
        for key in ("한글키", "a b", "a\u200bb"):
            translator = self._make(deepl=key)
            self.assertEqual(self._translate(translator)[0], ["google"])
            self.assertEqual(translator.key_problems(), {"deepl": AUTH})
            cache.clear_all()


class RetranslateTest(TranslatorCase):
    """사용자가 요청한 다시 번역"""

    def _saved(self) -> str | None:
        saved = cache.get_translation(TRACK, "ko")
        return saved[0][1] if saved else None

    def _retranslate(self, translator) -> list:
        """끝날 때까지 기다린 뒤의 알림 (완료 또는 실패)"""
        done = []
        record(done, "done", translator.retranslated)
        record(done, "failed", translator.translation_failed)
        self.assertTrue(translator.retranslate_async(TRACK, ["空"], "ko"))
        self.assertTrue(wait_until(lambda: done and not translator._retranslating, 20))
        return [entry[0::2] for entry in done]

    def test_replaces_old_translation(self):
        cache.put_translation(TRACK, "ko", [["", "옛 번역"]])
        translator = self._make(deepl="d")
        # 최근 오류로 쉬는 중이어도 직접 요청하면 다시 시도
        translator._recent_errors[("deepl", "d")] = (BUSY, float("inf"))
        self.assertEqual(self._retranslate(translator), [("done", "deepl")])
        self.assertEqual((self.calls, self._saved()), (["deepl"], "deepl"))

    def test_failure_keeps_old_translation(self):
        """선택한 서비스가 실패해도 기존 번역을 잃거나 다른 서비스의 번역으로 바꾸지 않음"""
        cache.put_translation(TRACK, "ko", [["", "옛 번역"]])
        self.failures["deepl"] = QUOTA
        self.assertEqual(self._retranslate(self._make(deepl="d", claude="c")), [("failed", QUOTA)])
        self.assertEqual((self.calls, self._saved()), (["deepl"], "옛 번역"))

    def test_uses_other_services_without_translation(self):
        self.failures["deepl"] = QUOTA
        self.assertEqual(self._retranslate(self._make(deepl="d")), [("done", "google")])
        self.assertEqual(self._saved(), "google")

    def test_resting_services_are_asked_again(self):
        """대신 쓰는 서비스가 잠시 쉬는 중이어도 직접 요청하면 물어봄. 키 문제는 다시 물어도 같음"""
        for kind, called in ((BUSY, True), (LIMITED, True), (QUOTA, False), (AUTH, False)):
            with self.subTest(kind):
                cache.clear_all()
                self.calls.clear()
                translator = self._make(claude="c")
                translator._recent_errors[("claude", "c")] = (kind, float("inf"))
                self.assertEqual(self._retranslate(translator), [("done", "claude" if called else "google")])

    def test_not_needed(self):
        self.assertFalse(self._make(deepl="d").retranslate_async(TRACK, ["한국어 가사"], "ko"))
        self.assertEqual(self.calls, [])

    def test_repeated_clicks_request_once(self):
        """여러 번 눌러도 비용이 한 번만 들게 함"""
        started, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def slow(request, _key):
            self.calls.append("deepl")
            started.set()
            release.wait(10)
            return ["새 번역"] * len(request.lines)
        translator_module.PROVIDERS["deepl"] = slow
        translator = self._make(deepl="d")
        translator.retranslate_async(TRACK, ["空"], "ko")
        self.assertTrue(started.wait(20))
        translator.retranslate_async(TRACK, ["空"], "ko")
        release.set()
        self.assertTrue(wait_until(lambda: not translator._retranslating))
        self.assertEqual((self.calls, self._saved()), (["deepl"], "새 번역"))


class UpgradeTest(TranslatorCase):
    """Google 번역으로 저장된 곡을 재생할 때 선택한 서비스로 바꾸기"""

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(translator_module, "pronounce_lines", return_value=[None])   # 사전을 읽지 않게 함
        patcher.start()
        self.addCleanup(patcher.stop)

    def _play(self, translator, provider="google"):
        """저장된 번역이 있는 곡을 재생. (요청한 서비스, 화면에 보낸 번역, 저장된 번역)"""
        cache.put_translation(TRACK, "ko", [["", "옛 번역"]], provider)
        self.calls.clear()
        self.log.clear()
        ran = []
        with mock.patch.object(translator_module, "run_in_background", lambda job: ran.append(job())):
            translator.translate_async(TRACK, ["空"], "ko")
            translator._pool.submit(lambda: None).result(20)
        return self.calls, [e[2][0][1] if e[0] == "ready" else e for e in self.log], \
            cache.get_translation(TRACK, "ko")[0][1]

    def test_replaces_google_translation(self):
        """저장된 번역을 먼저 보여 주고 바꿈. 바꾼 뒤에는 다시 요청하지 않음"""
        translator = self._make(deepl="d")
        self.assertEqual(self._play(translator), (["deepl"], ["옛 번역", "deepl"], "deepl"))
        self.assertEqual(cache.translation_provider(TRACK, "ko"), "deepl")

    def test_keeps_other_translations(self):
        """다른 서비스의 번역이거나, 어디서 번역했는지 모르거나, 키가 없으면 그대로 둠"""
        for name, keys, provider in [("선택한 서비스", {"deepl": "d"}, "deepl"), ("다른 서비스", {"deepl": "d"}, "claude"),
                                     ("모름", {"deepl": "d"}, None), ("키 없음", {"claude": "c"}, "google")]:
            with self.subTest(name):
                self.assertEqual(self._play(self._make(**keys), provider), ([], ["옛 번역"], "옛 번역"))

    def test_failure_is_quiet(self):
        """실패하면 알리거나 다른 서비스로 넘어가지 않음. 나중에 다시 시도하되 거절한 곡은 되풀이하지 않음"""
        for kind, again in [(QUOTA, ["deepl"]), (REFUSED, [])]:
            with self.subTest(kind):
                translator = self._make(deepl="d", claude="c")
                self.failures["deepl"] = kind
                self.assertEqual(self._play(translator), (["deepl"], ["옛 번역"], "옛 번역"))
                translator._recent_errors.clear()   # 쉬는 시간이 지남
                self.assertEqual(self._play(translator)[0], again)

    def test_marks_translations_saved_before_update(self):
        """이전 버전의 파일에는 서비스가 적혀 있지 않으므로 저장한 때로 구분"""
        cache.put_translation("a::옛 곡", "ko", [["", "번역"]])
        cache.put_translation("a::새 곡", "ko", [["", "번역"]])
        con = cache._get_con()
        con.execute("UPDATE translations SET fetched_at = 1700000000 WHERE track_id = 'a::옛 곡'")
        con.execute("ALTER TABLE translations DROP COLUMN provider")
        con.commit()
        con.close()
        cache._con = None
        self.assertEqual([cache.translation_provider(f"a::{t}", "ko") for t in ("옛 곡", "새 곡")], ["google", None])


    def test_replaces_mixed_lines(self):
        """다른 줄의 번역이 섞인 채 저장된 곡은 그 줄을 비워 보여 주고 다시 번역. 키가 없으면 비우기만 함"""
        mixed = "다른 줄의 번역까지 " * 10
        with mock.patch.object(cache, "get_translation", return_value=[["", mixed]]):
            for provider, keys, expected in [("deepl", {"deepl": "d"}, [None, "deepl"]), (None, {"deepl": "d"}, [None, "deepl"]),
                                             ("claude", {"deepl": "d"}, [mixed]), ("deepl", {}, [None])]:
                with self.subTest(provider=provider, keys=keys):
                    self.assertEqual(self._play(self._make(**keys), provider)[1], expected)

    def test_empty_translation_is_not_requested_again(self):
        """모든 줄이 비었으면 재생할 때마다 요청하던 문제. Google이나 예전의 실패는 다시 요청"""
        for provider, expected in [("deepl", []), ("claude", []), (None, ["deepl"]), ("google", ["deepl"])]:
            with self.subTest(provider=provider), \
                    mock.patch.object(cache, "get_translation", return_value=[["", None]]):
                self.assertEqual(self._play(self._make(deepl="d"), provider)[0], expected)


class DeeplMixedLinesTest(unittest.TestCase):
    """DeepL이 짧은 줄의 번역에 문맥으로 보낸 다른 줄까지 넣는 문제"""
    LINES = ["空が青い", "君と歩く", "stay with me"]
    MIXED = "하늘이 푸르고 너와 함께 걷는 이 길에서 언제까지나 곁에 있어 줘, 그리고 다시 만나자"

    def _translate(self, *answers):
        """DeepL의 답을 차례로 흉내 내어 (번역, 보낸 요청들) 반환"""
        bodies = []

        def post(_key, body):
            bodies.append(body)
            return [answers[min(len(bodies) - 1, len(answers) - 1)].get(line, "번역") for line in body["text"]]

        with mock.patch.object(deepl, "_post", post):
            result = deepl.translate(TranslationRequest(self.LINES, "en", "ko"), "key")
        return result, bodies

    def test_mixed_line_is_translated_without_context(self):
        result, bodies = self._translate({self.LINES[1]: self.MIXED}, {self.LINES[1]: "너와 걸어"})
        self.assertEqual(result, ["번역", "너와 걸어", "번역"])
        self.assertEqual([body["text"] for body in bodies], [self.LINES, [self.LINES[1]]])
        self.assertIn("context", bodies[0])
        self.assertNotIn("context", bodies[1])

    def test_line_is_left_empty_when_still_mixed(self):
        self.assertEqual(self._translate({self.LINES[1]: self.MIXED})[0], ["번역", None, "번역"])

    def test_first_answer_is_kept_when_second_request_fails(self):
        """섞인 줄을 다시 요청하다 실패해도, 이미 받은 나머지 번역을 버리지 않음"""
        with mock.patch.object(deepl, "_post", side_effect=[["번역", self.MIXED, "번역"], TranslationError(BUSY)]):
            result = deepl.translate(TranslationRequest(self.LINES, "en", "ko"), "key")
        self.assertEqual(result, ["번역", None, "번역"])

    def test_normal_song_is_requested_once(self):
        self.assertEqual(len(self._translate({})[1]), 1)

    def test_limit(self):
        """영어는 같은 뜻이라도 훨씬 길므로 더 길게 허용"""
        english = "The moonlight before my bed shines like frost on the ground"
        for line, translation, lang, expected in [
            ("空", "하늘을 올려다봐", "ko", False), ("空", None, "ko", False), ("君と歩く", self.MIXED, "ko", True),
            ("床前明月光疑是", english, "en", False), ("床前明月光疑是", english * 3, "en", True),
        ]:
            with self.subTest(translation=translation):
                self.assertEqual(has_other_lines(line, translation, lang), expected)


class SharedLyricsTest(TranslatorCase):
    """같은 가사가 다른 이름으로 이미 번역돼 있을 때"""
    LINES = ["空", "", "海の向こう"]

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(translator_module, "pronounce_lines", lambda lines, *_: [None] * len(lines))
        patcher.start()
        self.addCleanup(patcher.stop)

    @staticmethod
    def _save(name, provider, lrc="[00:01.00]空\n[00:02.00]\n[00:03.00]海の向こう", trans=("하늘", None, "바다 너머"),
              plain=None):
        """번역까지 저장된 다른 곡"""
        cache.put(f"a::{name}", "lrclib", lrc, plain)
        cache.put_translation(f"a::{name}", "ko", [[None, t] for t in trans], provider)

    def _play(self, translator, ui_lang="ko"):
        """(요청한 서비스, 마지막으로 보여 준 번역, 저장된 서비스)"""
        self.calls.clear()
        self.log.clear()
        with mock.patch.object(translator_module, "run_in_background", lambda job: job()):
            translator.translate_async(TRACK, self.LINES, ui_lang)
            translator._pool.submit(lambda: None).result(20)
        return self.calls, [t for _, t in self.log[-1][2]], cache.translation_provider(TRACK, ui_lang)

    def test_uses_translation_of_same_lyrics(self):
        """시각, 빈 줄, 싱크 여부가 달라도 가사가 같으면 요청하지 않음"""
        for name, saved in [
            ("같은 가사", {}),
            ("시각만 다름", {"lrc": "[00:11.50]空\n[00:12.00]\n[00:13.00]海の向こう"}),
            ("빈 줄이 없음", {"lrc": "[00:01.00]空\n[00:03.00]海の向こう", "trans": ("하늘", "바다 너머")}),
            ("싱크 없는 가사", {"lrc": None, "plain": "空\n\n海の向こう", "trans": ("하늘", "바다 너머")}),
        ]:
            with self.subTest(name):
                cache.clear_all()
                self._save("다른 이름", "deepl", **saved)
                self.assertEqual(self._play(self._make(deepl="d")), ([], ["하늘", None, "바다 너머"], "deepl"))

    def test_ignores_different_lyrics(self):
        for name, saved in [
            ("한 줄이 다름", {"lrc": "[00:01.00]雲\n[00:02.00]\n[00:03.00]海の向こう"}),
            ("줄이 더 있음", {"lrc": "[00:01.00]空\n[00:03.00]海の向こう\n[00:05.00]空", "trans": ("하늘", "바다 너머", "하늘")}),
            ("번역과 줄 수가 다름", {"trans": ("하늘", "바다 너머")}),
            ("번역이 비어 있음", {"trans": (None, None, None)}),
        ]:
            with self.subTest(name):
                cache.clear_all()
                self._save("다른 곡", "deepl", **saved)
                self.assertEqual(self._play(self._make(deepl="d")), (["deepl"], ["deepl", None, "deepl"], "deepl"))
        with self.subTest("다른 언어로 번역됨"):
            cache.clear_all()
            self._save("다른 이름", "deepl")
            self.assertEqual(self._play(self._make(deepl="d"), "en")[0], ["deepl"])

    def test_prefers_selected_service(self):
        """선택한 서비스의 번역을 먼저 쓰고, Google 번역뿐이면 보여 준 뒤 선택한 서비스로 바꿈"""
        self._save("구글", "google", trans=("G", None, "G"))
        translator = self._make(deepl="d")
        self.assertEqual(self._play(translator), (["deepl"], ["deepl", None, "deepl"], "deepl"))
        self.assertEqual([t for _, t in self.log[0][2]], ["G", None, "G"])
        cache.put_translation(TRACK, "ko", [], None)   # 번역이 없는 상태로 되돌림
        self._save("딥엘", "deepl", trans=("D", None, "D"))
        self._save("나중에 저장한 구글", "google", trans=("G", None, "G"))
        self.assertEqual(self._play(translator), ([], ["D", None, "D"], "deepl"))

    def test_replaces_only_google_translation(self):
        """이 곡의 번역이 있으면 Google 번역만 바꿈"""
        self._save("딥엘", "deepl", trans=("D", None, "D"))
        for provider, shown in [("google", "D"), ("claude", "옛"), (None, "옛")]:
            with self.subTest(provider):
                cache.put_translation(TRACK, "ko", [[None, "옛"], [None, None], [None, "옛"]], provider)
                self.assertEqual(self._play(self._make(deepl="d"))[:2], ([], [shown, None, shown]))

    def test_retranslating_asks_again(self):
        """사용자가 다시 번역을 누르면 다른 곡의 번역을 쓰지 않음"""
        self._save("딥엘", "deepl")
        translator = self._make(deepl="d")
        with mock.patch.object(translator_module, "run_in_background", lambda job: job()):
            translator.retranslate_async(TRACK, self.LINES, "ko")
        self.assertEqual(self.calls, ["deepl"])


class SkippingTest(TranslatorCase):
    """곡을 빨리 넘길 때"""

    def setUp(self):
        super().setUp()
        self.titles, self.release = [], threading.Event()
        self.addCleanup(self.release.set)

        def slow(request, _key):
            self.titles.append(request.title)
            self.release.wait(10)
            return ["번역"] * len(request.lines)
        translator_module.PROVIDERS["deepl"] = slow
        self.translator = self._make(deepl="d")

    def _shown(self, title) -> list:
        """해당 곡으로 화면에 보낸 번역"""
        return [e[2][0][1] for e in list(self.log) if e[:2] == ("ready", f"a::{title}")]

    def test_slow_translation_does_not_delay_next_song(self):
        self.translator.translate_async("a::첫 곡", ["空"], "ko")
        self.assertTrue(wait_until(lambda: self.titles == ["첫 곡"], 20))
        self.translator.translate_async("a::다음 곡", ["空"], "ko")
        # 첫 곡의 번역이 끝나지 않았는데도 다음 곡의 발음이 뜨고 번역이 시작됨
        self.assertTrue(wait_until(lambda: self.titles == ["첫 곡", "다음 곡"]))
        self.assertEqual(self._shown("다음 곡"), [None])
        self.release.set()
        self.assertTrue(wait_until(lambda: self._shown("다음 곡") == [None, "번역"]))
        # 이미 요청한 첫 곡의 번역은 버리지 않고 저장
        self.assertTrue(wait_until(lambda: cache.get_translation("a::첫 곡", "ko")))

    def test_replaced_lyrics_discard_old_translation(self):
        """번역을 기다리는 사이 같은 곡의 가사를 바꾸면, 이전 가사의 번역을 쓰거나 저장하지 않음"""
        new = ["さしすせそ", "たちつてと"]
        self.translator._latest_lyrics = ("a::곡", new)
        self.translator._translate_online(
            "a::곡", ["あいうえお", "かきくけこ"], [None, None], "ja", "ko", TranslationConfig(), ["deepl"])
        self.assertEqual(self._shown("곡"), [])
        self.assertIsNone(cache.get_translation("a::곡", "ko"))

    def test_skipped_songs_are_not_translated(self):
        """기다리는 사이 지나간 곡은 번역하지 않아 사용량을 아낌"""
        busy = threading.Event()
        self.addCleanup(busy.set)
        self.translator._pool.submit(busy.wait, 10)
        for i in range(4):
            self.translator.translate_async(f"a::곡{i}", ["空"], "ko")
        busy.set()
        self.assertTrue(wait_until(lambda: self._shown("곡3"), 20))
        self.release.set()
        self.assertTrue(wait_until(lambda: "번역" in self._shown("곡3")))
        self.assertEqual(self.titles, ["곡3"])
