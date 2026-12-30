"""설정 자동 저장과 되돌리기"""
import unittest
from dataclasses import asdict, fields
from unittest import mock

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QMessageBox

from src import history
from src.config import CONFIG_PATH, AppConfig, HotkeyConfig, SavedTheme, load_config
from src.history import UNTRACKED, SettingsHistory, setting_paths
from src.i18n import I18n, tr
from src.ui.overlay_colors import PRESETS
from src.ui.undo_bar import _PLACES, place_of
from src.ui.widgets import ToggleSwitch
from tests.test_app import AppCase


class HistoryTest(unittest.TestCase):
    def setUp(self):
        self.cfg = AppConfig()
        self.history = SettingsHistory(self.cfg)
        self.now = 0.0
        patcher = mock.patch.object(history.time, "monotonic", lambda: self.now)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _change(self, target, name, value, after=10.0):
        self.now += after
        setattr(target, name, value)
        self.history.record()

    def test_undo_and_redo(self):
        self._change(self.cfg.overlay, "font_size", 20)
        self._change(self.cfg.overlay.theme, "text", "#111111")
        self.assertEqual(self.history.undo(), ["overlay.theme.text"])
        self.assertEqual((self.cfg.overlay.theme.text, self.cfg.overlay.font_size), ("#e6edf3", 20))
        self.assertEqual(self.history.undo(), ["overlay.font_size"])
        self.assertEqual(self.history.undo(), [])
        self.assertEqual(self.cfg, AppConfig())
        self.assertEqual(self.history.redo(), ["overlay.font_size"])
        self._change(self.cfg, "language", "en")   # 새로 바꾸면 다시 적용할 것은 사라짐
        self.assertFalse(self.history.can_redo())

    def test_continuous_change_is_one_step(self):
        for size in (19, 20, 21):
            self._change(self.cfg.overlay, "font_size", size, after=0.2)
        self._change(self.cfg.overlay, "font_size", 30)   # 멈췄다가 다시 바꾸면 다른 단계
        self._change(self.cfg.overlay, "edge_fade", False, after=0.1)   # 다른 항목도 다른 단계
        found = []
        while self.history.undo():
            found.append((self.cfg.overlay.font_size, self.cfg.overlay.edge_fade))
        self.assertEqual(found, [(30, True), (21, True), (18, True)])

    def test_back_to_original_leaves_nothing(self):
        self._change(self.cfg.overlay, "edge_fade", False)
        self._change(self.cfg.overlay, "edge_fade", True, after=0.1)
        self.history.record()
        self.assertFalse(self.history.can_undo())

    def test_outside_change_is_kept(self):
        """끌어서 옮긴 위치나 단축키로 바꾼 값은 되돌리기에 휩쓸리지 않음"""
        self._change(self.cfg.overlay, "opacity", 0.5)
        self.cfg.overlay.x = 777
        self.history.absorb()
        self._change(self.cfg.overlay, "font_size", 30)
        self.assertEqual(self.history.undo(), ["overlay.font_size"])
        self.assertEqual(self.history.undo(), ["overlay.opacity"])
        self.assertEqual(self.cfg.overlay.x, 777)

    def test_lists_are_copied(self):
        """목록 안을 직접 고쳐도 기록한 값이 함께 바뀌지 않음"""
        self.cfg.overlay.saved_themes["가"] = asdict(SavedTheme())
        self.history.record()
        self._change(self.cfg, "allowed_services", [])
        self.history.undo()
        self.cfg.allowed_services.append("x")
        self.history.record()
        self.history.undo()
        self.assertEqual(self.cfg.allowed_services, AppConfig().allowed_services)
        self.history.undo()
        self.assertEqual(self.cfg.overlay.saved_themes, {})

    def test_steps_are_limited(self):
        for i in range(history._MAX_STEPS + 20):
            self._change(self.cfg.overlay, "x", i + 1000)
        count = 0
        while self.history.undo():
            count += 1
        self.assertEqual(count, history._MAX_STEPS)

    def test_every_setting_has_place(self):
        """설정을 추가하고 되돌리기 표에 넣는 것을 잊으면 실패"""
        paths = list(setting_paths(self.cfg))
        for path in paths:
            with self.subTest(path):
                self.assertNotIn("_", place_of([path]).title())   # 없는 문구는 키가 그대로 나옴
        self.assertFalse(UNTRACKED & set(paths))
        for name in _PLACES:   # 없어진 설정이 표에 남아 있지 않음
            self.assertTrue(any(path == name or path.startswith(name + ".") for path in paths), name)


