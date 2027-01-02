"""오버레이 창 — 현재 줄 따라가기와 상태 표시"""
import unittest
from unittest import mock

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QGuiApplication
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

    def test_default_size_fits_japanese_line(self):
        """처음 설치한 크기에서 발음과 번역이 붙은 줄이 싱크 표시가 있거나 가사가 두 줄로 넘어가도 잘리지 않음"""
        overlay = LyricsOverlay(OverlayConfig())
        self.addCleanup(overlay.deleteLater)
        overlay.show()
        overlay.set_track("곡", "가수")
        for text, offset in (("いろはにほへと", 300), ("いろはにほへとちりぬるを" * 3, 0)):
            with self.subTest(offset=offset):
                overlay.load_plain_lyrics([text])
                overlay.set_translations([("이로하니호헤토", "번역")])
                overlay.set_offset(offset)
                QGuiApplication.processEvents()
                self.assertLessEqual(overlay.lyrics_view._lines[0].height, overlay.lyrics_view.height())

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
        self.assertEqual(label.text(), "곡  ·  가수  ·  일시정지")
        self.overlay.set_track("다음 곡", "")
        self.assertEqual(label.text(), "다음 곡  ·  일시정지")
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

    def _screens(self, *areas):
        """모니터 구성을 바꿈. 다시 부르면 다른 구성으로 바뀜"""
        screens = [mock.Mock(**{"availableGeometry.return_value": QRect(*area)}) for area in areas]
        patcher = mock.patch.multiple(overlay_module.QGuiApplication, screens=lambda: screens,
                                      primaryScreen=lambda: screens[0])
        patcher.start()
        self.addCleanup(patcher.stop)

    def _place(self, x, y):
        """사용자가 정한 자리에 둠"""
        self.overlay.set_size(604, 296)
        self.overlay.move(x, y)
        self.overlay.save_geometry_to_config()

    def test_comes_back_after_screen_change(self):
        """해상도를 낮추거나 모니터를 빼면 보이는 곳으로 옮기고, 되돌리면 정한 자리로 돌아감"""
        wide, second = (0, 0, 2560, 1400), (2560, 0, 1920, 1040)
        moves = []
        self.overlay.geometry_changed.connect(lambda: moves.append(1))
        for name, before, after, place, moved in [
            ("화면 밖으로 나감", [wide], [(0, 0, 1920, 1040)], (1935, 29), (1316, 29)),
            ("오른쪽이 잘림", [wide], [(0, 0, 1920, 1040)], (1500, 29), (1316, 29)),
            ("모니터를 뺌", [wide, second], [wide], (3000, 700), (1956, 700)),
            ("그대로 보임", [wide], [(0, 0, 1920, 1040)], (100, 80), (100, 80)),
        ]:
            with self.subTest(name):
                self._screens(*before)
                self._place(*place)
                moves.clear()
                self._screens(*after)
                self.overlay._on_screens_changed()
                self.assertEqual(self.overlay.pos().toTuple(), moved)
                self.assertEqual(len(moves), int(place != moved))
                self.assertEqual((self.overlay._cfg.x, self.overlay._cfg.y), place)   # 저장되는 자리는 그대로
                QTest.mouseClick(self.overlay, Qt.LeftButton)   # 옮기지 않고 누르기만 함
                self.assertEqual((self.overlay._cfg.x, self.overlay._cfg.y), place)
                self._screens(*before)
                self.overlay._on_screens_changed()
                self.assertEqual(self.overlay.pos().toTuple(), place)

    def test_started_on_smaller_screen(self):
        """낮은 해상도에서 앱을 켜도 정한 자리를 잊지 않음"""
        self._screens((0, 0, 1920, 1040))
        cfg = OverlayConfig(x=1935, y=29, width=604, height=296)
        overlay = LyricsOverlay(cfg)
        self.addCleanup(overlay.deleteLater)
        self.assertEqual((overlay.x(), cfg.x), (1316, 1935))
        self._screens((0, 0, 2560, 1400))
        overlay._on_screens_changed()
        self.assertEqual(overlay.x(), 1935)

    def test_deliberately_cut_off_window_stays(self):
        """일부러 화면 끝에 걸쳐 둔 창은 화면 구성이 바뀌어도 끌어오지 않음"""
        self._screens((0, 0, 2560, 1400))
        self._place(-300, 29)
        self._screens((0, 0, 1920, 1040))
        self.overlay._on_screens_changed()
        self.assertEqual(self.overlay.x(), -300)

    def test_screen_signals(self):
        """모니터나 해상도가 바뀌었다는 알림을 받으면 잠시 뒤 자리를 확인"""
        app, screen = QGuiApplication.instance(), QGuiApplication.primaryScreen()
        timer = self.overlay._screen_timer
        for name, signal, value in [("해상도", screen.availableGeometryChanged, QRect(0, 0, 9, 9)),
                                    ("주 모니터", app.primaryScreenChanged, screen),
                                    ("연결", app.screenAdded, screen), ("뺌", app.screenRemoved, screen)]:
            with self.subTest(name):
                timer.stop()
                signal.emit(value)
                self.assertEqual((timer.isActive(), timer.interval()), (True, 500))

    def test_long_notice_does_not_widen_window(self):
        self.overlay.set_size(250, 200)
        self.overlay.show()
        self.overlay.set_track("곡", "가수")
        self.overlay.flash_message("아주 긴 안내 문구 " * 10)
        QTest.qWait(50)
        self.assertEqual(self.overlay.width(), 250)


if __name__ == "__main__":
    unittest.main()
