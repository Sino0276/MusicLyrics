"""백업 — 고른 가사, 싱크, 내 테마를 내보내고 불러오기"""
import json
import unittest
from dataclasses import asdict
from unittest import mock

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QFileDialog, QPushButton

from src import backup
from src.config import AppConfig, SavedTheme, ThemeConfig
from src.i18n import tr
from src.lyrics import cache
from tests import TEMP
from tests.support import CacheCase, full_disk, unreadable_cache
from tests.test_app import AppCase

FILE = TEMP / "backup.json"
THEME = asdict(SavedTheme(ThemeConfig("#112233", "#445566", "#778899", 50), "Arial", "bold"))


def _fill(cfg: AppConfig):
    """백업할 것과 하지 않을 것을 저장"""
    cache.replace("a::고른 곡", "netease", "[00:01.00]고름", None, chosen=True)
    cache.put("a::맞춘 곡", "lrclib", "[00:01.00]맞춤", None)
    cache.put("a::그냥 곡", "lrclib", "[00:01.00]그냥", None)
    cfg.track_offsets.update({"a::맞춘 곡": -700, "a::지운 곡": 200})
    cfg.overlay.saved_themes["밤"] = THEME
    cfg.translation.deepl_api_key = "secret-key"


class BackupTest(CacheCase):
    def setUp(self):
        super().setUp()
        self.cfg = AppConfig()

    def _read(self, **data) -> backup.Backup:
        FILE.write_text(json.dumps({"app": "LyricsOverlay", "version": 1, **data}), encoding="utf-8")
        return backup.read(FILE)

    def test_moves_to_another_pc(self):
        _fill(self.cfg)
        content = backup.collect(self.cfg)
        self.assertEqual(content.counts(), dict(lyrics=1, offsets=2, themes=1))
        backup.write(FILE, content)
        self.assertNotIn("secret-key", FILE.read_text(encoding="utf-8"))
        cache.clear_all()
        new = AppConfig()
        self.assertEqual(backup.apply(backup.read(FILE), new), {"a::고른 곡", "a::맞춘 곡", "a::지운 곡"})
        self.assertEqual((new.track_offsets, new.overlay.saved_themes), (self.cfg.track_offsets, {"밤": THEME}))
        self.assertEqual({row["track_id"]: row["chosen"] for row in cache.list_all()},
                         {"a::고른 곡": True, "a::맞춘 곡": False})
        self.assertEqual(cache.get("a::맞춘 곡")["lrc_text"], "[00:01.00]맞춤")

    def test_loading_twice_changes_nothing(self):
        """같은 PC에서 다시 불러와도 번역과 값이 그대로"""
        _fill(self.cfg)
        cache.put_translation("a::고른 곡", "ko", [["", "번역"]], "claude")
        before = asdict(self.cfg)
        backup.apply(backup.collect(self.cfg), self.cfg)
        self.assertEqual(asdict(self.cfg), before)
        self.assertEqual(cache.get_translation("a::고른 곡", "ko"), [["", "번역"]])

    def test_conflicts(self):
        """고른 가사는 백업의 것으로 바꾸되, 자동으로 찾은 가사는 이 PC에서 정한 가사를 덮지 않음"""
        def _item(chosen):
            return dict(track_id="a::곡", source="lrclib", lrc_text="[00:01.00]백업", plain_text=None, chosen=chosen)

        for name, mine, theirs, offsets, expected in [
            ("고름 ← 고름", True, True, {"a::곡": 300}, ("[00:01.00]백업", True, 300)),
            ("자동 ← 고름", False, True, {}, ("[00:01.00]백업", True, None)),
            ("고름 ← 자동", True, False, {"a::곡": 300}, ("[00:01.00]내 것", True, 100)),
            ("자동 ← 자동", False, False, {"a::곡": 300}, ("[00:01.00]백업", False, 300)),
        ]:
            with self.subTest(name):
                cfg = AppConfig(track_offsets={"a::곡": 100})
                cache.replace("a::곡", "netease", "[00:01.00]내 것", None, chosen=mine)
                backup.apply(self._read(lyrics=[_item(theirs)], offsets=offsets), cfg)
                saved = cache.get("a::곡")
                self.assertEqual((saved["lrc_text"], saved["chosen"], cfg.track_offsets.get("a::곡")), expected)

    def test_bad_files(self):
        """다른 파일이나 깨진 파일은 거절하고, 잘못된 항목만 건너뜀"""
        for text in ("", "[]", "{}", '{"app": "other"}', "가사"):
            with self.subTest(text):
                FILE.write_text(text, encoding="utf-8")
                self.assertRaises(ValueError, backup.read, FILE)
        FILE.write_bytes(b"\xff\xfe\x00\x80")
        self.assertRaises(ValueError, backup.read, FILE)
        good = dict(track_id="a::곡", source="lrclib", lrc_text=None, plain_text="가사", chosen=1)
        content = self._read(
            lyrics=[good, 3, {}, {**good, "plain_text": None}, {**good, "lrc_text": 5}, {**good, "source": None}],
            offsets={"a::곡": 100, "b": "100", "c": True, "d": None},
            themes={"밤": THEME, "나쁨": {"theme": {"text": "red; }"}}, "숫자": 3})
        self.assertEqual(content.lyrics, [{**good, "chosen": False}])
        self.assertEqual(content.offsets, {"a::곡": 100})
        self.assertEqual(content.themes["밤"], THEME)
        self.assertNotIn("나쁨", content.themes)
        self.assertTrue(self._read(lyrics=5, offsets=[], themes=None).is_empty())

    def test_failed_write_keeps_the_old_file(self):
        FILE.write_text("이전", encoding="utf-8")
        with mock.patch.object(backup.os, "replace", side_effect=PermissionError):
            self.assertRaises(OSError, backup.write, FILE, backup.Backup())
        self.assertEqual(FILE.read_text(encoding="utf-8"), "이전")
        self.assertEqual(list(TEMP.glob("backup.json.tmp")), [])


