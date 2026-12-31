"""새 버전 확인과 업데이트. 깃허브 대신 정해 둔 응답을 쓰고, 설치 파일은 실행하지 않음"""
import hashlib
import tomllib
import unittest
from pathlib import Path
from unittest import mock

import requests
from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QSystemTrayIcon

from src import updater
from src.config import AppConfig
from src.i18n import tr
from src.updater import Updater, parse_version, read_release
from src.version import VERSION
from tests import TEMP
from tests.support import qt_app, wait_until
from tests.test_app import AppCase

SETUP = b"setup" * 200_000
PAGES = "https://github.com/Sino0276/MusicLyrics/releases/"


def release_data(version="99.0.0", content=SETUP, **changes) -> dict:
    """깃허브의 응답. changes는 설치 파일 항목에서 바꿀 값"""
    asset = {"name": f"LyricsOverlay-{version}-setup.exe", "size": len(content),
             "digest": f"sha256:{hashlib.sha256(content).hexdigest()}",
             "browser_download_url": f"{PAGES}download/v{version}/LyricsOverlay-{version}-setup.exe", **changes}
    return {"tag_name": f"v{version}", "html_url": f"{PAGES}tag/v{version}",
            "assets": [{"name": f"LyricsOverlay-{version}-windows.zip"}, asset]}


class ReleaseTest(unittest.TestCase):
    def test_version_matches_project(self):
        """배포할 때 두 곳의 버전을 함께 올렸는지"""
        project = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))["project"]
        self.assertEqual(project["version"], VERSION)

    def test_compare_versions(self):
        ordered = ["0.1", "0.1.1", "0.1.2", "v0.1.10", "0.2.0", "1.0"]
        self.assertEqual(sorted(ordered, key=parse_version), ordered)
        self.assertEqual(parse_version("v0.2"), parse_version("0.2.0"))
        for text in ("", "v", "1.0-beta", "1..2", "최신", "1.0\n"):
            with self.subTest(text):
                self.assertRaises(ValueError, parse_version, text)

    def test_untrusted_setup_is_not_used(self):
        """확인값이 없거나 다른 곳에 있는 설치 파일은 받지 않고 페이지만 알려 줌"""
        self.assertEqual(read_release(release_data()).size, len(SETUP))
        for change in ({"digest": None}, {"digest": "md5:1"}, {"name": "other.exe"}, {"size": 0},
                       {"size": 2 ** 40}, {"browser_download_url": "https://example.com/setup.exe"},
                       {"browser_download_url": "http://github.com/Sino0276/MusicLyrics/releases/download/a.exe"}):
            with self.subTest(change):
                self.assertEqual(read_release(release_data(**change)).setup_url, "")

    def test_unknown_response(self):
        good = release_data()
        for data in ([], {}, {**good, "tag_name": None}, {**good, "tag_name": "nightly"}, {**good, "assets": None},
                     {**good, "html_url": "https://example.com/"}):
            with self.subTest(data):
                self.assertRaises(ValueError, read_release, data)

    def test_install_kind(self):
        folder = TEMP / "installed"
        folder.mkdir(exist_ok=True)
        self.assertEqual(updater.install_kind(), updater.SOURCE)
        with mock.patch.object(updater.sys, "frozen", True, create=True), \
                mock.patch.object(updater.sys, "executable", str(folder / "LyricsOverlay.exe")):
            self.assertEqual(updater.install_kind(), updater.PORTABLE)
            (folder / "unins000.exe").touch()
            self.assertEqual(updater.install_kind(), updater.INSTALLED)


class _Server:
    """깃허브를 대신해 답함"""

    def __init__(self, data=None, content=SETUP, error=None):
        self.data, self.content, self.error, self.asked = data or release_data(), content, error, []

    def get(self, url, **_kwargs):
        self.asked.append(url)
        if self.error:
            raise self.error
        response = mock.MagicMock()
        response.__enter__.return_value = response
        response.json.return_value = self.data
        response.iter_content = lambda size: (self.content[i:i + size] for i in range(0, len(self.content), size))
        return response


class UpdaterCase(unittest.TestCase):
    def setUp(self):
        qt_app()
        self.server = _Server()
        for target, name, value in ((updater.requests, "get", lambda *args, **kw: self.server.get(*args, **kw)),
                                    (updater, "install_kind", lambda: updater.INSTALLED)):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.cfg = AppConfig()
        self.updater = self._make()

    def _make(self) -> Updater:
        made = Updater(self.cfg)
        self.found, self.failed = mock.Mock(), mock.Mock()
        made.found.connect(self.found)
        made.failed.connect(self.failed)
        return made

    def _wait(self, state: str, target: Updater | None = None):
        """다른 스레드의 결과가 반영될 때까지 기다림"""
        target = target or self.updater

        def _arrived():
            QCoreApplication.processEvents()
            return target.state == state
        self.assertTrue(wait_until(_arrived), target.state)


