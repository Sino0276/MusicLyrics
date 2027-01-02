"""앱을 하나만 실행하기 — 잠금과 실행 중인 앱에 보내는 요청 (실제 앱과 다른 이름을 사용)"""
import subprocess
import sys
import unittest
import uuid
from pathlib import Path
from unittest import mock

from PySide6.QtTest import QTest

import main
from src import instance
from src.instance import InstanceServer, acquire_instance_lock
from tests.support import qt_app


def start(code: str) -> subprocess.Popen:
    """다른 프로세스에서 실행"""
    return subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)


class InstanceTest(unittest.TestCase):
    def setUp(self):
        qt_app()
        self.name = f"LyricsOverlayTest-{uuid.uuid4().hex}"

    def _start_holder(self) -> subprocess.Popen:
        """잠금을 얻은 채로 기다리는 앱"""
        holder = start("import time; from src.instance import acquire_instance_lock;"
                       f"print(acquire_instance_lock(name={self.name!r}), flush=True); time.sleep(30)")
        self.addCleanup(holder.stdout.close)
        self.addCleanup(holder.wait)
        self.addCleanup(holder.kill)
        self.assertEqual(holder.stdout.readline().strip(), "True")
        return holder

    def test_only_one_instance(self):
        """실행 중에는 얻지 못하고, 강제로 끝났어도 바로 다시 실행할 수 있음"""
        holder = self._start_holder()
        self.assertFalse(acquire_instance_lock(name=self.name))
        holder.kill()
        self.assertTrue(acquire_instance_lock(3000, self.name))

    def _ask(self, function: str) -> tuple[list, str]:
        """다른 프로세스가 요청을 보냈을 때 (실행된 동작, 요청한 쪽이 받은 결과)"""
        called = []
        server = InstanceServer(lambda: called.append("quit"), lambda: called.append("show"), self.name)
        asker = start(f"from src.instance import {function} as ask; print(ask({self.name!r}))")
        for _ in range(500):
            if asker.poll() is not None or "quit" in called:
                break
            QTest.qWait(20)
        server.deleteLater()   # 앱이 끝나면 연결이 닫힘
        server._server.close()
        QTest.qWait(50)
        return called, asker.communicate(timeout=15)[0].strip()

    def test_second_launch_opens_window(self):
        self.assertEqual(self._ask("show_running_instance"), (["show"], "True"))

    def test_quit_option_does_not_start(self):
        """설치 프로그램이 쓰는 --quit: 실행 중인 앱만 끝내고 결과를 종료 코드로 알림"""
        for done, code in ((True, 0), (False, 1)):
            with self.subTest(done), mock.patch.object(main, "QApplication"), mock.patch.object(main, "app_icon"), \
                    mock.patch.object(main, "_use_own_taskbar_icon"), mock.patch.object(main.log, "setup"), \
                    mock.patch.object(main, "quit_running_instance", return_value=done), \
                    mock.patch.object(main, "acquire_instance_lock") as lock, \
                    mock.patch.object(main.sys, "argv", ["LyricsOverlay.exe", "--quit"]):
                with self.assertRaises(SystemExit) as end:
                    main.main()
                self.assertEqual(end.exception.code, code)
                lock.assert_not_called()

    def test_restart_asks_to_quit(self):
        self.assertEqual(self._ask("quit_running_instance"), (["quit"], "True"))


class InstallerTest(unittest.TestCase):
    def test_same_lock_name(self):
        """설치 파일은 이 잠금으로 앱이 실행 중인지 확인함. 이름이 다르면 실행 중인 앱의 파일을 바꾸게 됨"""
        script = (Path(__file__).parent.parent / "packaging" / "installer.iss").read_text(encoding="utf-8-sig")
        self.assertIn(f"AppMutex = 'Local\\{instance._SERVER_NAME}';", script)


if __name__ == "__main__":
    unittest.main()