class UndoInAppTest(AppCase):
    """실제 화면에서 바꾸고 Ctrl+Z"""

    def setUp(self):
        super().setUp()
        patcher = mock.patch("src.app.set_startup_registry")
        self.registry = patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch("src.ui.settings_page.set_startup_registry")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.app.apply_overlay_style)
        self.addCleanup(self.window.hide)
        self.window.show()
        self.window.activateWindow()
        QTest.qWaitForWindowActive(self.window)

    def _press(self, key=Qt.Key_Z):
        """커서가 있는 위젯에서 Ctrl+키"""
        QTest.keyClick(QApplication.focusWidget() or self.window, key, Qt.ControlModifier)
        QTest.qWait(1)

    def _settings(self, category):
        self.window._switch_page("settings")
        self.window._page_settings.show_category(category)
        return self.window._page_settings

    def test_undo_overlay_settings(self):
        """값, 오버레이, 입력칸이 함께 이전으로 돌아감"""
        width, opacity = self.config.overlay.width, self.config.overlay.opacity
        page = self._settings("overlay")
        page._spn_overlay_w.setValue(width + 100)
        page._spn_opacity.setValue(50)
        self._press()
        self.assertEqual((self.config.overlay.opacity, self.config.overlay.width), (opacity, width + 100))
        self.assertAlmostEqual(self.overlay.windowOpacity(), opacity, 2)
        self._press()
        page = self.window._page_settings
        self.assertEqual((self.overlay.width(), page._spn_overlay_w.value()), (width, width))
        self.assertIn(tr("overlay_width"), self.window._undo_bar._label.text())
        self.assertFalse(self.window._undo_bar._button.isEnabled())
        self._press(Qt.Key_Y)
        self.assertEqual(self.overlay.width(), width + 100)

    def test_undo_moves_to_the_setting(self):
        """다른 분류를 보고 있으면 되돌린 항목이 있는 곳을 보여 줌"""
        self._settings("general")._cmb_lang.setCurrentIndex(1)
        self.addCleanup(I18n.instance().set_language, "ko")
        self.window._page_themes.show_category("colors")
        self.window._switch_page("themes")
        self.window._page_themes._spn_opacity.setValue(10)
        self._settings("hotkeys")
        self._press()
        self.assertEqual((self.window._current_page_id(), self.window._page_themes.category()), ("themes", "colors"))
        self.assertEqual(self.window._page_themes._spn_opacity.value(), 82)
        self._press()
        self.assertEqual((self.window._current_page_id(), self.window._page_settings.category()),
                         ("settings", "general"))
        self.assertEqual((self.config.language, self.window._page_settings._cmb_lang.currentData()), ("ko", "ko"))
        self.assertEqual(self.window.windowTitle(), tr("app_title"))

    def test_undo_theme(self):
        """트레이나 화면에서 고른 테마를 되돌리면 오버레이와 관리 창의 색도 돌아감"""
        self.window._switch_page("themes")
        self.window._page_themes._presets["light"].click()
        self.assertEqual(self.overlay._colors.background.name(), PRESETS["light"].background)
        self._press()
        self.assertEqual(self.overlay._colors.background.name(), PRESETS["green"].background)
        self.assertNotIn(PRESETS["light"].highlight, self.window.styleSheet())
        self.assertTrue(self.window._page_themes._presets["green"].isChecked())
        self.assertEqual(self.window._page_themes.category(), "presets")

    def test_undo_deleted_theme(self):
        self.config.overlay.saved_themes["내 것"] = asdict(SavedTheme())
        self.app._history.absorb()
        self.window.show_restored_setting(place_of(["overlay.saved_themes"]))
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            self.window._page_themes._saved["내 것"]._btn_delete.click()
        self.assertEqual(self.config.overlay.saved_themes, {})
        self._press()
        self.assertIn("내 것", self.config.overlay.saved_themes)
        self.assertIn("내 것", self.window._page_themes._saved)

    def test_undo_in_key_field_does_not_erase_it(self):
        """가려진 입력칸의 자체 되돌리기는 내용을 모두 지움. 그 대신 바꾸기 전의 키로 돌아가야 함"""
        self.config.translation.deepl_api_key = "old-key"
        self.app._history.absorb()
        self.window.show_restored_setting(place_of(["translation.deepl_api_key"]))

        def _field():
            return next(e for e in self.window._page_settings.findChildren(QLineEdit)
                        if e.placeholderText() == tr("translation_key_placeholder", name="DeepL"))
        _field().setFocus()
        self._press()   # 바꾼 것이 없으면 그대로
        self.assertEqual(self.config.translation.deepl_api_key, "old-key")
        _field().setFocus()
        _field().selectAll()
        QTest.keyClicks(_field(), "wrong")
        self.assertEqual(self.config.translation.deepl_api_key, "wrong")
        self._press()
        self.assertEqual((self.config.translation.deepl_api_key, _field().text()), ("old-key", "old-key"))
        self.assertNotIn("old-key", self.window._undo_bar._label.text())

    def test_undo_while_typing_number(self):
        page = self._settings("overlay")
        page._spn_font_size.setFocus()
        page._spn_font_size.setValue(30)
        self._press()
        self.assertEqual(self.config.overlay.font_size, 18)

    def test_undo_side_effects(self):
        """서비스, 자동 실행, 단축키는 실제 동작에도 반영"""
        self.app._gsmtc = mock.Mock()
        page = self._settings("services")
        before = list(self.config.allowed_services)
        page._chk_services["youtube"].click()
        self._press()
        self.assertEqual(self.config.allowed_services, before)
        self.app._gsmtc.set_allowed_services.assert_called_with(before)
        self.config.launch_on_startup = True
        self.app.settings_changed()
        self._press()
        self.registry.assert_called_with(False)
        with mock.patch.object(self.app._hotkeys, "change", wraps=self.app._hotkeys.change) as change:
            for f in fields(HotkeyConfig):
                self.app.set_hotkey(f.name, "ctrl+alt+f9" if f.name == "choose_lyrics" else f.default + "x")
            change.reset_mock()
            self._press()   # 한꺼번에 바뀐 단축키는 한 번에 되돌림
            self.assertEqual(change.call_count, len(fields(HotkeyConfig)))
        self.assertEqual(self.config.hotkeys, HotkeyConfig())
        self.assertIn("Ctrl+Alt+P", self.app._tray._track_actions[0].text())

    def test_hotkey_and_drag_are_not_steps(self):
        """잠금 해제나 끌기는 저장만 하고, 되돌리기는 화면에서 바꾼 값만"""
        self._settings("overlay")._spn_opacity.setValue(50)
        self.app.toggle_click_through()
        self.app.increase_font_size()
        self.overlay.move(300, 300)
        self.overlay.save_geometry_to_config()
        self.overlay.geometry_changed.emit()
        self._press()
        overlay = self.config.overlay
        self.assertEqual((overlay.opacity, overlay.font_size, overlay.x, overlay.click_through), (0.88, 20, 300, True))
        self.assertFalse(self.app._history.can_undo())

    def test_other_pages_do_not_undo(self):
        """보이지 않는 설정이 바뀌지 않고, 검색칸에서는 입력한 글자를 되돌림"""
        self._settings("overlay")._spn_opacity.setValue(50)
        self.window._switch_page("library")
        self.assertFalse(self.window._undo_bar.isVisible())
        self._press()
        self.assertEqual(self.config.overlay.opacity, 0.5)
        edit = self.window._page_library.findChild(QLineEdit)
        edit.setFocus()
        QTest.keyClicks(edit, "abc")
        self._press()
        self.assertEqual((edit.text(), self.config.overlay.opacity), ("", 0.5))

    def test_saved_without_button(self):
        """저장 버튼 없이 바꾼 값이 파일에 남음 (단축키로 바꾼 값 포함)"""
        self.addCleanup(CONFIG_PATH.unlink)
        toggles = self._settings("general").findChildren(ToggleSwitch)
        next(toggle for toggle in toggles if toggle.accessibleName() == tr("minimize_to_tray")).click()
        self.app.increase_font_size()
        QTest.qWait(700)
        loaded = load_config()
        self.assertEqual((loaded.minimize_to_tray, loaded.overlay.font_size), (False, 20))
        self._press()
        QTest.qWait(700)
        self.assertTrue(load_config().minimize_to_tray)

    def test_save_failure_is_shown(self):
        with mock.patch("src.app.save_config", side_effect=PermissionError), self.assertLogs("src.app", "WARNING"):
            self._settings("overlay")._spn_opacity.setValue(50)
            QTest.qWait(700)
        self.assertEqual(self.window._undo_bar._label.text(), tr("autosave_failed"))

    def test_scroll_position_is_kept(self):
        self.window.resize(760, 520)
        page = self._settings("overlay")
        QTest.qWait(1)
        bar = page._stack.currentWidget().verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        page._spn_opacity.setValue(50)
        bar.setValue(bar.maximum())
        position = bar.value()
        self._press()
        QTest.qWait(20)
        self.assertEqual(self.window._page_settings._stack.currentWidget().verticalScrollBar().value(), position)


if __name__ == "__main__":
    unittest.main()
