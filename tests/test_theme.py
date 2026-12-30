"""테마 — 고른 색이 오버레이의 모든 글자와 배경에 적용되고, 도움말이 현재 단축키를 보여 줌"""
import json
import re
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest import mock

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFontDatabase, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QColorDialog, QInputDialog, QMessageBox, QWidget

from src.config import (
    CONFIG_PATH, AppConfig, HotkeyConfig, OverlayConfig, SavedTheme, ThemeConfig, load_config,
    read_saved_theme, save_config,
)
from src.i18n import I18n
from src.lyrics.lrc_parser import LrcLine
from src.sync.engine import LyricState
from src.ui.help_page import HelpPage
from src.ui.overlay import LyricsOverlay
from src.ui.overlay_colors import PRESETS, OverlayColors
from src.ui import theme as window_theme
from src.ui.theme_page import ThemePage, font_groups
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
        self.overlay.apply_style()

    def _background_alpha(self):
        """왼쪽 가장자리 가운데(글자가 없는 곳)의 배경 불투명도"""
        return self.overlay.grab().toImage().pixelColor(3, 150).alpha()

    def test_every_text_follows_theme(self):
        """재생 중에 바꿔도 이전 테마의 색이 남지 않음"""
        for name, prepare in {
            "가사": lambda: (self.overlay.load_lyrics([LrcLine(i, f"{i}") for i in range(5)]),
                           self.overlay.set_translations([("발음", "번역")] * 5),
                           self.overlay.update_state(LyricState(line_index=2))),
            "안내": lambda: self.overlay.set_no_lyrics("안내"),
            "검색 중": self.overlay.set_searching,
            "강조 문구": lambda: self.overlay.flash_message("안내"),
        }.items():
            with self.subTest(name):
                self._use(ThemeConfig("#00ff00", "#00ff00", "#000000", 100))
                self.overlay.set_track("곡", "가수")
                prepare()
                self.assertTrue(self._has_color(lambda c: c.green() > 40))
                self._use(ThemeConfig("#0000ff", "#0000ff", "#000000", 100))
                self.assertFalse(self._has_color(lambda c: c.green() > 40))
                self.assertTrue(self._has_color(lambda c: c.blue() > 40))

    def _has_color(self, matches):
        """가사 없음 문구의 빨강을 뺀 그림에 조건에 맞는 색이 있는지"""
        image = self.overlay.grab().toImage()
        colors = (image.pixelColor(x, y) for x in range(150, 450, 2) for y in range(0, image.height(), 2))
        return any(matches(c) for c in colors if c.red() < 20)

    def test_keeps_current_line_and_message(self):
        """모양만 바꾸고 표시 중인 내용은 유지"""
        view = self.overlay.lyrics_view
        self.overlay.set_track("곡", "가수")
        self.overlay.load_lyrics([LrcLine(i, f"{i}") for i in range(5)])
        self.overlay.update_state(LyricState(line_index=2))
        self.overlay.flash_message("안내")
        self._use(PRESETS["blue"])
        self.assertEqual(view._levels, {1: 1.0, 2: 2.0, 3: 1.0})
        self.assertEqual(self.overlay._lbl_offset.text(), "안내")
        self.assertIn("bold", self.overlay._lbl_offset.styleSheet())
        self.overlay.set_no_lyrics("도움")
        self._use(PRESETS["pink"])
        self.assertIn("도움", view.message())

    def test_font(self):
        """글꼴은 모든 글자에, 굵기는 고른 줄에만 적용"""
        family = QFontDatabase.families()[-1]
        self.cfg.font_family = family
        for weight, bold in {"regular": [0, 0, 0, 0], "current": [1, 0, 0, 0], "bold": [1, 1, 1, 1],
                             "잘못된 값": [1, 0, 0, 0]}.items():
            with self.subTest(weight):
                self.cfg.font_weight = weight
                self.overlay.apply_style()
                fonts = self.overlay.lyrics_view._fonts()
                self.assertEqual([f.bold() for f in fonts], [bool(b) for b in bold])
                self.assertEqual({f.families()[0] for f in fonts}, {family})
        self.overlay.show()
        self.addCleanup(self.overlay.hide)
        for label in (self.overlay._lbl_track, self.overlay._lbl_offset):
            self.assertEqual(label.font().families()[0], family)
        self.cfg.font_family = ""
        self.overlay.apply_style()
        self.assertNotIn(family, self.overlay._lbl_track.font().families())

    def test_clear_background_can_still_be_dragged(self):
        """배경이 없으면 글자에 외곽선을 넣고, 잠금을 풀면 끌 수 있게 옅게 칠함"""
        self._use(PRESETS["clear"])
        self.assertIsNotNone(self.overlay.lyrics_view._btn_back.graphicsEffect())
        self.assertEqual(self._background_alpha(), 0)
        self.overlay.set_click_through(False)
        self.assertGreater(self._background_alpha(), 20)
        self._use(PRESETS["green"])
        self.assertIsNone(self.overlay.lyrics_view._btn_back.graphicsEffect())

    def test_invalid_color_uses_default(self):
        colors = OverlayColors(ThemeConfig("없는 색", "", "#12", 300))
        default = OverlayColors(ThemeConfig())
        self.assertEqual(colors.highlight(), default.highlight())
        self.assertEqual(colors.text(0.5), default.text(0.5))
        self.assertEqual(colors.background.alpha(), 255)


