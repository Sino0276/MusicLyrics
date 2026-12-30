"""전역 단축키 등록/변경 (Windows의 RegisterHotKey 사용).

어떤 키가 눌려 있는지는 Windows가 판단한다. 모든 키 입력을 엿보며 눌린 키를 직접 기억하는 방식
(키보드 훅)은 뗐다는 신호를 놓친 키가 하나만 있어도 모든 단축키가 멈춘다. 실제로 키 코드가 0인 키가
눌린 채로 남는 PC가 있었다(sleeeppy가 찾음, 깃허브 PR 3번). PC가 바쁠 때 Windows가 훅을 끊기도 한다.
등록한 단축키는 다른 프로그램에 전달되지 않으며, 다른 프로그램이 먼저 등록한 키는 쓸 수 없다.

동작의 이름은 HotkeyConfig의 항목 이름과 같다. 단축키가 빈 문자열이면 사용하지 않는다.
"""
import ctypes
import logging
import queue
import threading
from ctypes import wintypes
from typing import Callable

from PySide6.QtCore import QObject, Qt, Signal

from src.config import HotkeyConfig

log = logging.getLogger(__name__)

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
_MODIFIERS = {"alt": 0x1, "ctrl": 0x2, "shift": 0x4}
_NO_REPEAT = 0x4000

# 누르고 있으면 반복할 동작. 나머지는 켜고 끄기가 반복되지 않도록 한 번만 실행
_REPEATED = {"increase_size", "decrease_size", "offset_plus", "offset_minus"}

_WM_HOTKEY = 0x0312
_WM_APP = 0x8000


def display_name(hotkey: str) -> str:
    """화면에 표시할 단축키 이름 (ctrl+alt+p → Ctrl+Alt+P)"""
    return "+".join(key.title() for key in hotkey.split("+"))


def hotkey_from_key(virtual_key: int, modifiers: Qt.KeyboardModifier) -> str | None:
    """누른 키 → 단축키 문자열. 단축키로 쓸 수 없는 키면 None.

    등록한 키는 다른 프로그램에서 쓸 수 없으므로, 글자 입력을 막지 않도록 Ctrl이나 Alt를 요구한다.
    """
    name = _KEY_NAMES.get(virtual_key)
    if name is None or not modifiers & (Qt.ControlModifier | Qt.AltModifier):
        return None
    pressed = [label for flag, label in ((Qt.ControlModifier, "ctrl"), (Qt.AltModifier, "alt"),
                                         (Qt.ShiftModifier, "shift")) if modifiers & flag]
    return "+".join([*pressed, name])


def _parse(hotkey: str) -> tuple[int, int] | None:
    """단축키 문자열 → (함께 누를 키, 가상 키 코드). 알 수 없는 이름이 있으면 None"""
    *modifiers, key = hotkey.split("+")
    if key not in _KEY_CODES or not set(modifiers) <= _MODIFIERS.keys():
        return None
    return sum(_MODIFIERS[name] for name in set(modifiers)), _KEY_CODES[key]


class _Listener:
    """단축키를 등록하고 눌렸는지 기다리는 스레드.

    단축키는 등록한 스레드에만 전달되므로 등록과 해제도 이 스레드에서 실행한다.
    누를 때까지 잠들어 있어 평소에는 CPU를 쓰지 않는다.
    """

    def __init__(self, on_pressed: Callable[[int], None]):
        self._on_pressed = on_pressed
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._user32.RegisterHotKey.argtypes = (wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT)
        self._user32.UnregisterHotKey.argtypes = (wintypes.HWND, ctypes.c_int)
        self._user32.GetMessageW.argtypes = (wintypes.LPMSG, wintypes.HWND, wintypes.UINT, wintypes.UINT)
        self._user32.PostThreadMessageW.argtypes = (
            wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
        self._requests: queue.SimpleQueue = queue.SimpleQueue()
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, name="hotkeys", daemon=True)
        self._thread.start()
        self._ready.wait()

    def register(self, number: int, modifiers: int, key: int) -> bool:
        """단축키 등록. 다른 프로그램이 이미 쓰는 키면 False"""
        return self._call(lambda: bool(self._user32.RegisterHotKey(None, number, modifiers, key)))

    def unregister(self, number: int) -> None:
        self._call(lambda: self._user32.UnregisterHotKey(None, number))

    def _call(self, action: Callable):
        """스레드에서 실행하고 결과를 받음"""
        answer: queue.SimpleQueue = queue.SimpleQueue()
        self._requests.put((action, answer))
        self._user32.PostThreadMessageW(self._thread.native_id, _WM_APP, 0, 0)
        return answer.get()

    def _run(self) -> None:
        message = wintypes.MSG()
        self._user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 0)   # 메시지를 받을 수 있게 준비
        self._ready.set()
        while self._user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            if message.message == _WM_HOTKEY:
                self._on_pressed(message.wParam)
            elif message.message == _WM_APP:
                action, answer = self._requests.get()
                answer.put(action())


class _HotkeyBridge(QObject):
    """단축키 스레드 → Qt 메인 스레드 전달. 받는 쪽은 메인 스레드의 이벤트 루프에서 실행된다"""
    fired = Signal(int)  # 동작 번호


class HotkeyManager:
    """설정된 전역 단축키를 컨트롤러 메서드에 연결"""

    def __init__(self, cfg: HotkeyConfig):
        self._cfg = cfg
        self._callbacks: dict[str, Callable] = {}   # 동작 이름 → 실행할 메서드
        self._registered: set[str] = set()          # 등록된 동작 이름
        self._paused = False
        self._listener: _Listener | None = None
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
        self._listener = self._listener or _Listener(self._bridge.fired.emit)
        self._register_missing()
        for action in self.unavailable():
            log.warning("단축키를 등록할 수 없음: %s = %s", action, getattr(self._cfg, action))

    def unregister_all(self) -> None:
        self._release_all()
        self._callbacks.clear()

    def change(self, action: str, hotkey: str) -> None:
        """동작의 단축키를 바꿔 바로 적용. 빈 문자열이면 단축키 없음"""
        self._release(action)
        setattr(self._cfg, action, hotkey)
        self._register_missing()   # 이 동작이 쓰던 키를 기다리던 다른 동작도 함께 등록

    def unavailable(self) -> list[str]:
        """다른 프로그램이 쓰고 있어 등록하지 못한 동작"""
        return [action for action in self._callbacks
                if getattr(self._cfg, action) and action not in self._registered]

    def set_paused(self, paused: bool) -> None:
        """설정에서 새 단축키를 누르는 동안 기존 단축키를 해제. 등록한 키는 설정 창에 전달되지 않기 때문"""
        self._paused = paused
        if paused:
            self._release_all()
        else:
            self._register_missing()

    def _register_missing(self) -> None:
        """아직 등록하지 않은 단축키를 모두 등록"""
        for number, action in enumerate(self._callbacks):
            parsed = _parse(getattr(self._cfg, action))
            if parsed is None or action in self._registered:
                continue
            modifiers, key = parsed
            if self._listener.register(number, modifiers | (0 if action in _REPEATED else _NO_REPEAT), key):
                self._registered.add(action)

    def _release(self, action: str) -> None:
        if action in self._registered:
            self._listener.unregister(list(self._callbacks).index(action))
            self._registered.remove(action)

    def _release_all(self) -> None:
        for action in list(self._registered):
            self._release(action)

    def _dispatch(self, number: int) -> None:
        """메인 스레드에서 실행 — 실제 컨트롤러 메서드 호출"""
        if number < len(self._callbacks) and not self._paused:
            list(self._callbacks.values())[number]()
