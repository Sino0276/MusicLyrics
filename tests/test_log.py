"""오류 기록 파일과 프로세스 종료"""
import logging
import re
import subprocess
import sys
import threading
import unittest
from unittest import mock

import requests
from PySide6.QtCore import QTimer

import main
from src import log
from src.config import TranslationConfig
from src.lyrics.availability import handle_failure
from src.lyrics.translator import LyricsTranslator
from src.lyrics.translators import google
from src.lyrics.translators.base import TranslationError
from src.version import VERSION
from tests.support import CacheCase, qt_app

SECRET = "비밀-key-123"


class LogTest(CacheCase):
    def setUp(self):
        super().setUp()
        qt_app()
        log.LOG_PATH.unlink(missing_ok=True)
        logger = logging.getLogger("src")
        before, hooks = list(logger.handlers), (sys.excepthook, threading.excepthook)
        log.setup()

        def restore():
            for handler in set(logger.handlers) - set(before):
                logger.removeHandler(handler)
                handler.close()
            sys.excepthook, threading.excepthook = hooks
        self.addCleanup(restore)
        # 처리되지 않은 오류를 테스트 화면에 출력하지 않음
        patcher = mock.patch.object(sys, "__excepthook__")
        patcher.start()
        self.addCleanup(patcher.stop)

    def _text(self) -> str:
        return log.LOG_PATH.read_text(encoding="utf-8")

    def test_unhandled_errors(self):
        """Qt 슬롯과 스레드에서 난 오류의 종류와 위치를 남기고, 문구는 남기지 않음"""
        app = qt_app()

        def fail_in_slot():
            raise ValueError(SECRET)

        def fail_in_thread():
            raise KeyError(SECRET)
        QTimer.singleShot(0, fail_in_slot)
        QTimer.singleShot(30, app.quit)
        app.exec()   # 앱과 같은 방식으로 실행
        thread = threading.Thread(target=fail_in_thread)
        thread.start()
        thread.join()
        text = self._text()
        for expected in ("ValueError", "fail_in_slot", "KeyError", "fail_in_thread", "test_log.py"):
            self.assertIn(expected, text)
        self.assertNotIn(SECRET, text)

    def test_repeated_error_is_written_once(self):
        logger = logging.getLogger("src.test")
        for number in (1, 1, 1, 2):
            logger.warning("오류 %s", number)
        self.assertEqual(len(self._text().splitlines()), 2)

    def test_same_kind_of_error_in_other_place_is_written(self):
        """처리되지 않은 오류는 종류가 같아도 난 자리가 다르면 모두 남김"""
        def fail():
            raise ValueError

        def first():
            fail()

        def second():
            fail()
        for job in (first, second, first):
            try:
                job()
            except ValueError as e:
                sys.excepthook(type(e), e, e.__traceback__)
        text = self._text()
        self.assertEqual((text.count("in first"), text.count("in second")), (1, 1))

    def test_start_shows_versions(self):
        """친구의 기록만 보고도 어떤 앱과 Windows인지 알 수 있게 함"""
        self.assertRegex(main._environment(), rf"^{re.escape(VERSION)} \(source\), Windows \d+\.\d+\.\d+, Python 3\.\d+\.\d+$")

    def test_file_size_is_limited(self):
        logger = logging.getLogger("src.test")
        for number in range(4000):
            logger.warning("%s %s", number, "가" * 100)
        size = sum(path.stat().st_size for path in log.LOG_PATH.parent.glob("app.log*"))
        self.assertLess(size, 2 * log._MAX_BYTES + 1000)

    def test_source_failure_hides_key(self):
        """잘못된 키는 예외 문구에 그대로 들어 있음"""
        error = requests.exceptions.InvalidHeader(f"Invalid header value: 'Bearer {SECRET}'")
        handle_failure(logging.getLogger("src.test"), "가사 검색", error)
        self.assertIn("가사 검색 실패: InvalidHeader", self._text())
        self.assertNotIn(SECRET, self._text())

    def test_translation_failure_hides_lyrics(self):
        translator = LyricsTranslator(TranslationConfig("google"))
        self.addCleanup(translator.shutdown)
        error = RuntimeError(f"/m?q={SECRET}")
        with mock.patch("deep_translator.GoogleTranslator.translate", side_effect=error):
            with self.assertRaises(TranslationError):
                translator._translate("a::곡", [SECRET], "ja", "ko", TranslationConfig("google"), ["google"])
        self.assertIn("google 번역 실패: busy, RuntimeError", self._text())
        self.assertNotIn(SECRET, self._text())

    def test_unwritable_folder_does_not_stop_app(self):
        with mock.patch.object(log, "RotatingFileHandler", side_effect=PermissionError):
            log.setup()


class ExitTest(unittest.TestCase):
    def test_exit_process(self):
        """실행 중인 스레드가 있어도 바로, 지정한 코드로 끝남"""
        code = ("import threading, time; from src.instance import exit_process;"
                "threading.Thread(target=time.sleep, args=(60,)).start(); exit_process(7)")
        self.assertEqual(subprocess.run([sys.executable, "-c", code], timeout=30).returncode, 7)


if __name__ == "__main__":
    unittest.main()
