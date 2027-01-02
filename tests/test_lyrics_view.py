"""가사 표시 위젯 — 현재 줄 따라가기, 줄 전환 애니메이션, 넘겨 보기"""
import unittest
from unittest import mock

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QImage, QPainter, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from src.config import OverlayConfig, ThemeConfig
from src.sync.engine import LyricState
from src.ui.lyrics_view import LyricsStyle, LyricsView, motion_curve, motion_duration, motion_of
from tests.support import qt_app


class LyricsViewTest(unittest.TestCase):
    def setUp(self):
        qt_app()
        self.view = LyricsView()
        self.addCleanup(self.view.deleteLater)
        self.view.resize(590, 230)
        self.view.show()
        self.view.load([f"가사 {i}" for i in range(50)])

    def _go(self, index):
        self.view.update_state(LyricState(line_index=index))

    def _wheel(self, delta=-120):
        point = QPointF(10, 10)
        QApplication.sendEvent(self.view, QWheelEvent(
            point, point, QPoint(), QPoint(0, delta), Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False))

    def test_pointing_at_lines(self):
        """누를 수 있는 가사만 가리키는 줄을 표시하고 손 모양으로 바꿈. 넘겨 본 상태에서 누르면 현재 줄로 돌아감"""
        view, pressed = self.view, []
        view.line_clicked.connect(pressed.append)
        view._click_timer.setInterval(1)
        for pick, expected in [(False, []), (True, [6])]:
            with self.subTest(pick=pick):
                view.load([f"가사 {i}" for i in range(50)], pick_lines=pick)
                self._wheel()
                line = view._lines[6]
                view._point_at(line.top + 2 - view._scroll)
                self.assertEqual(view._pointed_line(), 6 if pick else -1)
                self.assertEqual(view.cursor().shape(), Qt.PointingHandCursor if pick else Qt.ArrowCursor)
                QTest.mouseClick(view, Qt.LeftButton, pos=QPoint(100, round(line.top + 8 - view._scroll)))
                QTest.qWait(30)
                self.assertEqual((pressed, view._tracking), (expected, pick))
        view.load(["다음 곡"])
        self.assertEqual(view.cursor().shape(), Qt.ArrowCursor)

    def test_one_click_or_two(self):
        """한 번 누르기는 두 번째가 오는지 기다린 뒤에 알리고, 두 번 누르면 그것만 알림"""
        view, log = self.view, []
        view.line_clicked.connect(lambda i: log.append(("한 번", i)))
        view.line_double_clicked.connect(lambda i, _ago: log.append(("두 번", i)))
        view.load([f"가사 {i}" for i in range(50)], pick_lines=True)

        def _at(index):
            return QPoint(100, round(view._lines[index].top + 8 - view._scroll))

        QTest.mouseClick(view, Qt.LeftButton, pos=_at(2))
        self.assertEqual((log, view._pressed_line), ([], 2))
        self._go(20)   # 기다리는 동안 가사가 움직여도 처음 누른 줄
        QTest.mouseDClick(view, Qt.LeftButton, pos=_at(20))
        self.assertEqual(log, [("두 번", 2)])
        # 너무 늦게 온 두 번째 누르기는 다시 한 번 누른 것으로 봄
        view._click_timer.setInterval(1)
        log.clear()
        view._press(24)
        QTest.qWait(30)
        self.assertEqual((log, view._pressed_line), ([("한 번", 24)], -1))
        # 기다리는 동안 곡이 바뀌면 다음 곡에 적용하지 않음
        view._press(24)
        view.load(["다음 곡"] * 50, pick_lines=True)
        QTest.qWait(30)
        self.assertEqual(len(log), 1)

    def _assert_settled(self, index):
        """현재 줄만 강조되고 화면 안에 모두 보임"""
        view, line = self.view, self.view._lines[index]
        self.assertEqual(view._levels, {index - 1: 1.0, index: 2.0, index + 1: 1.0})
        self.assertGreaterEqual(line.top, view._scroll)
        self.assertLessEqual(line.top + line.height, view._scroll + view.height())

    def _set_motion(self, motion):
        self.view.set_style(LyricsStyle(motion=motion))

    def test_follows_current_line(self):
        for name, change, index in [
            ("곡 중간에 가사 로드", lambda: self._go(30), 30),
            ("다음 줄", lambda: self._go(31), 31),
            ("번역 도착", lambda: self.view.set_translations([("발음", "번역")] * 50), 31),
            ("번역 후 다음 줄", lambda: self._go(32), 32),
            ("글자 크기 변경", lambda: self.view.set_style(LyricsStyle(font_size=26)), 32),
            ("창 크기 변경", lambda: self.view.resize(300, 200), 32),
        ]:
            with self.subTest(name):
                change()
                self._assert_settled(index)

    def test_animation(self):
        """애니메이션을 켜면 중간 과정을 거치고, 정해진 시간 뒤에 정확한 위치에서 끝남"""
        self._go(10)
        before = self.view._scroll
        self._set_motion(50)
        self._go(11)
        self.assertEqual(self.view._scroll, before)
        QTest.qWait(motion_duration(50) // 4)
        self.assertGreater(self.view._scroll, before)
        self.assertTrue(1 < self.view._levels[11] < 2)
        QTest.qWait(motion_duration(50) + 100)
        self._assert_settled(11)
        self.assertEqual(self.view._scroll, self.view._target_scroll())

    def test_fast_lines_do_not_lag(self):
        """움직이는 도중에 다음 줄로 넘어가도 마지막 줄에 도착"""
        self._go(10)
        self._set_motion(100)
        for index in range(11, 16):
            self._go(index)
            QTest.qWait(30)
        QTest.qWait(motion_duration(100) + 100)
        self._assert_settled(15)

    def test_no_animation_when_pointless(self):
        """멀리 건너뛰거나 창이 보이지 않으면 바로 이동"""
        self._go(3)
        self._set_motion(100)
        self._go(40)
        self._assert_settled(40)
        self.view.hide()
        self._go(41)
        self._assert_settled(41)

    def test_layout_change_during_animation(self):
        """움직이는 도중에 번역이 와도 새 배치의 현재 줄에 맞춤"""
        self._go(10)
        self._set_motion(100)
        self._go(11)
        self.view.set_translations([("발음", "번역")] * 50)
        self._assert_settled(11)
        QTest.qWait(50)
        self._assert_settled(11)

    def test_new_song_during_animation(self):
        self._go(10)
        self._set_motion(100)
        self._go(11)
        self.view.load([f"새 가사 {i}" for i in range(50)])
        QTest.qWait(50)
        self.assertEqual((self.view._scroll, self.view._levels), (0, {}))

    def test_strength(self):
        """강할수록 오래 움직이고, 절반을 넘으면 목표를 지나쳤다가 돌아옴"""
        self.assertLess(motion_duration(10), motion_duration(50))
        self.assertLess(motion_duration(50), motion_duration(100))
        peaks = [max(motion_curve(m).valueForProgress(t / 100) for t in range(101)) for m in (10, 50, 75, 100)]
        self.assertAlmostEqual(peaks[0], 1)
        self.assertAlmostEqual(peaks[1], 1)
        self.assertTrue(1 < peaks[2] < peaks[3] < 1.15)
        cfg = OverlayConfig()
        for enabled, strength, expected in [(True, 70, 70), (False, 70, 0), (True, 0, 1), (True, 900, 100)]:
            cfg.line_animation, cfg.animation_strength = enabled, strength
            self.assertEqual(motion_of(cfg), expected)

    def test_scroll_by_wheel(self):
        """휠로 넘겨 보면 따라가지 않고, "현재로"를 누르면 돌아옴"""
        self._set_motion(100)
        self._go(3)
        self._wheel()   # 움직이는 도중에 돌려도 넘긴 위치 유지
        moved = self.view._scroll
        self.assertFalse(self.view._btn_back.isHidden())
        self._go(4)
        QTest.qWait(motion_duration(100) + 100)
        self.assertEqual(self.view._scroll, moved)
        self.assertEqual(self.view._levels[4], 2)
        self._set_motion(0)
        self.view._btn_back.click()
        self._assert_settled(4)
        self.assertTrue(self.view._btn_back.isHidden())
        self._wheel()
        self.view.load(["다음 곡"])   # 새 가사는 처음부터 따라감
        self.assertTrue(self.view._btn_back.isHidden())

    def test_tall_line_shows_lyrics_first(self):
        """발음과 번역까지 붙어 창보다 큰 줄은 위아래가 함께 잘리지 않고 가사부터 보임"""
        view = self.view
        view.set_translations([("발음", "번역")] * 50)
        self._go(20)
        line = view._lines[20]
        self.assertEqual(view._target_scroll(), round(line.top - (view.height() - line.height) / 2))
        view.resize(590, 40)
        self.assertGreater(line.height, view.height())
        self.assertEqual(view._target_scroll(), line.top)
        self._go(49)
        self.assertEqual(view._target_scroll(), view._lines[49].top)

    def test_plain_lyrics_are_readable(self):
        """싱크 없는 가사가 곡 내내 가장 흐린 색이던 문제. 곡 길이를 몰라도, 다음 곡으로 넘어가도 맞는 색을 씀"""
        def _brightest(state):
            self.view.load(["가사"] * 50)
            self.view.update_state(state)
            QTest.qWait(1)
            picture = self.view._draw_sprite(self.view._lines[3], self.view._levels.get(3, 0.0))[2].toImage()
            return max(picture.pixelColor(x, y).alpha() for x in range(picture.width()) for y in range(picture.height()))

        far = _brightest(LyricState(line_index=20))
        for progress in (None, 0.5):
            self.assertGreater(_brightest(LyricState(is_synced=False, progress=progress)), far * 2)
        self.assertEqual(_brightest(LyricState(line_index=20)), far)

    def test_plain_lyrics_scroll_with_song(self):
        """싱크 없는 가사는 처음에서 끝까지 진행률만큼 내려가고, 직접 스크롤하면 멈춤"""
        view = self.view

        def _at(progress):
            view.update_state(LyricState(is_synced=False, progress=progress))
            return view._scroll

        def _expected(progress):
            return round(progress * (view._content_height - view.height()))

        for progress in (0.0, 0.5, 1.0, 0.5):
            self.assertEqual(_at(progress), _expected(progress))
        view.set_translations([("발음", "번역")] * 50)   # 높이가 바뀌어도 위치 유지
        self.assertEqual(view._scroll, _expected(0.5))
        self._wheel()
        moved = view._scroll
        self.assertEqual(_at(0.6), moved)
        view.resume_tracking()
        self.assertEqual(view._scroll, _expected(0.6))
        view.load([f"가사 {i}" for i in range(50)])   # 이전 진행률을 쓰지 않음
        self.assertEqual(view._scroll, 0)

    def test_edges_fade_only_where_lyrics_continue(self):
        """이어지는 가사가 있는 쪽 끝만 흐리고, 현재 줄은 어디에 있든 또렷함"""
        view = self.view
        view.set_style(LyricsStyle(fade=True))
        for index, top, bottom in [(0, False, True), (25, True, True), (49, True, False)]:
            with self.subTest(index):
                self._go(index)
                self.assertEqual(tuple(height > 0 for height in view._fade_heights()), (top, bottom))
        self._wheel(1200)
        self.assertTrue(all(view._fade_heights()))
        for height in (230, 60, 30):   # 현재 줄만 겨우 보이는 창
            with self.subTest(height=height):
                view.resize(590, height)
                view.resume_tracking()
                self._go(25)
                line, (top, bottom) = view._lines[25], view._fade_heights()
                self.assertLessEqual(top, max(0, line.top - view._scroll))
                self.assertLessEqual(bottom, max(0, view._scroll + height - line.top - line.height))
        view.resize(590, 230)
        view.load(["한 줄"])
        self.assertEqual(view._fade_heights(), (0, 0))

    def test_gaps(self):
        """줄 사이와 한 줄 안의 간격을 따로 넓힘. 발음이나 번역이 없으면 안쪽 간격도 없음"""
        view = self.view

        def _measure(**gaps):
            view.set_style(LyricsStyle(**gaps))
            return [line.height for line in view._lines], [line.top for line in view._lines], view._content_height
        view.load(["가", "나", "다"])
        view.set_translations([("발음", "번역"), (None, "번역"), (None, None)])
        heights, tops, total = _measure()
        wide_heights, wide_tops, wide_total = _measure(line_gap=28, row_gap=6)
        self.assertEqual([b - a for a, b in zip(heights, wide_heights)], [12, 6, 0])
        self.assertEqual([b - a for a, b in zip(tops, wide_tops)], [0, 12 + 20, 18 + 40])
        self.assertEqual(wide_total - total, 18 + 40)   # 마지막 줄 아래에는 넣지 않음
        for broken in (-50, 10 ** 9):   # 설정 파일을 잘못 고쳐도 가사가 남음
            self.assertLess(_measure(line_gap=broken, row_gap=broken)[2], 2000)

    def test_emphasis(self):
        """현재 줄의 발음과 번역 색. 모르는 값이면 기본"""
        def _colors(emphasis):
            self.view.set_style(LyricsStyle(emphasis=emphasis))
            return [steps[2].name() for steps in (self.view._text_colors, self.view._pron_colors, self.view._trans_colors)]
        accent, text = ThemeConfig().highlight, ThemeConfig().text
        for emphasis, expected in (("tinted", [accent, accent, text]), ("text", [accent, text, text]),
                                   ("all", [accent] * 3), ("없는 값", [accent, accent, text])):
            with self.subTest(emphasis):
                self.assertEqual(_colors(emphasis), expected)

    def test_deep_fade_is_stronger(self):
        """재생 중 화면의 강한 흐림은 더 넓고, 그래도 현재 줄은 가리지 않음"""
        view = self.view
        view.resize(590, 560)
        heights = []
        for deep in (False, True):
            view.set_style(LyricsStyle(fade=True, deep_fade=deep))
            self._go(25)
            heights.append(view._fade_heights()[0])
        self.assertLess(heights[0], heights[1])
        self.assertLessEqual(heights[1], view._lines[25].top - view._scroll)

    def test_fade_keeps_background(self):
        """흐린 끝에서는 글자만 사라지고 뒤의 배경은 그대로. 끄면 글자가 끝까지 보임"""
        parent = QWidget()
        parent.setStyleSheet("background: #204060;")
        self.addCleanup(parent.deleteLater)
        self.view.setParent(parent)
        self.view.show()
        self.view.load(["█" * 40] * 50)
        self._go(25)

        def _edge_difference():
            """맨 위와 맨 아래 줄의 색이 배경과 가장 많이 다른 정도"""
            image = parent.grab(self.view.geometry()).toImage()
            colors = [image.pixelColor(x, y).getRgb() for x in range(200, 400, 7) for y in (0, image.height() - 1)]
            return max(abs(a - b) for color in colors for a, b in zip(color, (0x20, 0x40, 0x60)))
        for opacity in (82, 0):
            theme = ThemeConfig(background_opacity=opacity)
            with self.subTest(opacity=opacity):
                self.view.set_style(LyricsStyle(theme=theme, fade=False))
                self.assertGreater(_edge_difference(), 30)
                self.view.set_style(LyricsStyle(theme=theme, fade=True))
                self.assertLess(_edge_difference(), 8)

    def _picture(self, view=None) -> QImage:
        return (view or self.view).grab().toImage().convertToFormat(QImage.Format_RGB32)

    def test_nothing_changes_outside_repainted_area(self):
        """움직일 때 다시 칠하는 띠 밖에서는 그림이 달라지지 않음 (달라지면 화면에 잔상이 남음)"""
        self.view.load([f"{i} 짧음" if i % 3 else f"{i} " + "길게 이어지는 가사 한 줄 " * 3 for i in range(40)])
        for theme in (ThemeConfig(), ThemeConfig(background_opacity=0)):
            self.view.set_style(LyricsStyle(theme=theme, fade=True))
            for index in (3, 4, 5, 12, 11, 30):
                with self.subTest(theme=theme, index=index):
                    before, areas = self._picture(), []
                    with mock.patch.object(self.view, "update", areas.append):
                        self._go(index)
                    after = self._picture()
                    self.assertEqual(len(areas), 1)
                    self.assertNotEqual(before, after)
                    for image in (before, after):   # 띠 안쪽을 지우면 남는 부분은 같아야 함
                        painter = QPainter(image)
                        painter.fillRect(areas[0], Qt.black)
                        painter.end()
                    self.assertEqual(before, after)

    def test_only_changed_lines_are_drawn_again(self):
        """줄이 바뀔 때 강조가 달라진 줄과 새로 보이는 줄만 다시 그림"""
        self._go(20)
        self._picture()
        seen = set(self.view._sprites)
        with mock.patch.object(self.view, "_draw_sprite", wraps=self.view._draw_sprite) as draw:
            self._picture()
            self.assertEqual(draw.call_count, 0)
            self._go(21)
            self._picture()
        self.assertEqual(draw.call_count, 4 + len(set(self.view._sprites) - seen))   # 19~22번째 줄

    def test_reused_pictures_are_not_stale(self):
        """모양·번역·가사·크기가 바뀌면 새로 그린 것과 똑같이 보임"""
        texts = [f"가사 {i}" for i in range(50)]
        self._go(20)
        self._picture()
        for name, change in [
            ("모양", lambda view: view.set_style(LyricsStyle(theme=ThemeConfig(text="#ff0000"), font_size=22))),
            ("번역", lambda view: view.set_translations([("발음", "번역")] * 50)),
            ("크기", lambda view: view.resize(400, 260)),
        ]:
            with self.subTest(name):
                change(self.view)
                fresh = LyricsView(self.view._style)
                self.addCleanup(fresh.deleteLater)
                fresh.resize(self.view.size())
                fresh.load(texts)
                fresh.set_translations([(line.pron, line.trans) for line in self.view._lines])
                fresh.update_state(LyricState(line_index=20))
                self.assertEqual(self._picture(), self._picture(fresh))

    def test_message_replaces_lyrics(self):
        self.view.show_message("없음", "error", "안내")
        self.assertEqual(self.view.message(), "없음\n안내")
        self._wheel()
        self.assertTrue(self.view._btn_back.isHidden())
        self.view.load(["가사"])
        self.assertEqual(self.view.message(), "")
        self.view.load([])
        self.assertEqual(self.view.message(), "♫")

    def test_extreme_sizes_can_be_painted(self):
        """아주 작은 창, 긴 줄, 빈 줄도 문제없이 그림"""
        self.view.load(["", "아주 긴 가사 " * 30, "<b>x</b>"])
        self.view.set_translations([(None, None), ("", "번역 " * 40), ("발음", None)])
        for theme in (ThemeConfig(), ThemeConfig(background_opacity=0)):
            for size in ((0, 0), (1, 1), (168, 20), (2000, 900)):
                for font_size in (10, 48):
                    with self.subTest(size=size, font_size=font_size):
                        self.view.set_style(LyricsStyle(theme=theme, font_size=font_size, motion=100, fade=True))
                        self.view.resize(*size)
                        self._go(1)
                        self.view.grab()
                        self._go(-1)


if __name__ == "__main__":
    unittest.main()
