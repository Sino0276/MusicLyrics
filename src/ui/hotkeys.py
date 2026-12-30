"""전역 단축키 등록/변경 (keyboard 라이브러리 사용).

keyboard 라이브러리의 콜백은 OS 레벨 스레드에서 실행된다.
Qt 위젯은 메인 스레드에서만 조작해야 하므로, HotkeyBridge(QObject)의
Signal을 경유해 Qt 이벤트 루프로 마샬링한다.

동작의 이름은 HotkeyConfig의 항목 이름과 같다. 단축키가 빈 문자열이면 사용하지 않는다.
"""
import logging
from typing import Callable

import keyboard
from PySide6.QtCore import QObject, Qt, Signal

from src.config import HotkeyConfig

log = logging.getLogger(__name__)

# Windows 가상 키 코드 → keyboard 라이브러리의 키 이름. 한/영 상태나 Shift와 관계없이 같은 키로 인식됨
_KEY_NAMES = {
    **{code: chr(code).lower() for code in range(0x41, 0x5B)},          # A-Z
    **{code: chr(code) for code in range(0x30, 0x3A)},                  # 0-9
    **{0x70 + i: f"f{i + 1}" for i in range(24)},                       # F1-F24
    0xBA: ";", 0xBB: "=", 0xBC: "comma", 0xBD: "-", 0xBE: ".", 0xBF: "/",
    0xC0: "`", 0xDB: "[", 0xDC: "\\", 0xDD: "]", 0xDE: "'",
    0x20: "space", 0x21: "page up", 0x22: "page down", 0x23: "end", 0x24: "home",
    0x25: "left", 0x26: "up", 0x27: "right", 0x28: "down", 0x2D: "insert", 0x2E: "delete",
}


def display_name(hotkey: str) -> str:
    """화면에 표시할 단축키 이름 (ctrl+alt+p → Ctrl+Alt+P)"""
    return "+".join(key.title() for key in hotkey.split("+"))


def hotkey_from_key(virtual_key: int, modifiers: Qt.KeyboardModifier) -> str | None:
    """누른 키 → 단축키 문자열. 단축키로 쓸 수 없는 키면 None.

    누른 키는 다른 프로그램에도 전달되므로, 입력 중에 실행되지 않도록 Ctrl이나 Alt를 요구한다.
    """
    name = _KEY_NAMES.get(virtual_key)
    if name is None or not modifiers & (Qt.ControlModifier | Qt.AltModifier):
        return None
    pressed = [label for flag, label in ((Qt.ControlModifier, "ctrl"), (Qt.AltModifier, "alt"),
                                         (Qt.ShiftModifier, "shift")) if modifiers & flag]
    return "+".join([*pressed, name])


class _HotkeyBridge(QObject):
    """keyboard 스레드 → Qt 메인 스레드 마샬링 브리지.

    Signal.emit()은 스레드 안전하며, 수신 슬롯은 QueuedConnection으로
    메인 스레드의 이벤트 루프에서 실행된다.
    """
    fired = Signal(str)  # 동작 이름 전달


class HotkeyManager:
    """설정된 전역 단축키를 컨트롤러 메서드에 연결"""

    def __init__(self, cfg: HotkeyConfig):
        self._cfg = cfg
        self._callbacks: dict[str, Callable] = {}   # 동작 이름 → 실행할 메서드
        self._handles: dict[str, Callable] = {}     # 등록된 동작 이름 → 해제용 핸들
        self._paused = False
        # 메인 스레드에서 생성되므로 슬롯도 메인 스레드에서 실행됨
        self._bridge = _HotkeyBridge()
        self._bridge.fired.connect(self._dispatch)

    def register_all(self, controller) -> None:
        """컨트롤러의 메서드와 단축키를 연결"""
        self._callbacks = {
            "toggle_overlay": controller.toggle_overlay,
            "lock_position": controller.toggle_click_through,
            "increase_size": controller.increase_font_size,
            "decrease_size": controller.decrease_font_size,
            "offset_plus": lambda: controller.adjust_offset(+100),
            "offset_minus": lambda: controller.adjust_offset(-100),
            "offset_reset": controller.reset_offset,
            "choose_lyrics": controller.choose_current_lyrics,
        }
        for action in self._callbacks:
            self._register(action)

    def unregister_all(self) -> None:
        for action in list(self._handles):
            self._unregister(action)
        self._callbacks.clear()

    def change(self, action: str, hotkey: str) -> None:
        """동작의 단축키를 바꿔 바로 적용. 빈 문자열이면 단축키 없음"""
        self._unregister(action)
        setattr(self._cfg, action, hotkey)
        if action in self._callbacks:
            self._register(action)

    def set_paused(self, paused: bool) -> None:
        """설정에서 새 단축키를 누르는 동안 기존 단축키가 실행되지 않게 함"""
        self._paused = paused

    def _register(self, action: str) -> None:
        hotkey = getattr(self._cfg, action)
        if not hotkey:
            return
        try:
            # keyboard 콜백은 별도 스레드 → Signal emit만 수행 (Qt 호출 없음)
            self._handles[action] = keyboard.add_hotkey(
                hotkey, lambda: self._bridge.fired.emit(action))
        except Exception:
            log.exception("단축키를 등록할 수 없음: %s = %s", action, hotkey)

    def _unregister(self, action: str) -> None:
        handle = self._handles.pop(action, None)
        if handle is None:
            return
        try:
            keyboard.remove_hotkey(handle)
        except Exception:
            log.exception("단축키를 해제할 수 없음: %s", action)

    def _dispatch(self, action: str) -> None:
        """메인 스레드에서 실행 — 실제 컨트롤러 메서드 호출"""
        callback = self._callbacks.get(action)
        if callback and not self._paused:
            callback()
