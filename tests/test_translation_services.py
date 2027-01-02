"""번역 서비스별 요청 형식과 오류 구분 (네트워크 없음)"""
import json
import unittest
from dataclasses import replace
from importlib.util import find_spec
from types import SimpleNamespace
from unittest import mock

import requests

from src.lyrics.translators import claude, deepl, google
from src.lyrics.translators.base import AUTH, BUSY, LIMITED, NO_KEY, QUOTA, REFUSED, TranslationError, TranslationRequest


class ServiceCase(unittest.TestCase):
    def assert_error(self, kind, translate, *args):
        with self.assertRaises(TranslationError) as caught:
            translate(*args)
        self.assertEqual(caught.exception.kind, kind)


class DeepLTest(ServiceCase):
    REQUEST = TranslationRequest(["君の声", "love you", "空"] * 30, "ja", "ko", "곡", "가수")

    def setUp(self):
        self.sent, self.status = [], 200

        def post(url, json, timeout, headers):
            self.sent.append((url, json))
            return SimpleNamespace(
                status_code=self.status, ok=self.status < 400,
                json=lambda: {"translations": [{"text": "T:" + text} for text in json["text"]]})
        patcher = mock.patch.object(deepl.requests, "post", post)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_splits_by_language_and_keeps_order(self):
        self.assertEqual(deepl.translate(self.REQUEST, "abc:fx"), ["T:" + line for line in self.REQUEST.lines])
        self.assertEqual([(body["source_lang"], len(body["text"])) for _, body in self.sent],
                         [("JA", 50), ("JA", 10), ("EN", 30)])

    def test_server_depends_on_plan(self):
        self.assertTrue(deepl._endpoint("k:fx").startswith("https://api-free.deepl.com"))
        self.assertTrue(deepl._endpoint("k").startswith("https://api.deepl.com"))

    def test_errors(self):
        for status, kind in ((401, AUTH), (403, AUTH), (456, QUOTA), (429, BUSY), (503, BUSY)):
            with self.subTest(status):
                self.status = status
                self.assert_error(kind, deepl.translate, self.REQUEST, "k")
        self.assert_error(NO_KEY, deepl.translate, self.REQUEST, "")


@unittest.skipUnless(find_spec("anthropic") and find_spec("httpx2"), "anthropic 미설치")
class ClaudeTest(ServiceCase):
    """실제 SDK를 가짜 서버 응답에 연결"""
    REQUEST = TranslationRequest(["君の声", "love", "空"], "ja", "ko", "곡", "가수")

    def setUp(self):
        import anthropic
        import httpx2
        self.request = None

        def handler(request):
            self.request = request
            return httpx2.Response(self.status, json=self.body)
        real = anthropic.Anthropic
        patcher = mock.patch.object(anthropic, "Anthropic", lambda **kwargs: real(
            **kwargs, max_retries=0,
            http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler))))
        patcher.start()
        self.addCleanup(patcher.stop)

    def _respond(self, rows, stop_reason="end_turn"):
        self.status = 200
        self.body = {
            "id": "m", "type": "message", "role": "assistant", "model": "m",
            "stop_reason": stop_reason, "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1},
            "content": [{"type": "text", "text": json.dumps({"lines": [
                {"number": n, "translation": text} for n, text in rows]})}],
        }

    def test_places_lines_by_number(self):
        self._respond([(3, "하늘"), (1, "너의 목소리"), (2, "")])
        self.assertEqual(claude.translate(self.REQUEST, "k"), ["너의 목소리", None, "하늘"])
        sent = json.loads(self.request.content)
        self.assertEqual(sent["model"], claude.MODELS[claude.DEFAULT_MODEL])
        self.assertEqual(sent["fallbacks"], "default")
        self.assertIn("server-side-fallback", self.request.headers["anthropic-beta"])
        self.assertEqual(sent["output_config"]["format"]["type"], "json_schema")
        self.assertIn("1. 君の声", sent["messages"][0]["content"])
        self.assertIn("Korean", sent["system"])

    def test_selected_model(self):
        """고른 모델을 쓰고, 설정 파일에 모르는 이름이 있으면 기본 모델. Haiku는 대체 모델 기능을 지원하지 않음"""
        for name, model, falls_back in (("opus", "claude-opus-5-6", True), ("sonnet", "claude-sonnet-5-6", True),
                                        ("haiku", "claude-haiku-5-5", False), ("없는 모델", "claude-sonnet-5-6", True)):
            with self.subTest(name):
                self._respond([(1, "가"), (2, "나"), (3, "다")])
                self.assertEqual(claude.translate(replace(self.REQUEST, claude_model=name), "k"), ["가", "나", "다"])
                sent = json.loads(self.request.content)
                self.assertEqual((sent["model"], "fallbacks" in sent, "anthropic-beta" in self.request.headers),
                                 (model, falls_back, falls_back))

    def test_unusable_answers(self):
        for rows, stop_reason, kind in (([(1, "x")], "end_turn", BUSY), ([], "refusal", REFUSED),
                                        ([], "schema_enforcement_failed", BUSY)):
            with self.subTest(stop_reason):
                self._respond(rows, stop_reason)
                self.assert_error(kind, claude.translate, self.REQUEST, "k")

    def test_errors(self):
        for status, message, kind in ((401, "bad", AUTH), (403, "no", AUTH), (400, "Your credit balance is too low", QUOTA), (402, "billing", QUOTA),
                                      (400, "You have reached your specified API usage limits.", QUOTA),
                                      (400, "bad request", BUSY), (429, "slow down", BUSY),
                                      (529, "over", BUSY)):
            with self.subTest(status):
                self.status = status
                self.body = {"type": "error", "error": {"type": "x", "message": message}}
                self.assert_error(kind, claude.translate, self.REQUEST, "k")
        self.assert_error(NO_KEY, claude.translate, self.REQUEST, "")