class BackupCardTest(AppCase):
    def _press(self, action, path, accept=True) -> str:
        """버튼을 누르고 파일을 고른 것처럼 한 뒤의 안내"""
        card = self.window._page_settings._backup
        with mock.patch.object(QFileDialog, "getSaveFileName", return_value=(str(path), "")), \
                mock.patch.object(QFileDialog, "getOpenFileName", return_value=(str(path), "")), \
                mock.patch("src.ui.dialogs.confirm", return_value=accept) as self.confirm:
            next(b for b in card.findChildren(QPushButton) if b.text() == tr(action)).click()
        return card._note.text()

    def test_export_and_import(self):
        self.assertEqual(self._press("backup_export_button", FILE), tr("backup_empty"))
        _fill(self.config)
        items = f'{tr("backup_count_lyrics", n=1)}, {tr("backup_count_offsets", n=2)}, {tr("backup_count_themes", n=1)}'
        self.assertEqual(self._press("backup_export_button", FILE), tr("backup_exported", items=items))
        self.assertEqual(self._press("backup_export_button", TEMP / "없는 폴더" / "a.json"), tr("backup_export_failed"))
        # 다른 PC처럼 비운 뒤, 재생 중인 곡에도 바로 반영
        cache.clear_all()
        self.config.track_offsets.clear()
        self.config.overlay.saved_themes.clear()
        self.app._current_track_id = "a::맞춘 곡"
        self._press("backup_import_button", FILE, accept=False)
        self.assertEqual(cache.list_all(), [])
        self.assertEqual(self._press("backup_import_button", FILE), tr("backup_imported", items=items))
        self.assertEqual((self.app._sync.get_state(5).current, self.app._sync.get_offset()), ("맞춤", -700))
        self.assertIn("밤", self.window._page_themes._saved)
        self.assertTrue(self.app._save_timer.isActive())

    def test_storage_failure_is_shown(self):
        """가사를 읽거나 저장하지 못했는데 끝났다고 안내하지 않음"""
        _fill(self.config)
        self._press("backup_export_button", FILE)
        with unreadable_cache():
            self.assertEqual(self._press("backup_export_button", FILE), tr("lib_storage_failed"))
        cache.clear_all()
        with full_disk():
            self.assertEqual(self._press("backup_import_button", FILE), tr("backup_import_unsaved"))
        self.assertIn(tr("backup_imported", items="")[:3], self._press("backup_import_button", FILE))

    def test_result_is_visible_in_small_window(self):
        """창이 가장 작을 때 결과 안내가 화면 아래에 가려지던 문제"""
        self.window.resize(self.window.minimumSize())
        self.window._switch_page("settings")
        self.window.show()
        self.addCleanup(self.window.hide)
        QTest.qWait(20)
        note = self.window._page_settings._backup._note
        self.assertLess(note.visibleRegion().boundingRect().height(), note.height())
        self._press("backup_export_button", FILE)
        QTest.qWait(20)
        self.assertEqual(note.visibleRegion().boundingRect().height(), note.height())

    def test_import_wrong_file(self):
        FILE.write_text("{}", encoding="utf-8")
        self.assertEqual(self._press("backup_import_button", FILE), tr("backup_import_failed"))
        self.confirm.assert_not_called()


if __name__ == "__main__":
    unittest.main()