class ThemePageTest(unittest.TestCase):
    def setUp(self):
        qt_app()
        self.cfg = AppConfig().overlay
        self.theme = self.cfg.theme
        self.page = ThemePage(self.cfg)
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


    def _save(self, name, accepted=True):
        with mock.patch.object(QInputDialog, "getText", return_value=(name, accepted)) as ask:
            self.page._btn_save.click()
        return ask

    def _saved_checked(self):
        return [name for name, button in self.page._saved.items() if button.isChecked()]

    def test_save_and_use_my_theme(self):
        """색, 글꼴, 굵기를 저장해 두고 다른 모양에서 한 번에 돌아옴"""
        family = QFontDatabase.families()[0]
        self.page._presets["pink"].click()
        self.page._spn_opacity.setValue(33)
        self.cfg.font_family, self.cfg.font_weight = family, "bold"
        self._save("  나의 것 ")
        self.assertEqual((self._saved_checked(), self._checked()), (["나의 것"], []))
        saved = asdict(self.theme)
        self.page._presets["light"].click()
        self.page._cmb_font.setCurrentIndex(0)
        self.page._cmb_weight.setCurrentIndex(0)
        self.assertEqual((self._saved_checked(), self._checked()), ([], ["light"]))
        self.page._saved["나의 것"].click()
        self.assertEqual(asdict(self.theme), saved)
        self.assertEqual((self.cfg.font_family, self.cfg.font_weight), (family, "bold"))
        self.assertEqual((self.page._cmb_font.currentData(), self.page._cmb_weight.currentData()), (family, "bold"))
        self.page._spn_opacity.setValue(60)   # 고른 뒤 고쳐도 저장한 테마는 그대로
        self.assertEqual(self.cfg.saved_themes["나의 것"]["theme"]["background_opacity"], 33)

    def test_save_names(self):
        self._save("", True)
        self._save("취소", False)
        self.assertEqual(self.cfg.saved_themes, {})
        self.assertEqual(self._save("내 테마 1").call_args.kwargs["text"], "내 테마 1")
        self.assertEqual(self._save("x", False).call_args.kwargs["text"], "내 테마 2")
        self.page._presets["blue"].click()
        for answer, color in [(QMessageBox.No, "#00e676"), (QMessageBox.Yes, "#58a6ff")]:
            with mock.patch.object(QMessageBox, "question", return_value=answer):
                self._save("내 테마 1")   # 같은 이름은 확인한 뒤에만 바꿈
            self.assertEqual(self.cfg.saved_themes["내 테마 1"]["theme"]["highlight"], color)
        self.assertEqual(len(self.page._saved), 1)

    def test_delete_my_theme(self):
        """확인한 뒤에만 지우고, 지금 쓰는 모양은 그대로 둠"""
        self.page._presets["amber"].click()
        self._save("가")
        self._save("나")
        for answer, left in [(QMessageBox.No, ["가", "나"]), (QMessageBox.Yes, ["나"])]:
            with mock.patch.object(QMessageBox, "question", return_value=answer):
                self.page._saved["가"]._btn_delete.click()
            self.assertEqual((list(self.cfg.saved_themes), list(self.page._saved)), (left, left))
        self.assertEqual(asdict(self.theme), asdict(PRESETS["amber"]))

    def test_my_themes_survive_restart(self):
        cfg = AppConfig()
        cfg.overlay.saved_themes = {"가": asdict(SavedTheme(ThemeConfig("#111111"), "글꼴", "bold")),
                                    "손상": {"theme": {"highlight": 3}, "font_weight": None}, "숫자": 5}
        save_config(cfg)
        self.addCleanup(CONFIG_PATH.unlink)
        overlay = load_config().overlay
        self.assertEqual(read_saved_theme(overlay.saved_themes["가"]),
                         SavedTheme(ThemeConfig("#111111"), "글꼴", "bold"))
        page = ThemePage(overlay)
        self.addCleanup(page.deleteLater)
        self.assertEqual([page._saved[n].look() for n in ("손상", "숫자")], [SavedTheme()] * 2)
        page.grab()

    def test_font_list(self):
        """기본 글꼴이 맨 위에 있고, 화면 언어의 글자가 있는 글꼴이 앞에 나옴"""
        combo = self.page._cmb_font
        self.assertEqual((combo.currentData(), combo.count()), ("", 1))   # 열기 전에는 채우지 않음
        combo.fill()
        self.assertEqual(combo.currentData(), "")
        korean, others = font_groups("ko")
        self.assertFalse(set(korean) & set(others))
        family = combo.itemData(combo.count() - 1)
        combo.setCurrentIndex(combo.count() - 1)
        self.page._cmb_weight.setCurrentIndex(self.page._cmb_weight.findData("bold"))
        self.assertEqual((self.cfg.font_family, self.cfg.font_weight), (family, "bold"))
        self.assertEqual(self.changed.call_count, 2)
        again = ThemePage(self.cfg)   # 언어를 바꿔 다시 만들어도 고른 값 유지
        self.addCleanup(again.deleteLater)
        self.assertEqual((again._cmb_font.currentData(), again._cmb_weight.currentData()), (family, "bold"))
        again._cmb_font.fill()   # 목록을 채워도 고른 글꼴 유지
        self.assertEqual(again._cmb_font.currentData(), family)
        self.cfg.font_family = "지운 글꼴"
        removed = ThemePage(self.cfg)
        self.addCleanup(removed.deleteLater)
        self.assertEqual(removed._cmb_font.currentIndex(), 0)

    def test_animation_controls(self):
        """토글과 강도가 설정에 반영되고, 바꿀 때마다 미리 보기가 한 줄 움직임"""
        page, line = self.page, self.page._preview._line
        page._sld_strength.setValue(80)
        self.assertEqual((self.cfg.animation_strength, page._lbl_strength.text()), (80, "80 %"))
        self.assertEqual(page._preview._line, line + 1)
        QTest.mouseClick(page._toggle_animation, Qt.LeftButton)
        self.assertFalse(self.cfg.line_animation)
        self.assertFalse(page._sld_strength.isEnabled())
        self.assertEqual(page._preview._view._style.motion, 0)
        QTest.mouseClick(page._toggle_animation, Qt.LeftButton)
        self.assertTrue(page._sld_strength.isEnabled())
        self.assertEqual(page._preview._view._style.motion, 80)
        for _ in range(200):   # 미리 보기의 끝에 닿으면 처음으로
            page._preview.next_line()
            self.assertTrue(0 < page._preview._line < 99)

    def test_dialogs_have_dark_background(self):
        """이 창에서 여는 색 고르기·확인 창의 배경이 밝으면 흰 글자가 보이지 않음"""
        parent = QWidget()
        parent.setStyleSheet(window_theme.stylesheet())
        self.addCleanup(parent.deleteLater)
        for dialog in (QColorDialog(parent), QMessageBox(QMessageBox.Question, "확인", "삭제할까요?", parent=parent)):
            with self.subTest(type(dialog).__name__):
                dialog.resize(400, 300)
                self.assertEqual(dialog.grab().toImage().pixelColor(2, 2).name(), window_theme.colors().background)


    def test_stylesheet_icons_exist(self):
        """스타일시트가 가리키는 그림이 모두 있고 읽을 수 있음 (밝은 테마 포함)"""
        self.addCleanup(window_theme.use_theme, ThemeConfig())
        for name, theme in PRESETS.items():
            window_theme.use_theme(theme)
            icons = set(re.findall(r'url\("(.+?)"\)', window_theme.stylesheet()))
            self.assertGreaterEqual(len(icons), 5)
            for icon in icons:
                with self.subTest(theme=name, icon=icon):
                    self.assertFalse(QPixmap(icon).isNull())