class CheckTest(UpdaterCase):
    def test_finds_new_version(self):
        self.updater.check()
        self.assertEqual(self.updater.state, updater.CHECKING)
        self.updater.check()   # 확인하는 동안에는 다시 요청하지 않음
        self._wait(updater.AVAILABLE)
        self.assertEqual((self.updater.release.version, len(self.server.asked)), ("99.0.0", 1))
        self.found.assert_not_called()   # 직접 확인했으면 화면에 보이므로 알리지 않음

    def test_same_or_older_version(self):
        for version in (VERSION, "0.0.1"):
            with self.subTest(version):
                self.server.data = release_data(version)
                self.updater.check()
                self._wait(updater.LATEST)
                self.assertIsNone(self.updater.release)

    def test_failure_keeps_found_version(self):
        self.server.error = requests.ConnectionError()
        self.updater.check()
        self._wait(updater.CHECK_FAILED)
        self.server.error = None
        self.updater.check()
        self._wait(updater.AVAILABLE)
        self.server.data = {"message": "rate limit"}
        self.updater.check()
        self._wait(updater.AVAILABLE)
        self.assertEqual(self.updater.release.version, "99.0.0")

    def test_once_a_day(self):
        """하루에 한 번만 스스로 확인하고, 실패했으면 다음 시간에 다시 확인"""
        now = 1000.0
        with mock.patch.object(updater.time, "monotonic", lambda: now):
            self.server.error = requests.ConnectionError()
            self.updater._tick()
            self._wait(updater.CHECK_FAILED)
            self.server.error = None
            self.updater._tick()
            self._wait(updater.AVAILABLE)
            self.found.assert_called_once_with("99.0.0")
            now += 23 * 3600
            self.updater._tick()
            self.assertEqual(len(self.server.asked), 2)
            now += 3600
            self.cfg.check_updates = False
            self.updater._tick()
            self.assertEqual(len(self.server.asked), 2)
            self.cfg.check_updates = True
            self.updater._tick()
            self.assertEqual(self.updater.state, updater.CHECKING)
        self._wait(updater.AVAILABLE)

    def test_source_never_checks(self):
        with mock.patch.object(updater, "install_kind", lambda: updater.SOURCE):
            source = Updater(self.cfg)
        source.start()
        self.assertFalse(source._timer.isActive())
        self.updater.start()
        self.assertTrue(self.updater._timer.isActive())
        self.updater._timer.stop()


