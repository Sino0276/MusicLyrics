"""번역 조율 — 서비스 자동 전환, 저장, 곡을 빨리 넘길 때의 처리"""
import threading
from unittest import mock

from src.config import TranslationConfig
from src.lyrics import cache, translator as translator_module
from src.lyrics.translator import LyricsTranslator
from src.lyrics.translators import fallback_order
from src.lyrics.translators.base import AUTH, BUSY, NO_KEY, QUOTA, REFUSED, TranslationError
from tests.support import CacheCase, record, wait_until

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

    def test_missing_key_is_reported(self):
        self.failures = {"google": QUOTA}
        self.assertEqual(self._translate(self._make()), (["google"], [None, ("failed", NO_KEY)]))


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
