"""전역 단축키의 등록·변경과 설정에서의 입력"""
import unittest
from unittest import mock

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
    def test_every_key_can_be_registered(self):
        """입력받을 수 있는 모든 키를 등록할 수 있어야 함"""
        for code, name in hotkeys._KEY_NAMES.items():
            with self.subTest(name):
                hotkey = hotkey_from_key(code, CTRL_ALT)
                self.assertEqual(hotkey, f"ctrl+alt+{name}")
                self.assertEqual(hotkeys._parse(hotkey), (0x3, code))

    def test_modifier_is_required(self):
        self.assertIsNone(hotkeys._parse("ctrl+없는 키"))
        self.assertIsNone(hotkeys._parse(""))
        self.assertIsNone(hotkey_from_key(0x50, Qt.NoModifier))
        self.assertIsNone(hotkey_from_key(0x50, Qt.ShiftModifier))
        self.assertIsNone(hotkey_from_key(0xE5, CTRL_ALT))   # 한글 입력기가 처리 중인 키
        self.assertEqual(hotkey_from_key(0x50, Qt.ControlModifier | Qt.ShiftModifier), "ctrl+shift+p")

    def test_display_name(self):
        self.assertEqual(display_name("ctrl+alt+page up"), "Ctrl+Alt+Page Up")
        self.assertEqual(display_name(""), "")


class FakeListener:
    """Windows 대신 등록을 기록. taken에 있는 키는 다른 프로그램이 쓰는 것으로 봄"""

    def __init__(self, _on_pressed=None):
        self.on_pressed = _on_pressed
        self.keys: dict[int, tuple[int, int]] = {}
        self.once: set[int] = set()   # 누르고 있어도 한 번만 알리는 번호
        self.taken: set[tuple[int, int]] = set()

    def register(self, number, modifiers, key):
        combination = (modifiers & ~hotkeys._NO_REPEAT, key)
        if combination in self.taken or combination in self.keys.values():
            return False
        self.keys[number] = combination
        if modifiers & hotkeys._NO_REPEAT:
            self.once.add(number)
        return True

    def unregister(self, number):
        del self.keys[number]