class WindowColorsTest(unittest.TestCase):
    def test_default_theme_keeps_window_colors(self):
        self.assertEqual(window_theme.window_colors(ThemeConfig(background_opacity=10)), window_theme.WindowColors())

    def test_always_readable(self):
        """어떤 색을 골라도 관리 창의 글자를 읽을 수 있음 (글자와 배경을 같은 색으로 골라도)"""
        custom = {
            "검정에 검정": ThemeConfig("#000000", "#000000", "#000000"),
            "흰색에 흰색": ThemeConfig("#ffffff", "#ffffff", "#ffffff"),
            "회색": ThemeConfig("#888888", "#777777", "#808080"),
            "노랑 배경": ThemeConfig("#ffee00", "#ffffff", "#ffee00"),
            "잘못된 값": ThemeConfig("?", "", "색"),
        }
        for name, theme in {**PRESETS, **custom}.items():
            c = window_theme.window_colors(theme)
            for front, back, least in [
                    (c.text, c.background, 4.5), (c.text, c.card, 4), (c.secondary, c.background, 3.9),
                    (c.accent, c.background, 3), (c.on_accent, c.accent, 4), (c.on_accent, c.accent_hover, 4),
                    (c.danger, c.background, 2.5), (c.warning, c.background, 2.5)]:
                with self.subTest(theme=name, front=front, back=back):
                    self.assertGreaterEqual(window_theme.contrast(front, back), least)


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


class AppIconTest(unittest.TestCase):
    def test_every_size_is_drawn(self):
        """트레이(16px)부터 파일 아이콘(256px)까지 크기별 그림이 들어 있음"""
        qt_app()
        icon = window_theme.app_icon()
        self.assertTrue({16, 24, 32, 48, 256} <= {size.width() for size in icon.availableSizes()})
        for size in (16, 32, 256):
            with self.subTest(size):
                image = icon.pixmap(size, size).toImage()
                colors = {image.pixelColor(x, y).name() for x in range(size) for y in range(size)}
                self.assertIn("#00e676", colors)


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
