"""전역 단축키 등록/변경 (Windows RegisterHotKey 사용).

어떤 키가 눌려 있는지는 Windows가 판단한다. 앱이 키보드 입력을 직접 받아 눌린 키를 기억하면,
뗐다는 신호를 한 번만 놓쳐도 그 키가 계속 눌린 것으로 남아 모든 단축키가 듣지 않는다.

단축키를 누르면 숨은 창(_HotkeyWindow)이 메인 스레드에서 WM_HOTKEY를 받는다.

동작의 이름은 HotkeyConfig의 항목 이름과 같다. 단축키가 빈 문자열이면 사용하지 않는다.
"""
import ctypes
import logging
from ctypes import wintypes
from typing import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QWidget

from src.config import HotkeyConfig
from src.log import describe

log = logging.getLogger(__name__)

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
_user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]

_WM_HOTKEY = 0x0312
_MODIFIERS = {"alt": 0x1, "ctrl": 0x2, "shift": 0x4}   # RegisterHotKey의 MOD_*

# Windows 가상 키 코드 → 설정에 저장하는 키 이름. 한/영 상태나 Shift와 관계없이 같은 키로 인식됨
_KEY_NAMES = {
    **{code: chr(code).lower() for code in range(0x41, 0x5B)},          # A-Z
    **{code: chr(code) for code in range(0x30, 0x3A)},                  # 0-9
    **{0x70 + i: f"f{i + 1}" for i in range(24)},                       # F1-F24
    0xBA: ";", 0xBB: "=", 0xBC: "comma", 0xBD: "-", 0xBE: ".", 0xBF: "/",
    0xC0: "`", 0xDB: "[", 0xDC: "\\", 0xDD: "]", 0xDE: "'",
    0x20: "space", 0x21: "page up", 0x22: "page down", 0x23: "end", 0x24: "home",
    0x25: "left", 0x26: "up", 0x27: "right", 0x28: "down", 0x2D: "insert", 0x2E: "delete",
}

_KEY_CODES = {name: code for code, name in _KEY_NAMES.items()}


def display_name(hotkey: str) -> str:
    """화면에 표시할 단축키 이름 (ctrl+alt+p → Ctrl+Alt+P)"""
    return "+".join(key.title() for key in hotkey.split("+"))


def hotkey_from_key(virtual_key: int, modifiers: Qt.KeyboardModifier) -> str | None:
    """누른 키 → 단축키 문자열. 단축키로 쓸 수 없는 키면 None.

    단축키로 등록한 키는 다른 프로그램에 전달되지 않으므로, 글자 입력이 막히지 않도록 Ctrl이나 Alt를 요구한다.
    """
    name = _KEY_NAMES.get(virtual_key)
    if name is None or not modifiers & (Qt.ControlModifier | Qt.AltModifier):
        return None
    pressed = [label for flag, label in ((Qt.ControlModifier, "ctrl"), (Qt.AltModifier, "alt"),
                                         (Qt.ShiftModifier, "shift")) if modifiers & flag]
    return "+".join([*pressed, name])


def parse_hotkey(hotkey: str) -> tuple[int, int]:
    """단축키 문자열 → RegisterHotKey에 넘길 (보조 키, 가상 키 코드). 모르는 키 이름이면 KeyError"""
    *modifiers, key = hotkey.split("+")
    return sum(_MODIFIERS[name] for name in set(modifiers)), _KEY_CODES[key]


class _HotkeyWindow(QWidget):
    """단축키를 등록하고 WM_HOTKEY를 받는 창. 화면에 표시하지 않음"""

    fired = Signal(int)   # 등록할 때 정한 번호

    def register(self, number: int, hotkey: str) -> None:
        """등록할 수 없으면 OSError (다른 프로그램이 쓰는 키 등)"""
        modifiers, key = parse_hotkey(hotkey)
        if not _user32.RegisterHotKey(int(self.winId()), number, modifiers, key):
            raise ctypes.WinError(ctypes.get_last_error())

    def unregister(self, number: int) -> None:
        _user32.UnregisterHotKey(int(self.winId()), number)

    def nativeEvent(self, event_type, message):
        msg = wintypes.MSG.from_address(int(message))
        if msg.message == _WM_HOTKEY:
            self.fired.emit(msg.wParam)
            return True, 0
        return super().nativeEvent(event_type, message)


class HotkeyManager:
    """설정된 전역 단축키를 컨트롤러 메서드에 연결"""

    def __init__(self, cfg: HotkeyConfig):
        self._cfg = cfg
        self._callbacks: dict[str, Callable] = {}   # 동작 이름 → 실행할 메서드
        self._registered: set[str] = set()          # 등록된 동작 이름
        self._paused = False
        self._window = _HotkeyWindow()
        # 동작을 실행하다가 단축키를 바꿀 수 있으므로 메시지 처리가 끝난 뒤에 실행
        self._window.fired.connect(self._dispatch, Qt.QueuedConnection)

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
        self._register_missing()

    def unregister_all(self) -> None:
        for action in list(self._registered):
            self._unregister(action)
        self._callbacks.clear()

    def change(self, action: str, hotkey: str) -> None:
        """동작의 단축키를 바꿔 바로 적용. 빈 문자열이면 단축키 없음"""
        self._unregister(action)
        setattr(self._cfg, action, hotkey)
        self._register_missing()

    def set_paused(self, paused: bool) -> None:
        """설정에서 새 단축키를 누르는 동안 등록을 풀어, 누른 키가 실행되지 않고 설정 화면에 전달되게 함"""
        self._paused = paused
        if paused:
            for action in list(self._registered):
                self._unregister(action)
        else:
            self._register_missing()

    def _register_missing(self) -> None:
        """등록되지 않은 단축키를 모두 등록.

        두 동작의 단축키를 맞바꾸면 먼저 바꾼 쪽은 다른 쪽이 아직 쓰는 키라 등록되지 않으므로,
        하나를 바꿀 때마다 나머지도 다시 시도한다.
        """
        if self._paused:
            return
        for action in self._callbacks:
            if action not in self._registered:
                self._register(action)

    def _register(self, action: str) -> None:
        hotkey = getattr(self._cfg, action)
        if not hotkey:
            return
        try:
            self._window.register(self._number(action), hotkey)
        except (KeyError, OSError) as e:
            log.warning("단축키를 등록할 수 없음: %s = %s, %s", action, hotkey, describe(e))
        else:
            self._registered.add(action)

    def _unregister(self, action: str) -> None:
        if action in self._registered:
            self._registered.remove(action)
            self._window.unregister(self._number(action))

    def _number(self, action: str) -> int:
        """Windows에 등록할 때 쓰는 동작의 번호"""
        return list(self._callbacks).index(action)

    def _dispatch(self, number: int) -> None:
        """번호에 해당하는 컨트롤러 메서드 호출"""
        callbacks = list(self._callbacks.values())
        if number < len(callbacks) and not self._paused:
            callbacks[number]()
