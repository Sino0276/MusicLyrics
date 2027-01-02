"""깨진 가사 저장 파일을 되살리기 — 모든 곡이 "가사 없음"이 되지 않아야 함"""
import os
import sqlite3
import threading
import time
import unittest
from contextlib import closing
from unittest import mock

from src.lyrics import cache, cache_file
from tests.support import CacheCase

SONGS = 200


class RepairTest(CacheCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(self._remove_files)
        self._remove_files()
        self.repaired = []
        patcher = mock.patch.object(cache, "on_repaired", self.repaired.append)
        patcher.start()
        self.addCleanup(patcher.stop)
        with cache._get_con() as con:   # 한 곡씩 저장하면 느리므로 한꺼번에 넣음
            con.executemany("INSERT INTO lyrics (track_id, source, lrc_text, fetched_at) VALUES (?, 'lrclib', ?, 1)",
                            [(f"가수::곡 {i}", f"[00:01.00]가사 {i} " + "라" * 300) for i in range(SONGS)])
            con.executemany("INSERT INTO translations VALUES (?, 'ko', ?, 1, 'deepl')",
                            [(f"가수::곡 {i}", f'[["", "번역 {i}"]]') for i in range(SONGS)])
        cache.replace("가수::고른 곡", "netease", "[00:01.00]고른 가사", None, chosen=True)

    @staticmethod
    def _close():
        if cache._con:
            cache._con.close()
            cache._con = None

    def _remove_files(self):
        self._close()
        for path in cache.CACHE_PATH.parent.glob("cache*"):
            path.unlink()

    def _back_up(self):
        """앱을 다시 켜 사본을 만듦"""
        self._close()
        cache_file.backup_path(cache.CACHE_PATH).unlink(missing_ok=True)
        cache.list_all()
        self._close()

    @staticmethod
    def _damage(start: float, end: float):
        """파일의 일부를 엉뚱한 내용으로 바꿈 (0~1)"""
        data = bytearray(cache.CACHE_PATH.read_bytes())
        a, b = int(len(data) * start), int(len(data) * end)
        data[a:b] = os.urandom(b - a)
        cache.CACHE_PATH.write_bytes(data)

    def _songs(self) -> int:
        return len(cache.list_all())

    def test_restores_from_backup(self):
        """어디가 깨져도 사본으로 모두 되살리고, 고른 가사 표시와 번역도 유지"""
        for name, damage in [
            ("앞부분", lambda: self._damage(0, 0.1)), ("가운데", lambda: self._damage(0.4, 0.6)),
            ("전체", lambda: self._damage(0, 1)), ("반만 남음", lambda: os.truncate(
                cache.CACHE_PATH, cache.CACHE_PATH.stat().st_size // 2 // 4096 * 4096)),
            ("내용이 사라짐", lambda: cache.CACHE_PATH.write_bytes(b"")),
        ]:
            with self.subTest(name):
                self._back_up()
                self.repaired.clear()
                damage()
                self.assertEqual(self._songs(), SONGS + 1)
                self.assertEqual(self.repaired, [SONGS + 1])
                self.assertTrue(cache.get("가수::고른 곡")["chosen"])
                self.assertEqual(cache.get_translation("가수::곡 7", "ko"), [["", "번역 7"]])
                self.assertEqual(cache.translation_provider("가수::곡 7", "ko"), "deepl")
                self._close()
                self.assertEqual(self._songs(), SONGS + 1)   # 되살린 파일은 다시 열어도 온전함
                self.assertEqual(len(self.repaired), 1)

    def test_newer_songs_survive(self):
        """사본보다 나중에 저장한 가사는 깨진 파일에서 읽고, 바뀐 가사에 옛 번역을 붙이지 않음"""
        self._back_up()
        cache.put("가수::새 곡", "lrclib", "[00:01.00]새 가사", None)
        cache.replace("가수::곡 199", "netease", "[00:01.00]바뀐 가사", None)
        self._close()
        self._damage(0.3, 0.32)
        self.assertEqual(self._songs(), SONGS + 2)
        self.assertEqual(cache.get("가수::새 곡")["lrc_text"], "[00:01.00]새 가사")
        self.assertEqual(cache.get("가수::곡 199")["lrc_text"], "[00:01.00]바뀐 가사")
        self.assertIsNone(cache.get_translation("가수::곡 199", "ko"))

    def test_without_backup(self):
        """사본이 없으면 읽을 수 있는 만큼 되살리고, 하나도 읽을 수 없어도 계속 쓸 수 있음"""
        self._close()
        cache_file.backup_path(cache.CACHE_PATH).unlink(missing_ok=True)
        self._damage(0.45, 0.5)
        self.assertGreater(self._songs(), SONGS // 2)
        self._close()
        for path in cache.CACHE_PATH.parent.glob("cache.backup*"):
            path.unlink()
        self._damage(0, 1)
        self.assertEqual(self._songs(), 0)
        cache.put("가수::곡", "lrclib", "[00:01.00]가사", None)
        self.assertEqual(self._songs(), 1)

    def test_damaged_while_running(self):
        """쓰는 도중에 깨진 것을 알아도 되살린 뒤 하던 일을 마침. 깨진 파일은 따로 보관"""
        self._back_up()
        cache.list_all()
        cache._con.execute("PRAGMA cache_size = 0")   # 메모리에 읽어 둔 내용 대신 파일을 읽게 함
        cache._con.execute("PRAGMA shrink_memory")
        self._damage(0.01, 1)
        cache.put("가수::새 곡", "lrclib", "[00:01.00]새 가사", None)
        self.assertEqual((self._songs(), len(self.repaired)), (SONGS + 2, 1))
        self.assertTrue(cache.CACHE_PATH.with_suffix(".broken.db").exists())

    def test_other_errors_do_not_replace_the_file(self):
        """잠겨 있거나 디스크가 가득 찬 것은 파일을 바꿀 이유가 아님"""
        self._close()
        with mock.patch.object(cache_file, "open_file", side_effect=sqlite3.OperationalError("locked")):
            self.assertRaises(sqlite3.OperationalError, cache.list_all)
        self.assertEqual((self._songs(), self.repaired), (SONGS + 1, []))

    def test_full_disk_while_repairing(self):
        """되살리는 도중 디스크가 가득 차면 깨진 파일과 사본을 그대로 두고, 다음에 다시 시도"""
        for name, failing in [("내용을 넣는 중", "_insert_rows"), ("파일을 바꾸는 중", "os.replace")]:
            with self.subTest(name):
                self._back_up()
                self._damage(0, 0.1)
                backup = cache_file.backup_path(cache.CACHE_PATH)
                os.utime(backup, (1, 1))   # 하루가 지난 사본
                before = cache.CACHE_PATH.read_bytes()
                error = sqlite3.OperationalError("database or disk is full")
                real = os.replace

                def replace(source, target):
                    if str(source).endswith(".repair.db"):
                        raise OSError
                    real(source, target)
                target = (mock.patch.object(cache_file, "_insert_rows", side_effect=error) if failing == "_insert_rows"
                          else mock.patch.object(cache_file.os, "replace", replace))
                self.repaired.clear()
                with target:
                    for _ in range(2):
                        self.assertIsNone(cache.get("가수::고른 곡"))
                self.assertEqual((cache.CACHE_PATH.read_bytes() == before, self.repaired), (True, []))
                self.assertEqual(self._songs(), SONGS + 1)
                self.assertTrue(cache.get("가수::고른 곡")["chosen"])
                self.assertEqual(self.repaired, [SONGS + 1])

    def test_empty_file_does_not_replace_backup(self):
        """내용이 사라진 파일로 하루 지난 사본을 덮지 않음"""
        self._back_up()
        backup = cache_file.backup_path(cache.CACHE_PATH)
        os.utime(backup, (1, 1))
        cache.CACHE_PATH.unlink()
        self.assertEqual(self._songs(), 0)
        with closing(sqlite3.connect(str(backup))) as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM lyrics").fetchone()[0], SONGS + 1)

    def test_daily_backup(self):
        """하루에 한 번만 만들고, 만들지 못해도 앱은 동작하며, 모두 지우면 사본도 지움"""
        self._back_up()
        path = cache_file.backup_path(cache.CACHE_PATH)
        made = path.stat().st_mtime_ns
        self._songs()
        self.assertEqual(path.stat().st_mtime_ns, made)
        self._close()
        os.utime(path, (time.time() - 90000,) * 2)
        with mock.patch.object(cache_file.os, "replace", side_effect=PermissionError):
            self.assertEqual(self._songs(), SONGS + 1)
        self._close()
        self._songs()
        self.assertGreater(path.stat().st_mtime_ns, made)
        cache.clear_all()
        self.assertFalse(path.exists())

    def test_threads_repair_once(self):
        self._back_up()
        self._damage(0, 1)
        threads = [threading.Thread(target=self._songs) for _ in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        self.assertEqual((len(self.repaired), self._songs()), (1, SONGS + 1))


if __name__ == "__main__":
    unittest.main()
