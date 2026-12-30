"""전역 단축키의 등록·변경과 설정에서의 입력"""
import unittest
from unittest import mock

import keyboard
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication

from src.config import HotkeyConfig
from src.ui import hotkeys
from src.ui.hotkey_card import HotkeyCard
from src.ui.hotkeys import HotkeyManager, display_name, hotkey_from_key
from tests.support import qt_app

CTRL_ALT = Qt.ControlModifier | Qt.AltModifier


class NameTest(unittest.TestCase):
    def test_every_key_is_known_to_library(self):
        """입력받을 수 있는 모든 키를 등록할 수 있어야 함"""
        for code, name in hotkeys._KEY_NAMES.items():
            with self.subTest(name):
                hotkey = hotkey_from_key(code, CTRL_ALT)
                self.assertEqual(hotkey, f"ctrl+alt+{name}")
                steps = keyboard.parse_hotkey(hotkey)
                self.assertEqual((len(steps), len(steps[0])), (1, 3))

    def test_modifier_is_required(self):
        self.assertIsNone(hotkey_from_key(0x50, Qt.NoModifier))
        self.assertIsNone(hotkey_from_key(0x50, Qt.ShiftModifier))
        self.assertIsNone(hotkey_from_key(0xE5, CTRL_ALT))   # 한글 입력기가 처리 중인 키
        self.assertEqual(hotkey_from_key(0x50, Qt.ControlModifier | Qt.ShiftModifier), "ctrl+shift+p")

    def test_display_name(self):
        self.assertEqual(display_name("ctrl+alt+page up"), "Ctrl+Alt+Page Up")
        self.assertEqual(display_name(""), "")


class ManagerTest(unittest.TestCase):
    def setUp(self):
        qt_app()
        patcher = mock.patch.object(hotkeys, "keyboard")
        self.keyboard = patcher.start()
        self.addCleanup(patcher.stop)
        self.keyboard.add_hotkey.side_effect = lambda hotkey, _callback: f"handle {hotkey}"
        self.config, self.controller = HotkeyConfig(), mock.Mock()
        self.manager = HotkeyManager(self.config)
        self.manager.register_all(self.controller)

    def test_every_setting_is_registered(self):
        """설정에 있는 단축키가 빠짐없이, 서로 다른 키로 등록됨"""
        registered = [call.args[0] for call in self.keyboard.add_hotkey.call_args_list]
        self.assertCountEqual(registered, [key for key in vars(self.config).values() if key])
        self.assertEqual(len(registered), len(set(registered)))

    def test_change(self):
        self.manager.change("choose_lyrics", "ctrl+alt+g")
        self.assertEqual(self.config.choose_lyrics, "ctrl+alt+g")
        self.keyboard.remove_hotkey.assert_called_once_with("handle ctrl+alt+p")
        self.assertEqual(self.keyboard.add_hotkey.call_args.args[0], "ctrl+alt+g")
        self.keyboard.add_hotkey.reset_mock()
        self.manager.change("choose_lyrics", "")
        self.keyboard.remove_hotkey.assert_called_with("handle ctrl+alt+g")
        self.keyboard.add_hotkey.assert_not_called()

    def test_paused(self):
        self.manager.set_paused(True)
        self.manager._dispatch("choose_lyrics")
        self.controller.choose_current_lyrics.assert_not_called()
        self.manager.set_paused(False)
        self.manager._dispatch("choose_lyrics")
        self.controller.choose_current_lyrics.assert_called_once()


class CardTest(unittest.TestCase):
    def setUp(self):
        qt_app()
        self.config = HotkeyConfig()
        self.card = HotkeyCard(self.config)
        self.addCleanup(self.card.deleteLater)
        self.changes, self.pauses = [], []
        self.card.changed.connect(lambda action, hotkey: (
            self.changes.append((action, hotkey)), setattr(self.config, action, hotkey)))
        self.card.capturing_changed.connect(self.pauses.append)
        self.button = self.card._buttons["choose_lyrics"]

    def _press(self, key, virtual_key, modifiers=Qt.NoModifier):
        QApplication.sendEvent(self.button, QKeyEvent(QEvent.KeyPress, key, modifiers, 0, virtual_key, 0))

    def test_every_setting_can_be_changed(self):
        self.assertEqual(set(self.card._buttons), set(vars(self.config)))

    def test_change(self):
        self.button.click()
        self.assertEqual(self.pauses, [True])
        self._press(Qt.Key_Control, 0x11, Qt.ControlModifier)   # 함께 누를 키를 기다림
        self._press(Qt.Key_G, 0x47)                             # Ctrl이나 Alt가 없으면 거절
        self.assertEqual(self.changes, [])
        self._press(Qt.Key_G, 0x47, CTRL_ALT)
        self.assertEqual(self.changes, [("choose_lyrics", "ctrl+alt+g")])
        self.assertEqual(self.button.text(), "Ctrl+Alt+G")
        # 누르고 있는 키로 새 단축키가 바로 실행되지 않도록 잠시 뒤에 다시 켬
        self.assertEqual(self.pauses, [True])
        self.card._resume_timer.timeout.emit()
        self.assertEqual(self.pauses, [True, False])

    def test_cancel_and_clear(self):
        self.button.click()
        self._press(Qt.Key_Escape, 0x1B)
        self.assertEqual((self.changes, self.button.text()), ([], "Ctrl+Alt+P"))
        self.button.click()
        self._press(Qt.Key_Backspace, 0x08)
        self.assertEqual(self.changes, [("choose_lyrics", "")])

    def test_duplicate_is_refused(self):
        self.button.click()
        self._press(Qt.Key_L, 0x4C, CTRL_ALT)
        self.assertEqual((self.changes, self.button.text()), ([], "Ctrl+Alt+P"))
        self.assertIn("Ctrl+Alt+L", self.card._lbl_message.text())

    def test_reset(self):
        self.config.choose_lyrics = "ctrl+alt+g"
        self.card._reset()
        self.assertEqual(self.config, HotkeyConfig())


if __name__ == "__main__":
    unittest.main()
