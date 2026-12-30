"""여러 테스트가 함께 쓰는 도구"""
import time
import unittest

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from src.lyrics import cache


def qt_app() -> QApplication:
    """테스트 전체가 공유하는 Qt 앱"""
    return QApplication.instance() or QApplication([])


def record(log: list, name: str, signal) -> None:
    """시그널이 발생한 스레드에서 바로 (이름, *인자)를 기록"""
    signal.connect(lambda *args: log.append((name, *args)), Qt.DirectConnection)


def wait_until(condition, timeout: float = 5.0) -> bool:
    """조건이 참이 될 때까지 기다림. 시간 안에 참이 되지 않으면 False"""
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.01)
    return True


class CacheCase(unittest.TestCase):
    """테스트마다 빈 가사 캐시로 시작"""

    def setUp(self):
        qt_app()
        cache.clear_all()
