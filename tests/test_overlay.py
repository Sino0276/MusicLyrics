"""오버레이 창 — 현재 줄 따라가기와 상태 표시"""
import unittest
from unittest import mock

from PySide6.QtCore import QRect
from PySide6.QtTest import QTest

from src.config import OverlayConfig
from src.lyrics.lrc_parser import LrcLine
from src.sync.engine import LyricState
from src.ui import overlay as overlay_module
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

    def test_notice_survives_loading_lyrics(self):
        """가사를 바꿨다는 안내가 새 가사를 띄우자마자 지워지지 않음"""
        label = self.overlay._lbl_offset
        self.overlay.set_track("곡", "가수")
        self.overlay.flash_message("안내", 50)
        self.overlay.load_lyrics([LrcLine(0, "가사")])
        self.overlay.set_offset(500)
        self.assertEqual(label.text(), "안내")
        QTest.qWait(150)
        self.assertIn("+0.5", label.text())
        self.overlay.flash_message("안내")
        self.overlay.set_track("다음 곡", "가수")   # 이전 곡의 안내는 남기지 않음
        self.assertTrue(label.isHidden())

    def test_plain_lyrics_scroll_with_song(self):
        """싱크 없는 가사는 처음에서 끝까지 진행률만큼 내려가고, 직접 스크롤하면 멈춤"""
        overlay, bar = self.overlay, self.overlay._scroll.verticalScrollBar()
        overlay.show()
        overlay.load_plain_lyrics([f"가사 {i}" for i in range(50)])
        QTest.qWait(100)
        for progress in (0.0, 0.5, 1.0):
            overlay.update_state(LyricState(is_synced=False, progress=progress))
            self.assertEqual(bar.value(), round(progress * bar.maximum()))
        overlay.update_state(LyricState(is_synced=False, progress=0.5))
        overlay.set_translations([("발음", "번역")] * 50)   # 높이가 바뀌어도 위치 유지
        QTest.qWait(150)
        self.assertEqual(bar.value(), round(0.5 * bar.maximum()))
        overlay._enter_scroll_mode()
        bar.setValue(3)
        overlay.update_state(LyricState(is_synced=False, progress=0.6))
        self.assertEqual(bar.value(), 3)
        overlay._restore_tracking()
        self.assertEqual(bar.value(), round(0.6 * bar.maximum()))
        overlay.load_lyrics([LrcLine(i * 1000, f"가사 {i}") for i in range(50)])   # 이전 진행률을 쓰지 않음
        QTest.qWait(100)
        self.assertEqual(bar.value(), 0)

    def test_move_to_other_screen(self):
        """다른 모니터로 옮기면 모서리에 둔 창은 같은 모서리에, 저장된 위치도 함께 바뀜"""
        screens = [mock.Mock(), mock.Mock()]
        areas = [QRect(0, 0, 1920, 1040), QRect(1920, -200, 2560, 1400)]
        for screen, area in zip(screens, areas):
            screen.availableGeometry.return_value = area
        width, height = self.overlay.width(), self.overlay.height()
        with mock.patch.object(overlay_module, "QGuiApplication") as app:
            app.screens.return_value = screens
            app.screenAt.side_effect = lambda point: next(
                (s for s, area in zip(screens, areas) if area.contains(point)), None)
            for start, expected in [
                ((0, 0), (1920, -200)),
                ((1920 - width, 1040 - height), (1920 + 2560 - width, -200 + 1400 - height)),
            ]:
                with self.subTest(start=start):
                    self.overlay.move(*start)
                    self.overlay.move_to_screen(1)
                    self.assertEqual((self.overlay.x(), self.overlay.y()), expected)
                    self.assertEqual((self.overlay._cfg.x, self.overlay._cfg.y), expected)
                    self.assertEqual(self.overlay.screen_index(), 1)
                    self.overlay.move_to_screen(0)
                    self.assertEqual((self.overlay.x(), self.overlay.y()), start)
            self.overlay.move_to_screen(5)   # 없는 모니터는 무시
            self.assertEqual((self.overlay.x(), self.overlay.y()), start)

    def test_long_notice_does_not_widen_window(self):
        self.overlay.set_size(250, 200)
        self.overlay.show()
        self.overlay.set_track("곡", "가수")
        self.overlay.flash_message("아주 긴 안내 문구 " * 10)
        QTest.qWait(50)
        self.assertEqual(self.overlay.width(), 250)


if __name__ == "__main__":
    unittest.main()