class InstallTest(UpdaterCase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(updater, "_run_setup", side_effect=self._run)
        self.run_setup = patcher.start()
        self.addCleanup(patcher.stop)
        self.written, self.process = None, mock.Mock()
        self.updater.check()
        self._wait(updater.AVAILABLE)

    def _run(self, setup):
        """설치 파일을 실행하는 대신 받은 내용을 기록"""
        self.written = setup.read_bytes()
        return self.process

    def test_downloads_and_runs(self):
        shown = []
        self.updater.changed.connect(lambda: shown.append(self.updater.progress))
        ended = updater.threading.Event()
        self.process.wait.side_effect = lambda: ended.wait(5) and 7
        self.updater.install()
        self._wait(updater.INSTALLING)
        self.assertEqual(self.written, SETUP)
        self.assertEqual((shown, shown[-1]), (sorted(shown), 100))
        self.failed.assert_not_called()
        ended.set()   # 설치 파일이 앱을 끝내지 못하고 끝남
        self._wait(updater.UPDATE_FAILED)
        self.failed.assert_called_once()

    def test_wrong_file_is_not_run(self):
        """바뀐 파일, 받다가 끊긴 파일, 더 큰 파일은 실행하지 않고 지움. 다시 시도할 수 있음"""
        for name, content in (("바뀜", b"x" * len(SETUP)), ("끊김", SETUP[:-1]), ("더 큼", SETUP + b"x")):
            with self.subTest(name):
                self.server.content = content
                self.updater.install()
                self._wait(updater.UPDATE_FAILED)
                self.run_setup.assert_not_called()
                self.assertFalse(updater._download_folder().exists())
        self.server.content = SETUP
        self.updater.install()
        self.assertTrue(wait_until(lambda: self.written == SETUP))

    def test_failures(self):
        """연결이 끊기거나 백신이 실행을 막음"""
        self.server.error = requests.ConnectionError()
        self.updater.install()
        self._wait(updater.UPDATE_FAILED)
        self.server.error = None
        self.run_setup.side_effect = PermissionError()
        self.updater.install()
        self.assertEqual(self.updater.state, updater.DOWNLOADING)
        self._wait(updater.UPDATE_FAILED)
        self.assertEqual(self.failed.call_count, 2)

    def test_portable_cannot_install(self):
        self.updater.kind = updater.PORTABLE
        self.updater.install()
        self.assertEqual(self.updater.state, updater.AVAILABLE)


class UpdateInAppTest(AppCase):
    OPEN_WINDOW = False

    def setUp(self):
        patcher = mock.patch.object(updater, "install_kind", lambda: updater.INSTALLED)
        patcher.start()
        self.addCleanup(patcher.stop)
        super().setUp()
        self.updater = self.app.updater
        self.updater.install = mock.Mock()
        self.updater.check = mock.Mock()

    def _find(self, automatic=True, version="99.0.0", **changes):
        self.updater._on_checked(read_release(release_data(version, **changes)), automatic)

    def _tray_update(self):
        self.app._tray._refresh()
        return self.app._tray._act_update

    def test_notifies_once_per_version(self):
        self._find()
        self._find()
        self.assertEqual([call.args[0] for call in self.notify.call_args_list], [tr("update_found", version="99.0.0")])
        self._find(version="99.0.1")
        self.assertEqual((self.notify.call_count, self.config.update_notified), (2, "99.0.1"))
        self.assertFalse(self.app._history.can_undo())
        self.notify.call_args.args[1]()   # 알림을 누름
        window = self.app._main_window.window()
        self.addCleanup(window.hide)
        self.assertIs(window._stack.currentWidget(), window._page_settings)
        self.assertEqual(window._page_settings.category(), "general")

    def test_tray(self):
        """새 버전이 있을 때만 항목을 보이고, 관리 창이 닫혀 있어도 결과를 알 수 있음"""
        self.assertFalse(self._tray_update().isVisible())
        self._find(automatic=False)
        self.assertEqual((self._tray_update().isVisible(), self._tray_update().text()),
                         (True, tr("tray_update", version="99.0.0")))
        self._tray_update().trigger()
        self.updater.install.assert_called_once()
        self.assertEqual(self.notify.call_args.args[0], tr("update_started"))
        self.updater._set(updater.DOWNLOADING)
        self.assertFalse(self._tray_update().isEnabled())
        self.updater._on_stopped()
        self.assertEqual(self.notify.call_args.args[0], tr("update_state_update_failed"))
        self.assertTrue(self._tray_update().isEnabled())

    def test_tray_message_click(self):
        """마지막 알림에 정한 일만 실행"""
        tray, action = self.app._tray, mock.Mock()
        with mock.patch.object(tray, "showMessage") as show:
            type(tray).notify(tray, "새 버전", action, is_problem=False)
            tray.messageClicked.emit()
            action.assert_called_once()
            self.assertEqual(show.call_args.args[2], QSystemTrayIcon.Information)
            type(tray).notify(tray, "다른 알림")
            tray.messageClicked.emit()
            action.assert_called_once()

    def test_card(self):
        page = self.app._main_window.window()._page_settings
        card = page._update
        self.assertEqual((card._button.text(), card._page.isHidden()), (tr("update_check"), True))
        card._button.click()
        self.updater.check.assert_called_once()
        self._find(automatic=False)
        self.assertEqual((card._button.text(), card._page.isHidden()), (tr("update_now"), False))
        self.assertEqual(card._button.accessibleName(), tr("update_now"))
        card._button.click()
        self.updater.install.assert_called_once()
        self.updater._set(updater.DOWNLOADING)
        self.updater._on_progressed(42)
        self.assertFalse(card._button.isEnabled())
        self.assertEqual(card._note.text(), tr("update_state_downloading", version="99.0.0", percent=42))
        self.updater._on_stopped()
        self.assertTrue(card._button.isEnabled())
        card._toggle.click()
        self.assertFalse(self.config.check_updates)
        self.assertTrue(self.app._history.can_undo())

    def test_opens_page_when_it_cannot_install(self):
        """zip으로 받은 앱이거나 믿을 수 있는 설치 파일이 없으면 배포 페이지를 엶"""
        card = self.app._main_window.window()._page_settings._update
        for kind, changes in ((updater.PORTABLE, {}), (updater.INSTALLED, {"digest": None})):
            with self.subTest(kind), mock.patch("src.app.QDesktopServices.openUrl") as opened:
                self.updater.kind = kind
                self._find(automatic=False, **changes)
                self.assertEqual((card._button.text(), card._page.isHidden()), (tr("update_open_page"), True))
                card._button.click()
                self.assertEqual(opened.call_args.args[0].toString(), f"{PAGES}tag/v99.0.0")
        self.updater.install.assert_not_called()

    def test_all_states_have_text(self):
        for state in (updater.IDLE, updater.CHECKING, updater.LATEST, updater.CHECK_FAILED, updater.AVAILABLE,
                      updater.DOWNLOADING, updater.INSTALLING, updater.UPDATE_FAILED):
            key = f"update_state_{state}"
            self.assertNotEqual(tr(key), key)


if __name__ == "__main__":
    unittest.main()
