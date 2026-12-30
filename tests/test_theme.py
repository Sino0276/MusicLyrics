"""테마 — 고른 색이 오버레이의 모든 글자와 배경에 적용되고, 도움말이 현재 단축키를 보여 줌"""
import json
import re
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest import mock

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QColorDialog, QLabel, QMessageBox, QWidget

from src.config import AppConfig, HotkeyConfig, OverlayConfig, ThemeConfig
from src.i18n import I18n
from src.lyrics.lrc_parser import LrcLine
from src.sync.engine import LyricState
from src.ui.help_page import HelpPage
from src.ui.overlay import LyricsOverlay
from src.ui.overlay_colors import PRESETS, OverlayColors, css
from src.ui.theme import APP_STYLESHEET, BG_DARK
from src.ui.theme_page import ThemePage
from tests.support import qt_app

LANGUAGES = ("ko", "en", "ja")


class OverlayThemeTest(unittest.TestCase):
    def setUp(self):
        qt_app()
        self.cfg = OverlayConfig(width=600, height=300, click_through=True)
        self.overlay = LyricsOverlay(self.cfg)
        self.addCleanup(self.overlay.deleteLater)

    def _use(self, theme):
        self.cfg.theme = theme
        self.overlay.apply_theme()

    def _background_alpha(self):
        """왼쪽 가장자리 가운데(글자가 없는 곳)의 배경 불투명도"""
        return self.overlay.grab().toImage().pixelColor(3, 150).alpha()

    def test_every_text_follows_theme(self):
        """재생 중에 바꿔도 이전 테마의 색이 남지 않음"""
        old = OverlayColors(self.cfg.theme)
        old_colors = [css(c).split(",0.")[0].split(",1.")[0] for c in (old.highlight(), old.text(0.5))]
        for name, prepare in {
            "가사": lambda: (self.overlay.load_lyrics([LrcLine(i, f"{i}") for i in range(5)]),
                           self.overlay.set_translations([("발음", "번역")] * 5),
                           self.overlay.update_state(LyricState(line_index=2))),
            "안내": lambda: self.overlay.set_no_lyrics("안내"),
            "검색 중": self.overlay.set_searching,
            "강조 문구": lambda: self.overlay.flash_message("안내"),
        }.items():
            with self.subTest(name):
                self._use(ThemeConfig())
                self.overlay.set_track("곡", "가수")
                prepare()
                self._use(PRESETS["pink"])
                QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)   # 지우기로 한 라벨은 제외
                styles = " ".join(w.styleSheet() for w in self.overlay.findChildren(QLabel))
                for color in old_colors:
                    self.assertNotIn(color, styles)

    def test_keeps_current_line_and_message(self):
        """색만 바꾸고 표시 중인 내용은 유지"""
        self.overlay.set_track("곡", "가수")
        self.overlay.load_lyrics([LrcLine(i, f"{i}") for i in range(5)])
        self.overlay.update_state(LyricState(line_index=2))
        self.overlay.flash_message("안내")
        self._use(PRESETS["blue"])
        self.assertIn("88,166,255", self.overlay._line_labels[2].styleSheet())
        self.assertNotIn("88,166,255", self.overlay._line_labels[3].styleSheet())
        self.assertEqual(self.overlay._lbl_offset.text(), "안내")
        self.assertIn("bold", self.overlay._lbl_offset.styleSheet())

    def test_clear_background_can_still_be_dragged(self):
        """배경이 없으면 글자에 외곽선을 넣고, 잠금을 풀면 끌 수 있게 옅게 칠함"""
        self._use(PRESETS["clear"])
        self.assertIsNotNone(self.overlay._scroll.graphicsEffect())
        self.assertEqual(self._background_alpha(), 0)
        self.overlay.set_click_through(False)
        self.assertGreater(self._background_alpha(), 20)
        self._use(PRESETS["green"])
        self.assertIsNone(self.overlay._scroll.graphicsEffect())

    def test_invalid_color_uses_default(self):
        colors = OverlayColors(ThemeConfig("없는 색", "", "#12", 300))
        default = OverlayColors(ThemeConfig())
        self.assertEqual(colors.highlight(), default.highlight())
        self.assertEqual(colors.text(0.5), default.text(0.5))
        self.assertEqual(colors.background.alpha(), 255)


