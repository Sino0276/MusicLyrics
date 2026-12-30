"""설정의 전역 단축키 카드 — 단축키를 눌러서 바꾸기"""
from dataclasses import fields
from typing import Callable, Iterable

from PySide6.QtCore import QEvent, Qt, QTimer, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget

from src.config import HotkeyConfig
from src.i18n import tr
from src.ui.hotkeys import display_name, hotkey_from_key
from src.ui.widgets import SectionCard, set_state, text_style

# 새 단축키를 정한 뒤, 아직 누르고 있는 키로 그 동작이 실행되지 않도록 기다리는 시간
_RESUME_DELAY_MS = 800
_MODIFIER_KEYS = (Qt.Key_Control, Qt.Key_Alt, Qt.Key_Shift, Qt.Key_Meta, Qt.Key_AltGr)


class HotkeyButton(QPushButton):
    """누르면 다음에 입력하는 키 조합을 받는 버튼"""

    captured = Signal(str)            # 새 단축키. 빈 문자열이면 단축키 없음
    capturing_changed = Signal(bool)  # 입력을 기다리기 시작/끝냄
    rejected = Signal()               # 단축키로 쓸 수 없는 키를 누름

    def __init__(self, hotkey: str, parent=None):
        super().__init__(parent)
        self._hotkey = hotkey
        self._capturing = False
        self.setObjectName("hotkeyBtn")
        self.setMinimumWidth(120)
        self.clicked.connect(self._start)
        self._refresh()

    def set_hotkey(self, hotkey: str):
        self._hotkey = hotkey
        self._refresh()

    def _refresh(self):
        """현재 단축키 또는 입력 대기 표시"""
        text = tr("hk_press") if self._capturing else display_name(self._hotkey) or tr("hk_none")
        self.setText(text)
        set_state(self, "capturing", self._capturing)

    def _start(self):
        self._set_capturing(True)
        self.setFocus()

    def _set_capturing(self, capturing: bool):
        if self._capturing == capturing:
            return
        self._capturing = capturing
        self._refresh()
        self.capturing_changed.emit(capturing)

    def event(self, event):
        """입력을 기다리는 동안에는 Tab 같은 이동 키와 창 단축키도 직접 받음"""
        if self._capturing and event.type() == QEvent.ShortcutOverride:
            event.accept()
            return True
        if self._capturing and event.type() == QEvent.KeyPress:
            self._on_key(event)
            return True
        return super().event(event)

    def _on_key(self, event):
        """Esc 취소, Backspace 단축키 없음, 그 외에는 새 단축키로 사용"""
        if event.key() in _MODIFIER_KEYS:
            return   # 함께 누를 키를 기다림
        plain = event.modifiers() in (Qt.NoModifier, Qt.KeypadModifier)
        if plain and event.key() == Qt.Key_Escape:
            self._set_capturing(False)
            return
        clear = plain and event.key() == Qt.Key_Backspace
        hotkey = "" if clear else hotkey_from_key(event.nativeVirtualKey(), event.modifiers())
        if hotkey is None:
            self.rejected.emit()
            return
        self._set_capturing(False)
        self.captured.emit(hotkey)

    def focusOutEvent(self, event):
        self._set_capturing(False)
        super().focusOutEvent(event)


class HotkeyCard(SectionCard):
    """동작마다 단축키를 보여 주고 바꾸는 카드"""

    changed = Signal(str, str)        # 동작 이름, 새 단축키
    capturing_changed = Signal(bool)  # True인 동안 전역 단축키를 멈춰야 함

    def __init__(self, cfg: HotkeyConfig, unavailable: Callable[[], Iterable[str]] = tuple, parent=None):
        """unavailable: 다른 프로그램이 쓰고 있어 동작하지 않는 동작의 이름을 돌려주는 함수"""
        super().__init__(tr("section_hotkeys"), parent)
        self._cfg = cfg
        self._unavailable = unavailable
        self._buttons: dict[str, HotkeyButton] = {}
        for f in fields(cfg):
            self._add_action(f.name)

        self._resume_timer = QTimer(self)
        self._resume_timer.setSingleShot(True)
        self._resume_timer.setInterval(_RESUME_DELAY_MS)
        self._resume_timer.timeout.connect(lambda: self.capturing_changed.emit(False))

        self._lbl_message = text_style(QLabel(), "secondary", 11)
        self._lbl_message.setWordWrap(True)
        self.add_widget(self._lbl_message)
        self._show_hint()
        btn_reset = QPushButton(tr("hk_reset"))
        btn_reset.clicked.connect(self._reset)
        self.add_widget(btn_reset)

    def _add_action(self, action: str):
        """동작 이름과 단축키 버튼 한 줄"""
        button = HotkeyButton(getattr(self._cfg, action))
        button.captured.connect(lambda hotkey: self._on_captured(action, hotkey))
        button.rejected.connect(lambda: self._lbl_message.setText(tr("hk_need_modifier")))
        button.capturing_changed.connect(self._on_capturing)
        self._buttons[action] = button
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(QLabel(tr(f"hk_{action}")))
        layout.addStretch()
        layout.addWidget(button)
        self.add_widget(row)

    def _show_hint(self):
        """동작하지 않는 단축키가 있으면 알리고, 없으면 사용법 표시"""
        keys = ", ".join(display_name(getattr(self._cfg, action)) for action in self._unavailable())
        self._lbl_message.setText(tr("hotkeys_unavailable", hotkeys=keys) if keys else tr("hk_hint"))

    def _on_capturing(self, capturing: bool):
        if capturing:
            self._resume_timer.stop()
            self._lbl_message.setText(tr("hk_capture_hint"))
            self.capturing_changed.emit(True)
        else:
            self._lbl_message.setText(tr("hk_hint"))
            self._resume_timer.start()

    def _on_captured(self, action: str, hotkey: str):
        """다른 동작이 쓰는 단축키면 알리고, 아니면 적용"""
        for other in self._buttons:
            if hotkey and other != action and getattr(self._cfg, other) == hotkey:
                self._lbl_message.setText(
                    tr("hk_duplicate", hotkey=display_name(hotkey), name=tr(f"hk_{other}")))
                return
        self._apply(action, hotkey)
        if action in self._unavailable():
            self._lbl_message.setText(tr("hotkeys_unavailable", hotkeys=display_name(hotkey)))

    def _apply(self, action: str, hotkey: str):
        self.changed.emit(action, hotkey)
        self._buttons[action].set_hotkey(hotkey)

    def _reset(self):
        """모든 단축키를 처음 값으로"""
        for f in fields(HotkeyConfig):
            self._apply(f.name, f.default)
        self._show_hint()
        self._lbl_message.setText(tr("hk_hint"))
