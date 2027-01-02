"""관리 창의 공용 부품 — 키보드로 쓸 수 있고, 이름이 있고, 화면에 실제로 그려지는지"""
import json
import re
import unittest
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from src.ui import theme
from src.ui.icons import ICONS, paint_icon
from src.ui.menu import PopupMenu
from src.ui.widgets import (
    TOGGLE_SIZE, ColumnScroll, IconButton, LabeledButton, SectionCard, ToggleSwitch,
)
from tests.support import qt_app


class WidgetsTest(unittest.TestCase):
    def setUp(self):
        qt_app()
        self.window = QWidget()
        self.window.setStyleSheet(theme.stylesheet())
        self.layout = QVBoxLayout(self.window)
        self.addCleanup(self.window.deleteLater)

    def _show(self, widget: QWidget) -> QWidget:
        self.layout.addWidget(widget)
        self.window.show()
        QTest.qWait(1)
        return widget

    def test_toggle(self):
        """스페이스로 바꾸면 알리고, 코드에서 맞출 때는 알리지 않음"""
        toggle, seen = self._show(ToggleSwitch(False)), []
        toggle.toggled.connect(seen.append)
        toggle.setFocus()
        QTest.keyClick(toggle, Qt.Key_Space)
        self.assertEqual((toggle.is_checked(), seen), (True, [True]))
        toggle.set_checked(False)
        self.assertEqual((toggle.is_checked(), toggle._position, seen), (False, 0, [True]))

    def test_toggle_pressed_twice_quickly(self):
        """움직이는 도중에 다시 눌러도 그 자리에서 돌아감"""
        toggle = self._show(ToggleSwitch(False))
        toggle.click()
        QTest.qWait(50)
        middle = toggle._position
        toggle.click()
        self.assertAlmostEqual(toggle._slide.startValue(), middle, delta=0.35)
        QTest.qWait(300)
        self.assertEqual(toggle._position, 0)

    def test_card_is_painted(self):
        """카드의 바탕이 창의 바탕과 구분되게 칠해지고, 줄의 이름이 화면 읽기 프로그램에 전달됨"""
        card, toggle = SectionCard("제목"), ToggleSwitch()
        card.add_row("이름", toggle)
        self._show(card)
        self.assertEqual(toggle.accessibleName(), "이름")
        image = self.window.grab().toImage()
        spot = toggle.mapTo(self.window, toggle.rect().topLeft())
        self.assertEqual(image.pixelColor(spot.x() - 12, spot.y() + 12).name(), theme.colors().card)

    def test_buttons_draw_icon(self):
        icon = IconButton("delete", "삭제")
        self.assertEqual((icon.accessibleName(), icon.toolTip()), ("삭제", "삭제"))
        labeled = LabeledButton("undo", "되돌리기")
        for button in (icon, labeled):
            image = self._show(button).grab().toImage()
            colors = {QColor(image.pixel(x, y)).name() for x in range(image.width()) for y in range(image.height())}
            self.assertGreater(len(colors), 5)   # 바탕만 칠했으면 한두 가지 색뿐
        self.assertGreater(labeled.sizeHint().width(), labeled.fontMetrics().horizontalAdvance("되돌리기") + 24)

    def test_scroll_bar_does_not_move_cards(self):
        """내용이 길어져 스크롤 막대가 생겨도 카드의 너비가 그대로"""
        scroll, card = ColumnScroll(), SectionCard()
        scroll.column.addWidget(card)
        self.window.resize(500, 300)
        self._show(scroll)
        before = card.width()
        for i in range(30):
            card.add_row(str(i), QLabel("값"))
        for _ in range(100):   # PC가 바쁘면 배치가 늦어질 수 있음
            QTest.qWait(20)
            if scroll.verticalScrollBar().maximum() > 0:
                break
        self.assertGreater(scroll.verticalScrollBar().maximum(), 0)
        self.assertEqual(card.width(), before)


class MenuTest(unittest.TestCase):
    def test_items_fit(self):
        """항목 높이는 40이고, 글자와 단축키·스위치가 겹치지 않음"""
        qt_app()
        menu, calls = PopupMenu(), []
        self.addCleanup(menu.deleteLater)
        text, shortcut = "아주 길게 적은 메뉴 항목의 이름을 끝까지 표시", "Ctrl+Alt+Shift+F12"
        toggle = menu.add_toggle("lock", text, lambda: calls.append("toggle"), shortcut)
        menu.addSeparator()
        action = menu.add("choose", text, lambda: calls.append("choose"), shortcut)
        menu.ensurePolished()
        area = menu.actionGeometry(toggle)
        self.assertEqual([menu.actionGeometry(a).height() for a in menu.actions()], [40, 8, 40])
        used = 44 + menu.fontMetrics().horizontalAdvance(text) + menu.fontMetrics().horizontalAdvance(shortcut)
        self.assertGreaterEqual(area.width(), used + TOGGLE_SIZE.width() + 2 * 12)
        for item in (toggle, action):
            item.trigger()
        self.assertEqual(calls, ["toggle", "choose"])
        self.assertFalse(menu.grab().isNull())


class NoEmojiTest(unittest.TestCase):
    def test_texts_have_no_symbols_as_icons(self):
        """아이콘은 icons.py로만 그림. 문구에 넣은 기호는 PC에 따라 다른 그림으로 보임"""
        for path in Path("locales").glob("*.json"):
            for key, text in json.loads(path.read_text(encoding="utf-8")).items():
                with self.subTest(path.name, key=key):
                    self.assertIsNone(re.search("[\u2300-\u23ff\u25a0-\u27bf\U0001f000-\U0001ffff]", text))

    def test_every_page_has_icon(self):
        for name in ("now_playing", "library", "settings", "themes", "help"):
            self.assertIn(name, ICONS)

    def test_icons_are_not_cut_off(self):
        """모든 아이콘이 그려지고, 정한 영역 밖으로 나가지 않음"""
        qt_app()
        for name in ICONS:
            image = QImage(96, 96, QImage.Format_ARGB32)
            image.fill(0)
            painter = QPainter(image)
            paint_icon(painter, QRectF(16, 16, 64, 64), name, "#ffffff", 64)
            painter.end()
            drawn = [(x, y) for x in range(96) for y in range(96) if image.pixelColor(x, y).alpha()]
            with self.subTest(name):
                self.assertTrue(drawn)
                self.assertGreaterEqual(min(min(point) for point in drawn), 16)
                self.assertLess(max(max(point) for point in drawn), 80)
