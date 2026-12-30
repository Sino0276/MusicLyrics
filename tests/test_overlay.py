"""오버레이 창 — 현재 줄 따라가기와 상태 표시"""
import unittest

from PySide6.QtTest import QTest

from src.config import OverlayConfig
from src.lyrics.lrc_parser import LrcLine
from src.sync.engine import LyricState
from src.ui.overlay import LyricsOverlay
from tests.support import qt_app


class OverlayTest(unittest.TestCase):
    def setUp(self):
        qt_app()
        self.overlay = LyricsOverlay(OverlayConfig(width=625, height=295, click_through=False))
        self.addCleanup(self.overlay.deleteLater)

    def _assert_current_line_visible(self):
        QTest.qWait(150)
        overlay = self.overlay
        line = overlay._containers[overlay._current_idx]
        top = line.y() - overlay._scroll.verticalScrollBar().value()
        self.assertGreaterEqual(top, 0)
        self.assertLessEqual(top + line.height(), overlay._scroll.viewport().height() + 2)

    def test_follows_current_line(self):
        overlay = self.overlay
        overlay.show()
        overlay.load_lyrics([LrcLine(i * 1000, f"가사 {i}") for i in range(50)])
        for name, change in {
            "곡 중간에 가사 로드": lambda: overlay.update_state(LyricState(line_index=30)),
            "다음 줄": lambda: overlay.update_state(LyricState(line_index=31)),
            "번역 도착": lambda: overlay.set_translations([("발음", "번역")] * 50),
            "번역 후 다음 줄": lambda: overlay.update_state(LyricState(line_index=32)),
            "글자 크기 변경": lambda: overlay.set_font_size(26),
        }.items():
            with self.subTest(name):
                change()
                self._assert_current_line_visible()

    def test_click_through_keeps_visibility(self):
        """숨긴 창은 클릭 투과를 바꿔도 나타나지 않고, 보이던 창은 계속 보임"""
        for visible in (False, True):
            self.overlay.setVisible(visible)
            for enabled in (True, False):
                with self.subTest(visible=visible, enabled=enabled):
                    self.overlay.set_click_through(enabled)
                    self.assertEqual(self.overlay.isVisible(), visible)

    def test_paused_mark(self):
        """일시정지 중에 곡이 바뀌어도 표시가 유지됨"""
        label = self.overlay._lbl_track
        self.overlay.set_track("곡", "가수")
        self.overlay.set_paused(True)
        self.overlay.set_paused(True)
        self.assertEqual(label.text(), "곡  ·  가수 ⏸")
        self.overlay.set_track("다음 곡", "")
        self.assertEqual(label.text(), "다음 곡 ⏸")
        self.overlay.set_idle()
        self.assertEqual(label.text(), "")
        self.overlay.set_track("곡", "가수")
        self.overlay.set_paused(False)
        self.assertEqual(label.text(), "곡  ·  가수")


if __name__ == "__main__":
    unittest.main()
