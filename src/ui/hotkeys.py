"""전역 단축키 등록/해제 (keyboard 라이브러리 사용).

keyboard 라이브러리의 콜백은 OS 레벨 스레드에서 실행된다.
Qt 위젯은 메인 스레드에서만 조작해야 하므로, HotkeyBridge(QObject)의
Signal을 경유해 Qt 이벤트 루프로 마샬링한다.
"""
from typing import Callable
import keyboard
from PySide6.QtCore import QObject, Signal

from src.config import HotkeyConfig


def display_name(hotkey: str) -> str:
    """화면에 표시할 단축키 이름 (ctrl+alt+p → Ctrl+Alt+P)"""
    return "+".join(key.capitalize() for key in hotkey.split("+"))


class _HotkeyBridge(QObject):
    """keyboard 스레드 → Qt 메인 스레드 마샬링 브리지.

    Signal.emit()은 스레드 안전하며, 수신 슬롯은 QueuedConnection으로
    메인 스레드의 이벤트 루프에서 실행된다.
    """
    fired = Signal(str)  # hotkey 문자열 전달


class HotkeyManager:
    """설정된 전역 단축키를 컨트롤러 메서드에 연결"""

    def __init__(self, cfg: HotkeyConfig):
        self._cfg = cfg
        self._registered: list[str] = []
        self._callbacks: dict[str, Callable] = {}
        # 메인 스레드에서 생성되므로 슬롯도 메인 스레드에서 실행됨
        self._bridge = _HotkeyBridge()
        self._bridge.fired.connect(self._dispatch)

    def register_all(self, controller) -> None:
        """컨트롤러의 메서드와 단축키를 연결"""
        bindings = {
            self._cfg.toggle_overlay: controller.toggle_overlay,
            self._cfg.lock_position: controller.toggle_click_through,
            self._cfg.increase_size: controller.increase_font_size,
            self._cfg.decrease_size: controller.decrease_font_size,
            self._cfg.offset_plus: lambda: controller.adjust_offset(+100),
            self._cfg.offset_minus: lambda: controller.adjust_offset(-100),
            self._cfg.choose_lyrics: controller.choose_current_lyrics,
        }
        for hotkey, callback in bindings.items():
            self._register(hotkey, callback)

    def _register(self, hotkey: str, callback: Callable) -> None:
        try:
            # keyboard 콜백은 별도 스레드 → Signal emit만 수행 (Qt 호출 없음)
            keyboard.add_hotkey(hotkey, lambda hk=hotkey: self._bridge.fired.emit(hk))
            self._callbacks[hotkey] = callback
            self._registered.append(hotkey)
        except Exception:
            pass

    def _dispatch(self, hotkey: str) -> None:
        """메인 스레드에서 실행 — 실제 컨트롤러 메서드 호출"""
        cb = self._callbacks.get(hotkey)
        if cb:
            cb()

    def unregister_all(self) -> None:
        for hk in self._registered:
            try:
                keyboard.remove_hotkey(hk)
            except Exception:
                pass
        self._registered.clear()
        self._callbacks.clear()

    def update_hotkey(self, old: str, new: str, callback: Callable) -> None:
        """단축키 변경 시 재등록"""
        try:
            keyboard.remove_hotkey(old)
            self._registered.remove(old)
            self._callbacks.pop(old, None)
        except Exception:
            pass
        self._register(new, callback)
