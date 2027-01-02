"""라이브러리 페이지 — 곡이 많아도 빠르고, 검색·스크롤·버튼이 맞는 곡에 동작"""
from unittest import mock

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QPushButton

from src.i18n import tr
from src.lyrics import cache
from src.ui.library import LibraryPage
from tests.support import CacheCase, full_disk, unreadable_cache


class LibraryTest(CacheCase):
    def setUp(self):
        super().setUp()
        self.ctrl = mock.Mock()
        self.ctrl.delete_cache_entry.side_effect = cache.delete
        self.ctrl.clear_saved_lyrics.side_effect = cache.clear_all
        self.page = LibraryPage(controller=self.ctrl)
        self.page.resize(760, 460)
        self.page.show()
        self.addCleanup(self.page.deleteLater)

    def _fill(self, count):
        """번호가 클수록 최근에 저장한 곡"""
        con = cache._get_con()
        con.executemany(
            "INSERT INTO lyrics (track_id, source, lrc_text, fetched_at) VALUES (?, 'lrclib', 'x', ?)",
            [(f"artist {i % 7}::song {i}", 1_700_000_000 + i) for i in range(count)])
        con.commit()
        self.page.refresh()

    def _titles(self):
        """화면 영역 안에 있는 줄의 제목 (위에서부터)"""
        QTest.qWait(1)
        rows = self.page._list
        shown = [rows.indexWidget(rows.model().index(r)) for r in sorted(rows._made)]
        area = rows.viewport().rect()
        return [w.findChildren(QLabel)[0].text() for w in shown if area.intersects(w.geometry())]

    def _row(self, title):
        for row in self.page._list._made:
            widget = self.page._list.indexWidget(self.page._list.model().index(row))
            if widget.findChildren(QLabel)[0].text() == title:
                return widget
        self.fail(f"{title} 줄이 없음")

    def _button(self, title, name):
        return next(b for b in self._row(title).findChildren(QPushButton) if b.accessibleName() == tr(name))

    def _tone(self, title):
        """제목 글자색의 역할"""
        return self._row(title).findChildren(QLabel)[0].property("tone")

    def test_storage_failure(self):
        """목록을 읽거나 지우지 못하면 보여 주던 목록을 두고 안내"""
        self._fill(3)
        with unreadable_cache():
            self.page.refresh()
        self.assertEqual((len(self.page._rows), self.page._lbl_message.text()), (3, tr("lib_storage_failed")))
        self.page.show_message("")
        with full_disk(), mock.patch("src.ui.dialogs.confirm", return_value=True):
            self.page._on_clear_all(3)
        self.assertEqual((len(self.page._rows), self.page._lbl_message.text()), (3, tr("lib_storage_failed")))

    def test_failure_message_is_cleared_after_success(self):
        """다시 시도해 성공하면 이전의 실패 안내를 지움"""
        for retry in (lambda: self.page._on_delete("가수::Song 0", False), self.page._on_refresh,
                      lambda: self.page._on_clear_all(3), lambda: self.page._on_clear_failed(3)):
            self._fill(3)
            self.page.show_message(tr("lib_storage_failed"))
            with mock.patch("src.ui.dialogs.confirm", return_value=True):
                retry()
            self.assertEqual(self.page._lbl_message.text(), "")
            cache.clear_all()

    def test_makes_only_visible_rows(self):
        """곡 수와 관계없이 보이는 만큼만 만들고, 지나간 줄은 지움"""
        self._fill(3000)
        bar = self.page._list.verticalScrollBar()
        for position in (0, bar.maximum() // 2, bar.maximum()):
            bar.setValue(position)
            self.assertLess(len(self.page._list._made), 25)
        self.assertEqual(self._titles()[-1], "Song 0")
        bar.setValue(0)
        self.assertEqual(self._titles()[0], "Song 2999")

    def test_fills_after_resize(self):
        self._fill(100)
        self.page.resize(760, 1500)
        self.assertGreater(len(self._titles()), 20)

    def test_search(self):
        self._fill(50)
        cache.put("아이유::밤편지", "lrclib", "x", None)
        cache.put("a_b::100%", "lrclib", "x", None)
        self.page.refresh()
        for text, titles in {
            "song 49": ["Song 49"], " SONG  49 ": ["Song 49"], "49 artist": ["Song 49"],
            "아이유 밤": ["밤편지"], "%": ["100%"], "_": ["100%"], "없는 곡": [],
        }.items():
            with self.subTest(text):
                self.page._search.setText(text)
                self.assertEqual(self._titles(), titles)
                self.assertEqual(self.page._lbl_count.text(), f"{len(titles)} / 52")
        self.page._search.clear()
        self.assertEqual(self.page._lbl_count.text(), tr("lib_count", n=52))

    def test_buttons_after_scroll(self):
        """스크롤한 뒤에도 버튼이 그 줄의 곡에 동작하고, 지운 뒤 보던 위치를 유지"""
        self._fill(300)
        bar = self.page._list.verticalScrollBar()
        bar.setValue(bar.maximum() // 2)
        before = self._titles()
        self._button(before[2], "lib_delete").click()
        self.ctrl.delete_cache_entry.assert_called_once()
        self.assertTrue(self.ctrl.delete_cache_entry.call_args.args[0].endswith(before[2].lower()))
        after = self._titles()
        self.assertEqual(after[:2], before[:2])
        self.assertNotIn(before[2], after)

    def test_current_track_is_highlighted_at_once(self):
        self._fill(5)
        self.assertEqual(self._tone("Song 4"), "text")
        self.page.set_current_track_id("artist 4::song 4")
        self.assertEqual((self._tone("Song 4"), self._tone("Song 3")), ("accent", "text"))
        self.page.set_current_track_id(None)
        self.assertEqual(self._tone("Song 4"), "text")

    def test_explains_empty_list(self):
        """저장된 곡이 없을 때와 검색 결과가 없을 때를 구분해 안내"""
        self.page.refresh()
        self.assertEqual((self.page._lbl_empty.isVisible(), self.page._lbl_empty.text()), (True, tr("lib_empty")))
        self._fill(3)
        self.assertFalse(self.page._lbl_empty.isVisible())
        self.page._search.setText("없는 곡")
        self.assertEqual((self.page._lbl_empty.isVisible(), self.page._lbl_empty.text()), (True, tr("lib_no_match")))