@unittest.skipUnless(find_spec("deep_translator"), "deep-translator 미설치")
class GoogleTimeoutTest(unittest.TestCase):
    REQUEST = TranslationRequest(["a", "b"], "en", "ko")

    def test_every_request_has_timeout(self):
        """라이브러리는 시간 제한 없이 요청해, 서버가 답하지 않으면 번역이 끝나지 않았음"""
        with mock.patch("src.lyrics.translators.google.requests.get", side_effect=requests.Timeout) as get, \
                self.assertRaises(TranslationError) as raised:
            google.translate(self.REQUEST)
        self.assertEqual(raised.exception.kind, BUSY)
        self.assertEqual(get.call_args.kwargs["timeout"], google._TIMEOUT_SEC)
        self.assertIn("params", get.call_args.kwargs)   # 라이브러리가 넘긴 내용은 그대로 전달


@unittest.skipUnless(find_spec("deep_translator"), "deep-translator 미설치")
class GoogleTest(ServiceCase):
    REQUEST = TranslationRequest(["가" * 1000 + str(i) for i in range(10)], "ja", "ko")

    def setUp(self):
        self.requests, self.answer = 0, lambda text: "\n".join("G:" + line for line in text.split("\n"))
        test = self

        class Translator:
            def __init__(self, source, target):
                pass

            def translate(self, text):
                test.requests += 1
                return test.answer(text)
        patcher = mock.patch("deep_translator.GoogleTranslator", Translator)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_splits_long_lyrics(self):
        self.assertEqual(google.translate(self.REQUEST), ["G:" + line for line in self.REQUEST.lines])
        self.assertEqual(self.requests, 3)

    def test_retries_line_by_line_when_lines_are_merged(self):
        self.answer = lambda text: "합쳐짐" if "\n" in text else "G:" + text
        self.assertEqual(google.translate(TranslationRequest(["a", "b"], "en", "ko")), ["G:a", "G:b"])

    def test_gives_up_after_total_time(self):
        """줄마다 따로 요청하느라 너무 오래 걸리면 그만둠"""
        clock = iter(range(0, 10_000, 50))
        self.answer = lambda text: "합쳐짐" if "\n" in text else "G:" + text
        with mock.patch.object(google.time, "monotonic", lambda: next(clock)):
            self.assert_error(BUSY, google.translate, TranslationRequest(list("abcdefgh"), "en", "ko"))
        self.assertLess(self.requests, 4)

    def test_errors(self):
        from deep_translator.exceptions import TooManyRequests
        for error, kind in ((TooManyRequests(), LIMITED), (OSError(), BUSY)):
            with self.subTest(kind):
                self.answer = mock.Mock(side_effect=error)
                self.assert_error(kind, google.translate, self.REQUEST)


if __name__ == "__main__":
    unittest.main()
