"""전역 단축키의 등록·변경과 설정에서의 입력"""
import ctypes
import unittest
from ctypes import wintypes
from unittest import mock

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication

from src.config import HotkeyConfig
from src.ui import hotkeys
from src.ui.hotkey_card import HotkeyCard
from src.ui.hotkeys import HotkeyManager, display_name, hotkey_from_key, parse_hotkey
from tests.support import qt_app

CTRL_ALT = Qt.ControlModifier | Qt.AltModifier


class NameTest(unittest.TestCase):
    def test_every_key_can_be_registered(self):
        """입력받을 수 있는 모든 키를 등록할 수 있어야 함"""
        for code, name in hotkeys._KEY_NAMES.items():
            with self.subTest(name):
                hotkey = hotkey_from_key(code, CTRL_ALT)
                self.assertEqual(hotkey, f"ctrl+alt+{name}")
                self.assertEqual(parse_hotkey(hotkey), (0x1 | 0x2, code))   # MOD_ALT | MOD_CONTROL

    def test_modifier_is_required(self):
        self.assertIsNone(hotkey_from_key(0x50, Qt.NoModifier))
        self.assertIsNone(hotkey_from_key(0x50, Qt.ShiftModifier))
        self.assertIsNone(hotkey_from_key(0xE5, CTRL_ALT))   # 한글 입력기가 처리 중인 키
        self.assertEqual(hotkey_from_key(0x50, Qt.ControlModifier | Qt.ShiftModifier), "ctrl+shift+p")

    def test_display_name(self):
        self.assertEqual(display_name("ctrl+alt+page up"), "Ctrl+Alt+Page Up")
        self.assertEqual(display_name(""), "")


class FakeWindows:
    """RegisterHotKey처럼 이미 쓰는 키는 거절. 등록된 키: (보조 키, 키 코드) → 번호"""

    def __init__(self):
        self.keys = {}

    def RegisterHotKey(self, _window, number, modifiers, key):
        if (modifiers, key) in self.keys:
            return False
        self.keys[modifiers, key] = number
        return True

    def UnregisterHotKey(self, _window, number):
        self.keys = {key: other for key, other in self.keys.items() if other != number}


class ManagerTest(unittest.TestCase):
    def setUp(self):
        qt_app()
        self.windows = FakeWindows()
        patcher = mock.patch.object(hotkeys, "_user32", self.windows)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.config, self.controller = HotkeyConfig(), mock.Mock()
        self.manager = HotkeyManager(self.config)
        self.manager.register_all(self.controller)

    def _press(self, hotkey):
        """Windows가 단축키를 알리는 메시지를 창에 전달. 등록되지 않은 키면 아무 일도 없음"""
        number = self.windows.keys.get(parse_hotkey(hotkey))
        if number is not None:
            message = wintypes.MSG(message=0x0312, wParam=number)
            self.manager._window.nativeEvent(b"windows_generic_MSG", ctypes.addressof(message))
        QApplication.processEvents()

    def _assert_all_registered(self):
        self.assertCountEqual(self.windows.keys, [parse_hotkey(key) for key in vars(self.config).values() if key])

    def test_every_setting_is_registered(self):
        """설정에 있는 단축키가 빠짐없이, 서로 다른 키로 등록됨"""
        self._assert_all_registered()
        self.assertEqual(len(self.windows.keys), len(vars(self.config)))

    def test_press_runs_action(self):
        self._press("ctrl+alt+p")
        self.controller.choose_current_lyrics.assert_called_once_with()
        self._press("ctrl+alt+[")
        self.controller.adjust_offset.assert_called_once_with(-100)

    def test_change(self):
        self.manager.change("choose_lyrics", "ctrl+alt+g")
        self.assertEqual(self.config.choose_lyrics, "ctrl+alt+g")
        self._assert_all_registered()
        self._press("ctrl+alt+p")
        self.controller.choose_current_lyrics.assert_not_called()
        self._press("ctrl+alt+g")
        self.controller.choose_current_lyrics.assert_called_once()
        self.manager.change("choose_lyrics", "")
        self._assert_all_registered()

    def test_swap(self):
        """되돌리기로 두 단축키가 서로 바뀌어도 둘 다 등록됨"""
        self.manager.change("choose_lyrics", "ctrl+alt+l")   # 아직 다른 동작이 쓰는 키
        self.manager.change("toggle_overlay", "ctrl+alt+p")
        self._assert_all_registered()
        self._press("ctrl+alt+l")
        self.controller.choose_current_lyrics.assert_called_once()
        self.controller.toggle_overlay.assert_not_called()

    def test_unavailable_key_does_not_stop_others(self):
        """다른 프로그램이 쓰는 키나 모르는 키가 있어도 나머지는 동작"""
        self.manager.unregister_all()
        self.windows.keys[parse_hotkey("ctrl+alt+l")] = 99
        self.config.lock_position = "ctrl+alt+없는키"
        with self.assertLogs("src.ui.hotkeys", "WARNING") as logs:
            self.manager.register_all(self.controller)
        self.assertEqual(len(logs.records), 2)
        self._press("ctrl+alt+p")
        self.controller.choose_current_lyrics.assert_called_once()

    def test_paused(self):
        """새 단축키를 누르는 동안에는 등록을 풀어 설정 화면이 키를 받게 함"""
        self.manager.set_paused(True)
        self.assertEqual(self.windows.keys, {})
        self.manager.change("choose_lyrics", "ctrl+alt+g")
        self.assertEqual(self.windows.keys, {})
        self.manager.set_paused(False)
        self._assert_all_registered()

    def test_unregister_all(self):
        self.manager.unregister_all()
        self.assertEqual(self.windows.keys, {})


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