class ManagerTest(unittest.TestCase):
    def setUp(self):
        qt_app()
        self.listener = FakeListener()
        patcher = mock.patch.object(hotkeys, "_Listener", self._listen)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.config, self.controller = HotkeyConfig(), mock.Mock()
        self.manager = HotkeyManager(self.config)

    def _listen(self, on_pressed):
        self.listener.on_pressed = on_pressed
        return self.listener

    def _start(self):
        self.manager.register_all(self.controller)

    def _press(self, hotkey):
        """Windows가 단축키를 알린 것처럼 실행. 등록되지 않은 키면 아무 일도 없음"""
        for number, combination in self.listener.keys.items():
            if combination == hotkeys._parse(hotkey):
                self.listener.on_pressed(number)
        QApplication.processEvents()

    def _keys(self) -> set:
        return set(self.listener.keys.values())

    def test_every_setting_is_registered(self):
        """설정에 있는 단축키가 빠짐없이, 서로 다른 키로 등록됨"""
        self._start()
        self.assertEqual(self._keys(), {hotkeys._parse(key) for key in vars(self.config).values()})
        self.assertEqual(len(self.listener.keys), len(vars(self.config)))
        self.assertEqual(self.manager.unavailable(), [])
        self.manager.unregister_all()
        self.assertEqual(self._keys(), set())

    def test_press_runs_its_action(self):
        """누른 단축키에 맞는 동작이 실행되고, 맞바꾼 뒤에는 바뀐 동작이 실행됨"""
        self._start()
        self._press("ctrl+alt+p")
        self.controller.choose_current_lyrics.assert_called_once_with()
        self._press("ctrl+alt+[")
        self.controller.adjust_offset.assert_called_once_with(-100)
        self.manager.change("choose_lyrics", "ctrl+alt+l")
        self.manager.change("toggle_overlay", "ctrl+alt+p")
        self._press("ctrl+alt+l")
        self.assertEqual(self.controller.choose_current_lyrics.call_count, 2)
        self.controller.toggle_overlay.assert_not_called()

    def test_only_adjustments_repeat_while_held(self):
        """누르고 있을 때 크기와 싱크 조절만 반복되고, 켜고 끄기는 한 번만 실행됨"""
        self._start()
        actions = list(self.manager._callbacks)
        self.assertEqual({actions[number] for number in self.listener.keys if number not in self.listener.once},
                         {"increase_size", "decrease_size", "offset_plus", "offset_minus"})

    def test_unknown_key_does_not_stop_others(self):
        self.config.lock_position = "ctrl+alt+없는키"
        self._start()
        self.assertEqual(self.manager.unavailable(), ["lock_position"])
        self._press("ctrl+alt+p")
        self.controller.choose_current_lyrics.assert_called_once_with()

    def test_change(self):
        self._start()
        self.manager.change("choose_lyrics", "ctrl+alt+g")
        self.assertEqual(self.config.choose_lyrics, "ctrl+alt+g")
        self.assertIn(hotkeys._parse("ctrl+alt+g"), self._keys())
        self.assertNotIn(hotkeys._parse("ctrl+alt+p"), self._keys())
        self.manager.change("choose_lyrics", "")
        self.assertNotIn(hotkeys._parse("ctrl+alt+g"), self._keys())
        self.assertEqual(self.manager.unavailable(), [])

    def test_key_used_by_another_program(self):
        self.listener.taken = {hotkeys._parse("ctrl+alt+l")}
        self._start()
        self.assertEqual(self.manager.unavailable(), ["toggle_overlay"])
        self.manager.change("toggle_overlay", "ctrl+alt+g")
        self.assertEqual(self.manager.unavailable(), [])

    def test_swapped_keys(self):
        """두 단축키를 하나씩 맞바꾸는 동안 겹쳐도 끝나면 모두 등록됨"""
        self._start()
        self.manager.change("toggle_overlay", "ctrl+alt+k")
        self.manager.change("lock_position", "ctrl+alt+l")
        self.assertEqual(self.manager.unavailable(), [])

    def test_paused(self):
        """새 단축키를 누르는 동안에는 해제해야 설정 창이 그 키를 받을 수 있음"""
        self._start()
        number = list(vars(self.config)).index("choose_lyrics")
        self.manager.set_paused(True)
        self.assertEqual(self._keys(), set())
        self.manager.change("choose_lyrics", "ctrl+alt+g")
        self.assertEqual(self.manager.unavailable(), [])
        self.manager._dispatch(number)
        self.controller.choose_current_lyrics.assert_not_called()
        self.manager.set_paused(False)
        self.assertEqual(len(self._keys()), len(vars(self.config)))
        self.manager._dispatch(list(self.manager._callbacks).index("choose_lyrics"))
        self.controller.choose_current_lyrics.assert_called_once()


class ListenerTest(unittest.TestCase):
    """실제 Windows에 등록 (쓰는 프로그램이 없는 Ctrl+Alt+Shift+F23)"""

    def test_register_and_press(self):
        pressed = []
        first, second = hotkeys._Listener(pressed.append), hotkeys._Listener(pressed.append)
        modifiers, key = hotkeys._parse("ctrl+alt+shift+f23")
        self.assertTrue(first.register(5, modifiers, key))
        self.assertFalse(second.register(1, modifiers, key))   # 다른 프로그램이 먼저 등록한 것과 같음
        first._user32.PostThreadMessageW(first._thread.native_id, hotkeys._WM_HOTKEY, 5, 0)
        first.unregister(5)
        self.assertEqual(pressed, [5])
        self.assertTrue(second.register(1, modifiers, key))
        second.unregister(1)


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

    def test_key_used_by_another_program(self):
        card = HotkeyCard(self.config, lambda: ["choose_lyrics"])
        self.addCleanup(card.deleteLater)
        self.assertIn("Ctrl+Alt+P", card._lbl_message.text())
        card._on_captured("choose_lyrics", "ctrl+alt+g")
        self.assertIn("Ctrl+Alt+G", card._lbl_message.text())

    def test_reset(self):
        self.config.choose_lyrics = "ctrl+alt+g"
        self.card._reset()
        self.assertEqual(self.config, HotkeyConfig())


if __name__ == "__main__":
    unittest.main()