class ThemePageTest(unittest.TestCase):
    def setUp(self):
        qt_app()
        self.theme = AppConfig().overlay.theme
        self.page = ThemePage(self.theme)
        self.addCleanup(self.page.deleteLater)
        self.changed = mock.Mock()
        self.page.changed.connect(self.changed)

    def _checked(self):
        return [name for name, button in self.page._presets.items() if button.isChecked()]

    def test_preset(self):
        self.assertEqual(self._checked(), ["green"])
        for _ in range(2):   # 이미 고른 테마를 다시 눌러도 선택이 풀리지 않음
            self.page._presets["light"].click()
            self.assertEqual(self._checked(), ["light"])
            self.assertEqual(asdict(self.theme), asdict(PRESETS["light"]))
        self.assertEqual(self.page._spn_opacity.value(), 90)
        self.assertEqual(self.changed.call_count, 2)

    def test_custom_does_not_change_preset(self):
        self.page._presets["blue"].click()
        with mock.patch.object(QColorDialog, "getColor", return_value=QColor("#123456")):
            self.page._color_buttons["text"].click()
        self.page._spn_opacity.setValue(40)
        self.assertEqual(asdict(self.theme), {
            "highlight": "#58a6ff", "text": "#123456", "background": "#0d1524", "background_opacity": 40})
        self.assertEqual(self._checked(), [])
        self.assertEqual(PRESETS["blue"].text, "#e6edf3")

    def test_cancelled_color(self):
        with mock.patch.object(QColorDialog, "getColor", return_value=QColor()):
            self.page._color_buttons["text"].click()
        self.changed.assert_not_called()


    def test_dialogs_have_dark_background(self):
        """이 창에서 여는 색 고르기·확인 창의 배경이 밝으면 흰 글자가 보이지 않음"""
        parent = QWidget()
        parent.setStyleSheet(APP_STYLESHEET)
        self.addCleanup(parent.deleteLater)
        for dialog in (QColorDialog(parent), QMessageBox(QMessageBox.Question, "확인", "삭제할까요?", parent=parent)):
            with self.subTest(type(dialog).__name__):
                dialog.resize(400, 300)
                self.assertEqual(dialog.grab().toImage().pixelColor(2, 2).name(), BG_DARK)


class HelpPageTest(unittest.TestCase):
    def setUp(self):
        qt_app()
        self.addCleanup(I18n.instance().set_language, "ko")

    def test_shows_current_hotkeys(self):
        hotkeys = HotkeyConfig()
        page = HelpPage(hotkeys)
        self.addCleanup(page.deleteLater)
        hotkeys.toggle_overlay, hotkeys.lock_position = "ctrl+shift+f9", ""
        page.refresh()
        self.assertIn("Ctrl+Shift+F9", page._bodies["start"].text())
        self.assertIn("잠금 풀기: 없음", page._bodies["move"].text())

    def test_every_language(self):
        for language in LANGUAGES:
            I18n.instance().set_language(language)
            page = HelpPage(HotkeyConfig())
            for topic, body in page._bodies.items():
                with self.subTest(language=language, topic=topic):
                    self.assertGreater(len(body.text()), 40)
                    self.assertNotIn("{", body.text())
            page.deleteLater()


class LocaleTest(unittest.TestCase):
    def test_languages_have_same_entries(self):
        """언어마다 항목과 채워 넣을 자리({이름})가 같아야 함"""
        folder = Path(__file__).parent.parent / "locales"
        texts = {lang: json.loads((folder / f"{lang}.json").read_text(encoding="utf-8")) for lang in LANGUAGES}
        for lang in ("en", "ja"):
            self.assertEqual(texts[lang].keys(), texts["ko"].keys())
            for key, text in texts["ko"].items():
                with self.subTest(lang=lang, key=key):
                    self.assertEqual(set(re.findall(r"{\w+}", texts[lang][key])), set(re.findall(r"{\w+}", text)))


if __name__ == "__main__":
    unittest.main()
