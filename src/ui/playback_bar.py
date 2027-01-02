"""재생 조작 버튼 — 이전 곡, 재생·일시정지, 다음 곡, 반복"""
from dataclasses import astuple

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QHBoxLayout, QWidget

from src.i18n import tr
from src.media.base import PlaybackControls, RepeatMode
from src.ui import theme
from src.ui.icons import paint_icon
from src.ui.widgets import IconButton, show_checked

_PLAY_SIZE = 40
_ICON_SIZE = 20
_LOST_MS = 500   # 할 수 없게 된 조작의 버튼을 흐리게 하기까지 기다리는 시간


class _PlayButton(IconButton):
    """가장 자주 쓰는 재생 버튼. 글자색으로 채운 원에 바탕색 아이콘"""

    def paintEvent(self, _event):
        colors = theme.colors()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        area = QRectF(self.rect())
        fill = QColor(colors.text if self.isEnabled() else colors.dim)
        if self.isEnabled() and (self.isDown() or self.underMouse()):
            fill.setAlphaF(0.7 if self.isDown() else 0.85)
        p.setPen(Qt.NoPen)
        p.setBrush(fill)
        p.drawEllipse(area)
        if self.hasFocus():   # 키보드로 옮겨 왔을 때 보이는 안쪽 테두리
            p.setPen(QColor(colors.background))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(area.adjusted(3, 3, -3, -3))
        paint_icon(p, area, self._icon, colors.background, self._icon_size)


class PlaybackBar(QWidget):
    """버튼을 누르면 신호만 보내고, 모양은 플레이어가 알려 준 상태를 따름"""
    toggle_clicked = Signal()
    previous_clicked = Signal()
    next_clicked = Signal()
    repeat_clicked = Signal(object)   # 바꿀 상태 (RepeatMode)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._is_playing = True
        self._repeat = RepeatMode.OFF
        self.btn_previous = IconButton("previous", "", icon_size=_ICON_SIZE)
        self.btn_toggle = _PlayButton("pause", "", _PLAY_SIZE, _ICON_SIZE)
        self.btn_next = IconButton("next", "", icon_size=_ICON_SIZE)
        self.btn_repeat = IconButton("repeat", "", icon_size=_ICON_SIZE)
        self.btn_repeat.setCheckable(True)
        self.btn_previous.clicked.connect(self.previous_clicked)
        self.btn_toggle.clicked.connect(self.toggle_clicked)
        self.btn_next.clicked.connect(self.next_clicked)
        self.btn_repeat.toggled.connect(self._on_repeat_clicked)

        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        for button in (self.btn_previous, self.btn_toggle, self.btn_next, self.btn_repeat):
            row.addWidget(button)
        row.addStretch()
        self._controls = PlaybackControls()
        self._lost_timer = QTimer(self)   # 곡이 바뀌는 순간에는 잠깐 아무 조작도 받지 않는다고 알려 옴
        self._lost_timer.setSingleShot(True)
        self._lost_timer.setInterval(_LOST_MS)
        self._lost_timer.timeout.connect(self._show_controls)
        self._show_controls()
        self.retranslate()

    def set_playing(self, playing: bool):
        """재생 중이면 일시정지 버튼, 멈췄으면 재생 버튼"""
        self._is_playing = playing
        self.btn_toggle.set_icon("pause" if playing else "play", tr("play_pause" if playing else "play_resume"))

    def set_controls(self, controls: PlaybackControls):
        """플레이어가 받아 주는 조작. 할 수 없게 된 것은 잠시 기다려, 버튼이 깜빡이거나 키보드 초점을 잃지 않게 함"""
        before, self._controls = self._controls, controls
        if any(had and not has for had, has in zip(astuple(before), astuple(controls))):
            self._lost_timer.start()
        elif not self._lost_timer.isActive() or all(astuple(controls)):
            self._show_controls()

    def _show_controls(self):
        """할 수 없는 조작의 버튼은 누를 수 없게 함. 켜 둔 반복은 언제든 끌 수 있음"""
        self._lost_timer.stop()
        controls = self._controls
        self.btn_toggle.setEnabled(controls.toggle)
        self.btn_previous.setEnabled(controls.previous)
        self.btn_next.setEnabled(controls.next)
        self.btn_repeat.setEnabled(controls.repeat or self._repeat is not RepeatMode.OFF)

    def set_repeat(self, mode: RepeatMode):
        """지금의 반복 상태. 플레이어에서 바꿨을 때도 따름"""
        if mode is not self._repeat:
            self._repeat = mode
            self._show_controls()
        show_checked(self.btn_repeat, mode is not RepeatMode.OFF)
        self.btn_repeat.set_icon("repeat_one" if mode is RepeatMode.ONE else "repeat", tr(f"repeat_{mode.value}"))

    def _on_repeat_clicked(self):
        """꺼짐 → 전체(지원하면) → 한 곡 → 꺼짐. 버튼의 모양은 플레이어가 바뀌었다고 알려 오면 바꿈"""
        steps = [RepeatMode.OFF, *([RepeatMode.ALL] if self._controls.repeat_all else []), RepeatMode.ONE]
        following = steps[(steps.index(self._repeat) + 1) % len(steps)] if self._repeat in steps else RepeatMode.ONE
        self.set_repeat(self._repeat)   # 누르면 Qt가 켜짐 표시를 먼저 바꾸므로 되돌림
        self.repeat_clicked.emit(following)

    def retranslate(self):
        """언어를 바꿨을 때 버튼 이름 갱신"""
        self.set_playing(self._is_playing)
        self.btn_previous.set_name(tr("play_previous"))
        self.btn_next.set_name(tr("play_next"))
        self.set_repeat(self._repeat)
