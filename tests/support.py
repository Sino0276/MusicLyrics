"""여러 테스트가 함께 쓰는 도구"""
import itertools
import sqlite3
import time
import unittest
from contextlib import contextmanager
from unittest import mock

from PySide6.QtCore import Qt
from PySide6.QtGui import QAccessible
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractScrollArea, QAbstractSpinBox, QApplication, QWidget

from src.lyrics import cache
from src.lyrics.sources import lrclib, netease
from src.ui import fonts

SERVERS = [source.SERVER for source in (lrclib, netease)]


def qt_app() -> QApplication:
    """테스트 전체가 공유하는 Qt 앱"""
    app = QApplication.instance()
    if not app:
        app = QApplication([])
        fonts.install(app)
    return app


def record(log: list, name: str, signal) -> None:
    """시그널이 발생한 스레드에서 바로 (이름, *인자)를 기록"""
    signal.connect(lambda *args: log.append((name, *args)), Qt.DirectConnection)


def wake_servers() -> None:
    """거절당해 쉬는 서버에 다시 요청할 수 있게 함"""
    for server in SERVERS:
        server.wake()


def double_click(widget, pos):
    """실제 마우스처럼 한 번 누르고 이어서 두 번째를 누름 (QTest.mouseDClick은 두 번째만 보냄)"""
    QTest.mouseClick(widget, Qt.LeftButton, pos=pos)
    QTest.mouseDClick(widget, Qt.LeftButton, pos=pos)


def wait_until(condition, timeout: float = 5.0) -> bool:
    """조건이 참이 될 때까지 기다림. 시간 안에 참이 되지 않으면 False"""
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.01)
    return True


@contextmanager
def full_disk():
    """저장 파일을 읽을 수만 있고 쓸 수 없는 상태"""
    con = cache._get_con()
    con.execute("PRAGMA query_only = ON")
    try:
        yield
    finally:
        con.execute("PRAGMA query_only = OFF")


def unreadable_cache():
    """저장 파일을 읽지도 쓰지도 못하는 상태"""
    return mock.patch.object(cache, "_get_con", side_effect=sqlite3.OperationalError("unable to open database file"))


def locked_once():
    """다른 프로그램이 저장 파일을 잠깐 잠가 처음 한 번만 읽지 못하는 상태"""
    error = sqlite3.OperationalError("database is locked")
    return mock.patch.object(cache, "_get_con", side_effect=itertools.chain([error], itertools.repeat(cache._get_con())))


class CacheCase(unittest.TestCase):
    """테스트마다 빈 가사 캐시와, 거절당한 적 없는 서버로 시작"""

    def setUp(self):
        qt_app()
        cache.clear_all()
        cache._told_save_failure = False
        wake_servers()


def unnamed_controls(parent: QWidget) -> list[str]:
    """보이는 위젯 중 조작할 수 있는데 이름이 없는 것"""
    return [type(widget).__name__ for widget in parent.findChildren(QWidget)
            if widget.isVisibleTo(parent) and widget.focusPolicy() & Qt.TabFocus
            and not isinstance(widget, QAbstractScrollArea) and not isinstance(widget.parent(), QAbstractSpinBox)
            and not QAccessible.queryAccessibleInterface(widget).text(QAccessible.Name)]
