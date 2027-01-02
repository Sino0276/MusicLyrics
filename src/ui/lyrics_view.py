"""가사 표시 위젯 — 오버레이, 재생 중 화면, 테마 미리 보기가 함께 사용.

- 전체 가사를 그리고 현재 줄을 가운데로 따라감
- 줄이 바뀌면 스크롤·색·크기를 함께 움직임 (LyricsStyle.motion이 0이면 바로 바꿈)
- 이어지는 가사가 있는 위아래 끝은 흐리게 (LyricsStyle.fade)
- 마우스 휠로 넘겨 보면 따라가기를 멈추고 "현재로" 버튼 표시
- load(pick_lines=True)로 띄운 가사는 줄을 누를 수 있음 (line_clicked, line_double_clicked)

모든 줄은 현재 줄 크기로 자리를 잡고 나머지 줄은 줄여서 그린다. 줄이 바뀌어도
높이와 줄바꿈이 그대로라 움직이는 동안 글자가 튀지 않는다.

큰 창에서도 가볍도록, 줄마다 그려 둔 그림을 옮기기만 하고(강조가 바뀌는 줄만 새로 그림)
움직이는 동안에는 글자가 있는 세로 띠만 다시 칠한다.
"""
import time
from dataclasses import dataclass, field
from math import ceil, floor

from PySide6.QtCore import (
    QEasingCurve, QEvent, QPoint, QPointF, QRect, QRectF, QSizeF, Qt, QTimer, QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QPixmap
from PySide6.QtWidgets import QPushButton, QWidget

from src.config import OverlayConfig, ThemeConfig
from src.i18n import tr
from src.sync.engine import LyricState
from src.ui import fonts
from src.ui.overlay_colors import OutlineEffect, OverlayColors, css, draw_outlined

_EDGE = 8           # 첫 줄 위와 마지막 줄 아래의 여백
_SIDE = 8           # 좌우 여백. 강하게 움직일 때 커진 글자가 잘리지 않게 함
_LINE_PAD = 4       # 줄 위아래의 여백
_MAX_GAP = 200      # 설정 파일을 잘못 고쳐도 가사가 보이게 하는 간격의 한도
_WHEEL_STEP = 60    # 마우스 휠 한 칸에 넘기는 높이
_FADE_RATIO = 0.25  # 위아래 끝에서 흐리게 할 높이 (위젯 높이에 대한 비율)
_DEEP_FADE_RATIO = 0.40   # 강하게 흐릴 때의 높이
# 흐리게 할 때의 투명도 (바깥 끝에서의 거리, 진하기). 강하게는 현재 줄에서 멀어질수록 빠르게 사라짐
_FADE_STOPS = ((0, 0), (1, 1))
_DEEP_FADE_STOPS = ((0, 0), (0.25, 0.10), (0.6, 0.45), (1, 1))
_LEVEL_STEPS = 24   # 줄의 강조가 한 단계(보통 → 앞뒤 줄 → 현재 줄) 바뀔 때의 중간 장면 수
_MAX_SCALE = 1.03   # 강하게 움직일 때 글자가 커지는 최대 비율
_SPRITE_MARGIN = 6  # 줄 그림의 여백. 외곽선과 커진 글자가 잘리지 않게 함
_CLICK_WAIT_MS = 300  # 한 번 누른 것인지 정하기 전에 두 번째 누르기를 기다리는 시간
_FLAGS = Qt.AlignHCenter | Qt.AlignVCenter | Qt.TextWordWrap


# 현재 줄의 발음과 번역을 칠하는 방법 → (발음, 번역)의 색. 이름은 locales의 emphasis_<이름>
EMPHASES = {
    "tinted": lambda colors: (colors.highlight(0.60), colors.text(0.58)),
    "text": lambda colors: (colors.text(0.62), colors.text(0.86)),
    "all": lambda colors: (colors.highlight(0.70), colors.highlight(0.85)),
}


@dataclass
class LyricsStyle:
    """가사를 그리는 모양"""
    theme: ThemeConfig = field(default_factory=ThemeConfig)
    font_size: int = 18
    font_family: str = ""         # 비어 있으면 창의 글꼴
    font_weight: str = "current"  # regular: 모두 보통, current: 현재 줄만 굵게, bold: 모두 굵게
    line_gap: int = 2 * _LINE_PAD  # 줄과 줄 사이의 간격
    row_gap: int = 0              # 한 줄의 가사, 발음, 번역 사이의 간격
    emphasis: str = "tinted"      # 현재 줄의 색 (EMPHASES)
    motion: int = 0               # 애니메이션 강도 (1~100). 0이면 끔
    fade: bool = False            # 이어지는 가사가 있는 위아래 끝을 흐리게
    deep_fade: bool = False       # 흐리게 할 때 더 넓고 강하게 (높이가 넉넉한 재생 중 화면)

    @classmethod
    def from_config(cls, cfg: OverlayConfig, **changes) -> "LyricsStyle":
        """오버레이 설정의 모양. changes는 다르게 쓸 항목"""
        values = dict(theme=cfg.theme, font_size=cfg.font_size, font_family=cfg.font_family,
                      font_weight=cfg.font_weight, motion=motion_of(cfg), fade=cfg.edge_fade,
                      line_gap=cfg.line_gap, row_gap=cfg.row_gap, emphasis=cfg.emphasis)
        return cls(**{**values, **changes})


def motion_of(cfg: OverlayConfig) -> int:
    """설정에서 정한 애니메이션 강도. 꺼져 있으면 0"""
    return max(1, min(100, int(cfg.animation_strength))) if cfg.line_animation else 0


def motion_duration(motion: int) -> int:
    """강도에 따른 움직임 시간 (ms). 약하면 짧게, 강하면 길게"""
    return 100 + 5 * motion


def motion_curve(motion: int) -> QEasingCurve:
    """강도에 따른 움직임. 절반을 넘으면 목표를 살짝 지나쳤다가 돌아옴"""
    curve = QEasingCurve(QEasingCurve.OutBack)
    curve.setOvershoot(max(0, motion - 50) / 50 * 1.7)
    return curve


@dataclass
class _Line:
    """가사 한 줄과 화면에서 차지하는 자리"""
    text: str
    pron: str = ""
    trans: str = ""
    top: float = 0
    text_height: float = 0
    pron_height: float = 0
    trans_height: float = 0
    row_gap: float = 0   # 가사, 발음, 번역 사이의 간격
    width: float = 0   # 가장 긴 글의 너비

    @property
    def height(self) -> float:
        gaps = self.row_gap * (bool(self.pron) + bool(self.trans))
        return self.text_height + self.pron_height + self.trans_height + gaps + 2 * _LINE_PAD


class LyricsView(QWidget):
    line_clicked = Signal(int)         # 한 번 누른 줄의 번호
    line_double_clicked = Signal(int, float)  # 두 번 누른 줄의 번호, 처음 누른 뒤 지난 시간(초)
    pick_lines_changed = Signal(bool)  # 줄을 누를 수 있는지

    def __init__(self, style: LyricsStyle | None = None, parent=None):
        super().__init__(parent)
        self._lines: list[_Line] = []
        self._message: tuple[str, str, str] | None = None   # 가사 대신 표시할 안내 (글, 종류, 덧붙일 글)
        self._current = -1
        self._progress: float | None = None   # 싱크 없는 가사의 어림 위치 (0~1)
        self._synced = True
        self._tracking = True
        self._content_height = 0.0
        self._scroll = 0.0
        self._levels: dict[int, float] = {}   # 줄의 강조 정도. 2: 현재 줄, 1: 앞뒤 줄, 없으면 0
        self._sprites: dict[int, tuple] = {}  # 줄 번호 → 그려 둔 그림 (_visible_sprites)
        self._painted = QRect()               # 마지막으로 가사를 그린 세로 띠
        self._fade = (0.0, 0.0)               # 위와 아래에서 흐리게 할 수 있는 높이

        self._pick_lines = False
        self._mouse_y: float | None = None    # 줄을 고르는 마우스의 높이. 밖에 있으면 None
        self._pressed_line = -1               # 눌렀지만 한 번인지 두 번인지 아직 모르는 줄
        self._pressed_at = 0.0
        self._click_timer = QTimer(self)
        self._click_timer.setSingleShot(True)
        self._click_timer.setInterval(_CLICK_WAIT_MS)
        self._click_timer.timeout.connect(self._on_click)

        self._start = self._goal = (0.0, {}, self._fade)  # 움직임의 처음과 끝 (스크롤, 강조 정도, 흐리게 할 높이)
        self._curve = QEasingCurve()
        self._animation = QVariantAnimation(self)
        self._animation.setStartValue(0.0)
        self._animation.setEndValue(1.0)
        self._animation.valueChanged.connect(self._on_frame)

        self._btn_back = QPushButton(self)
        self._btn_back.setFixedSize(96, 24)
        self._btn_back.setCursor(Qt.PointingHandCursor)
        self._btn_back.clicked.connect(self.resume_tracking)
        self._btn_back.hide()
        self.set_style(style or LyricsStyle())

    # ── 모양 ─────────────────────────────────────────────────────────────

    def set_style(self, style: LyricsStyle):
        """색·글꼴·움직임을 바꿈. 표시 중인 내용은 유지"""
        self._style = style
        self._colors = colors = OverlayColors(style.theme)
        # 강조 정도 0, 1, 2에서의 색. 발음과 번역은 현재 줄만 다름
        self._text_colors = (colors.text(0.27), colors.text(0.50), colors.highlight())
        pron, trans = EMPHASES.get(style.emphasis, EMPHASES["tinted"])(colors)
        self._pron_colors = (colors.text(0.32), colors.text(0.32), pron)
        self._trans_colors = (colors.text(0.30), colors.text(0.30), trans)
        # 싱크 없는 가사는 강조할 줄이 없어 모든 줄을 읽기 쉬운 색으로 그림 (가사, 발음, 번역)
        self._plain_colors = (colors.text(0.72), colors.text(0.55), colors.text(0.55))
        size = style.font_size
        self._scales = (max(10, size - 3) / size, max(10, size - 2) / size, 1.0)
        self._max_scale = _MAX_SCALE * max(self._scales)
        self._curve = motion_curve(style.motion)
        self._animation.setDuration(motion_duration(style.motion))
        self._btn_back.setGraphicsEffect(
            OutlineEffect(colors.outline(), self._btn_back) if colors.see_through else None)
        self._btn_back.setStyleSheet(
            f"QPushButton {{"
            f"  background: {css(colors.highlight(0.15))}; color: {css(colors.highlight())};"
            f"  border: 1px solid {css(colors.highlight(0.4))}; border-radius: 12px;"
            f"  font-size: 12px; min-height: 0; padding: 0 8px;"
            f"}}"
            f"QPushButton:hover {{ background: {css(colors.highlight(0.30))}; }}")
        self._relayout()

    def _font(self, size: float, bold: bool = False, text: str = "") -> QFont:
        """직접 고른 글꼴이 없으면 기본 글꼴. 표시할 글(text)이 일본어면 일본어 글꼴"""
        font = QFont(self.font())
        if self._style.font_family:
            font = fonts.chosen(font, self._style.font_family)
        else:
            font = fonts.for_text(font, text)
        font.setPointSizeF(size)
        font.setBold(bold)
        return font

    def _fonts(self) -> tuple[QFont, QFont, QFont, QFont]:
        """현재 줄, 나머지 줄, 발음, 번역의 글꼴"""
        size, weight = self._style.font_size, self._style.font_weight
        everything = weight == "bold"
        # 한자만 있는 줄도 앞뒤 줄과 같은 글꼴로 보이도록 가사 전체로 정함
        text = "".join(line.text for line in self._lines)
        return (self._font(size, weight != "regular", text), self._font(size, everything, text),
                self._font(max(9, size - 4), everything), self._font(max(9, size - 3), everything))

    # ── 내용 ─────────────────────────────────────────────────────────────

    def load(self, texts: list[str], pick_lines: bool = False):
        """가사 전체를 표시. 비어 있으면 음표만 표시. pick_lines면 줄을 누를 수 있음"""
        self._reset()
        self._set_pick_lines(pick_lines)
        self._lines = [_Line(text) for text in texts]
        self._message = None if texts else ("♫", "accent", "")
        self._relayout()

    def show_message(self, text: str, kind: str = "accent", hint: str = ""):
        """가사 대신 가운데에 안내 표시 (kind: accent, muted, error). hint는 아래에 작게 표시"""
        self._reset()
        self._message = (text, kind, hint)
        self.update()

    def clear(self):
        """아무것도 표시하지 않음"""
        self._reset()
        self.update()

    def set_translations(self, translations: list[tuple]):
        """줄마다 (발음, 번역)을 붙임. 없으면 None"""
        for line, (pron, trans) in zip(self._lines, translations):
            line.pron, line.trans = (pron or "").strip(), (trans or "").strip()
        self._relayout()

    def message(self) -> str:
        """가사 대신 표시 중인 안내. 없으면 빈 문자열"""
        return "\n".join(filter(None, (self._message[0], self._message[2]))) if self._message else ""

    def has_lyrics(self) -> bool:
        return bool(self._lines)

    def _reset(self):
        """이전 곡의 내용과 위치를 비움"""
        self._animation.stop()
        self._lines, self._message = [], None
        self._sprites.clear()
        self._current, self._progress, self._synced = -1, None, True
        self._levels, self._scroll, self._fade = {}, 0.0, (0.0, 0.0)
        self._set_tracking(True)
        self._set_pick_lines(False)
        self._take_pressed()

    # ── 줄 누르기 ────────────────────────────────────────────────────────

    def _set_pick_lines(self, enabled: bool):
        if enabled != self._pick_lines:
            self._pick_lines = enabled
            self._mouse_y = None
            self.setMouseTracking(enabled)
            self.unsetCursor()
            self.pick_lines_changed.emit(enabled)

    def _pointed_line(self) -> int:
        """마우스가 가리키는 줄. 누를 수 없거나 글자가 없는 줄이면 -1"""
        if not self._pick_lines or self._mouse_y is None:
            return -1
        y = self._mouse_y + self._scroll
        return next((i for i, line in enumerate(self._lines)
                     if line.top <= y < line.top + line.height and line.text.strip()), -1)

    def _point_at(self, y: float | None):
        """마우스를 따라 누를 줄을 표시"""
        before, self._mouse_y = self._pointed_line(), y
        after = self._pointed_line()
        if after != before:
            self.setCursor(Qt.PointingHandCursor) if after >= 0 else self.unsetCursor()
            self.update()

    def _press(self, index: int):
        """줄을 누름. 두 번째 누르기가 오는지 잠시 기다림"""
        self._pressed_line, self._pressed_at = index, time.monotonic()
        self._click_timer.start()
        self.update()

    def _take_pressed(self) -> int:
        """기다리던 줄을 꺼냄. 없으면 -1"""
        self._click_timer.stop()
        index, self._pressed_line = self._pressed_line, -1
        self.update()
        return index

    def _on_click(self):
        """두 번째 누르기가 오지 않아 한 번 누른 것으로 정함"""
        self.line_clicked.emit(self._take_pressed())
        self.resume_tracking()

    def _paint_pointed(self, painter: QPainter):
        """가리키는 줄의 옅은 배경. 누른 줄은 더 진하게 해 바로 반응한 것이 보이게 함"""
        pressed = self._pressed_line >= 0
        index = self._pressed_line if pressed else self._pointed_line()
        if index < 0:
            return
        line = self._lines[index]
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(self._colors.text(0.16 if pressed else 0.08))
        painter.drawRoundedRect(QRectF(0, line.top - self._scroll, self.width(), line.height), 8, 8)

    # ── 현재 줄 따라가기 ─────────────────────────────────────────────────

    def update_state(self, state: LyricState):
        """재생 위치에 맞는 줄로 이동. 바뀐 것이 없으면 건너뜀"""
        if state.is_synced != self._synced:
            self._synced, self._progress = state.is_synced, state.progress
            self._sprites.clear()   # 색이 모두 바뀜
            self._move()
            self.update()
        elif state.line_index != self._current:
            self._current, self._progress = state.line_index, state.progress
            self._move(animate=True)
        elif state.progress != self._progress:
            self._progress = state.progress
            self._move()

    def resume_tracking(self):
        """넘겨 보기를 끝내고 현재 줄로 돌아감"""
        self._set_tracking(True)
        self._move(animate=True)

    def _set_tracking(self, tracking: bool):
        """따라가기 여부. 멈춘 동안에만 "현재로" 버튼 표시"""
        self._tracking = tracking
        if not tracking:
            self._btn_back.setText(tr("overlay_back"))
        self._btn_back.setVisible(not tracking)

    def _target_scroll(self) -> float:
        """현재 줄이 가운데에 오는 위치. 싱크 없는 가사는 진행률만큼 내림"""
        room = self._content_height - self.height()
        if room <= 0:
            return room / 2   # 모두 보이면 가운데에 배치
        if self._progress is not None:
            return round(self._progress * room)
        if not 0 <= self._current < len(self._lines):
            return 0
        line = self._lines[self._current]
        spare = max(0, self.height() - line.height)   # 창보다 큰 줄은 가사부터 보이게 위를 맞춤
        return round(max(0, min(room, line.top - spare / 2)))

    def _fade_room(self, scroll: float) -> tuple[float, float]:
        """위아래에서 흐리게 할 수 있는 높이. 따라가는 동안에는 현재 줄을 가리지 않게 함"""
        if not self._style.fade:
            return 0.0, 0.0
        most = self.height() * (_DEEP_FADE_RATIO if self._style.deep_fade else _FADE_RATIO)
        if not self._tracking or not 0 <= self._current < len(self._lines):
            return most, most
        line = self._lines[self._current]
        above, below = line.top - scroll, scroll + self.height() - line.top - line.height
        return max(0.0, min(most, above)), max(0.0, min(most, below))

    def _move(self, animate: bool = False):
        """현재 줄을 강조하고 그 위치로 이동"""
        levels = {}
        if 0 <= self._current < len(self._lines):
            levels = {self._current - 1: 1.0, self._current: 2.0, self._current + 1: 1.0}
        scroll = self._target_scroll() if self._tracking else self._scroll
        fade = self._fade_room(scroll)
        self._animation.stop()
        # 보이지 않거나 멀리 건너뛸 때는 움직이는 과정이 의미가 없으므로 바로 이동
        if (animate and self._style.motion > 0 and self.isVisible()
                and abs(scroll - self._scroll) <= self.height()):
            self._start = (self._scroll, self._levels, self._fade)
            self._goal = (scroll, levels, fade)
            self._animation.start()
        elif (scroll, levels, fade) != (self._scroll, self._levels, self._fade):
            self._scroll, self._levels, self._fade = scroll, levels, fade
            self._update_lines()

    def _on_frame(self, time: float):
        """움직이는 동안의 한 장면"""
        ratio = self._curve.valueForProgress(time) if time < 1 else 1.0
        (scroll, levels, fade), (goal_scroll, goal_levels, goal_fade) = self._start, self._goal
        before = self._frame_key()
        if self._tracking:   # 움직이는 도중에 휠을 돌리면 스크롤은 그대로 둠
            self._scroll = scroll + (goal_scroll - scroll) * ratio
            self._fade = tuple(a + (b - a) * min(1.0, ratio) for a, b in zip(fade, goal_fade))
        if time >= 1:
            self._levels = goal_levels
        else:
            self._levels = {
                i: round((levels.get(i, 0.0) + (goal_levels.get(i, 0.0) - levels.get(i, 0.0)) * ratio)
                         * _LEVEL_STEPS) / _LEVEL_STEPS
                for i in levels.keys() | goal_levels.keys()}
        if self._frame_key() != before:   # 끝날 무렵에는 거의 멈춰 있어 같은 장면이 이어짐
            self._update_lines()

    def _update_lines(self):
        """가사가 있던 곳과 옮겨 갈 곳만 다시 그림. 가리키는 줄의 배경은 끝까지 이어지므로 모두 다시 그림"""
        if self._pick_lines and (self._mouse_y is not None or self._pressed_line >= 0):
            self.update()
        else:
            self.update(self._band().united(self._painted))

    def _frame_key(self) -> tuple:
        """화면에 보이는 모습을 정하는 값. 같으면 다시 그릴 필요가 없음"""
        return self._snap(self._scroll), self._levels, tuple(map(self._snap, self._fade))

    # ── 배치와 그리기 ────────────────────────────────────────────────────

    def _relayout(self):
        """줄마다 높이를 재서 자리를 정하고 현재 줄에 다시 맞춤"""
        area = QRectF(0, 0, self._text_width(), 100000)
        self._line_fonts = self._fonts()
        self._sprites.clear()
        main, _, pron, trans = (QFontMetricsF(font) for font in self._line_fonts)

        def _size(metrics: QFontMetricsF, text: str) -> QSizeF:
            return metrics.boundingRect(area, int(_FLAGS), text).size() if text else QSizeF(0, 0)

        row_gap = max(0, min(_MAX_GAP, self._style.row_gap))
        between = max(0, min(_MAX_GAP, self._style.line_gap) - 2 * _LINE_PAD)   # 줄마다 이미 있는 여백은 뺌
        top = _EDGE
        for line in self._lines:
            line.top, line.row_gap = top, row_gap
            sizes = _size(main, line.text or " "), _size(pron, line.pron), _size(trans, line.trans)
            line.text_height, line.pron_height, line.trans_height = (ceil(size.height() / 4) * 4 for size in sizes)
            line.width = max(size.width() for size in sizes)
            top += line.height + between
        self._content_height = top - (between if self._lines else 0) + _EDGE
        self._move()
        self.update()

    def _text_width(self) -> int:
        return max(1, self.width() - 2 * _SIDE)

    def paintEvent(self, _event):
        painter = QPainter(self)
        if self._message:
            self._paint_message_layer(painter)
        elif self._lines:
            self._paint_pointed(painter)
            self._paint_lines(painter)
        painter.end()

    def _snap(self, value: float) -> float:
        """화면 배율이 125%처럼 딱 떨어지지 않아도 글자가 번지지 않도록 실제 픽셀에 맞춤"""
        ratio = self.devicePixelRatioF()
        return round(value * ratio) / ratio

    def _fade_heights(self) -> tuple[float, float]:
        """지금 위아래에서 흐리게 할 높이. 그쪽에 이어지는 가사가 없으면 0"""
        hidden_below = self._content_height - self.height() - self._scroll
        return max(0.0, min(self._fade[0], self._scroll)), max(0.0, min(self._fade[1], hidden_below))

    def _visible(self) -> list[int]:
        """화면에 걸쳐 있는 줄 번호"""
        return [i for i, line in enumerate(self._lines)
                if line.top + line.height > self._scroll and line.top < self._scroll + self.height()]

    def _band(self) -> QRect:
        """보이는 글자가 차지하는 세로 띠. 큰 창에서도 글자가 있는 곳만 다시 칠하기 위함"""
        width = max((self._lines[i].width for i in self._visible()), default=0.0)
        width = min(self.width(), int(width * self._max_scale) + 2 * _SPRITE_MARGIN + 2)
        return QRect((self.width() - width) // 2, 0, width, self.height())

    def _paint_lines(self, painter: QPainter):
        """보이는 줄을 그림. 흐리게 할 위아래만 따로 그려서 합침"""
        sprites = [(QPointF(x, self._snap(y - self._scroll)), picture)
                   for x, y, picture in self._visible_sprites()]
        self._painted = self._band()
        top, bottom = map(self._snap, self._fade_heights())
        height = self.height()
        painter.save()
        painter.setClipRect(QRectF(0, top, self.width(), height - top - bottom))
        for position, picture in sprites:
            painter.drawPixmap(position, picture)
        painter.restore()
        for start, end, solid in ((0, top, top), (height - bottom, height, height - bottom)):
            if end > start:
                self._paint_edge(painter, sprites, start, end, solid)

    def _paint_edge(self, painter: QPainter, sprites: list, start: float, end: float, solid: float):
        """start~end 높이를 바깥으로 갈수록 투명하게 그림 (solid 쪽이 또렷함).
        창에 바로 흐리게 하면 뒤의 배경까지 흐려지므로 따로 그림"""
        band = self._painted
        origin = QPointF(self._snap(band.x()), start)
        layer = self._blank(band.width(), end - start)
        inner = QPainter(layer)
        for position, picture in sprites:
            inner.drawPixmap(position - origin, picture)
        inner.setCompositionMode(QPainter.CompositionMode_DestinationIn)
        gradient = QLinearGradient(0, (start if solid == end else end) - start, 0, solid - start)
        for place, strength in _DEEP_FADE_STOPS if self._style.deep_fade else _FADE_STOPS:
            gradient.setColorAt(place, QColor.fromRgbF(0, 0, 0, strength))
        inner.fillRect(QRectF(0, 0, band.width() + 1, end - start + 1), gradient)
        inner.end()
        painter.drawPixmap(origin, layer)

    def _blank(self, width: float, height: float) -> QPixmap:
        """투명한 그림"""
        ratio = self.devicePixelRatioF()
        picture = QPixmap(max(1, ceil(width * ratio)), max(1, ceil(height * ratio)))
        picture.setDevicePixelRatio(ratio)
        picture.fill(Qt.transparent)
        return picture

    def _visible_sprites(self) -> list[tuple[float, float, QPixmap]]:
        """보이는 줄마다 (왼쪽, 위, 그림). 강조 정도가 그대로인 줄은 앞서 그린 것을 다시 사용"""
        ratio = self.devicePixelRatioF()
        used = {}
        for i in self._visible():
            key = (self._levels.get(i, 0.0), ratio)
            cached = self._sprites.get(i)
            used[i] = cached if cached and cached[0] == key else (key, self._draw_sprite(self._lines[i], key[0]))
        self._sprites = used   # 화면을 벗어난 줄은 버림
        return [sprite for _, sprite in used.values()]

    def _draw_sprite(self, line: _Line, level: float) -> tuple[float, float, QPixmap]:
        """줄 하나를 외곽선까지 넣어 그림"""
        width = min(line.width * self._max_scale, self._text_width()) + 2 * _SPRITE_MARGIN
        x = self._snap((self.width() - width) / 2)
        y = floor(line.top) - _SPRITE_MARGIN
        picture = self._blank(width, line.height + 2 * _SPRITE_MARGIN + 1)
        painter = QPainter(picture)
        painter.setRenderHint(QPainter.TextAntialiasing)
        painter.translate(-x, -y)
        self._paint_line(painter, line, level, self._line_fonts)
        painter.end()
        return x, y, self._outlined(picture) if self._colors.see_through else picture

    def _outlined(self, plain: QPixmap) -> QPixmap:
        """그림에 외곽선을 넣음"""
        size = plain.deviceIndependentSize()
        picture = self._blank(size.width(), size.height())
        painter = QPainter(picture)
        draw_outlined(painter, QPoint(), plain, self._colors.outline())
        painter.end()
        return picture

    def _paint_message_layer(self, painter: QPainter):
        """가사 대신 표시하는 안내"""
        painter.setRenderHint(QPainter.TextAntialiasing)
        if not self._colors.see_through:
            self._paint_message(painter)
            return
        layer = self._blank(self.width(), self.height())
        inner = QPainter(layer)
        inner.setRenderHint(QPainter.TextAntialiasing)
        self._paint_message(inner)
        inner.end()
        painter.drawPixmap(0, 0, self._outlined(layer))

    def _paint_line(self, painter: QPainter, line: _Line, level: float, fonts: tuple):
        """줄 하나. 강조 정도(level)에 맞춰 색을 섞고 크기를 줄임"""
        current, other, pron, trans = fonts
        area = QRectF(_SIDE, line.top + _LINE_PAD, self._text_width(), line.text_height)
        scale = _between(self._scales, level)
        colors = [_color_at(steps, level) for steps in (self._text_colors, self._pron_colors, self._trans_colors)] \
            if self._synced else self._plain_colors
        center = area.center()
        painter.save()
        painter.translate(center)
        painter.scale(scale, scale)
        painter.translate(-center)
        self._paint_text(painter, area, line.text, current if level > 1.5 else other, colors[0])
        painter.restore()
        area.translate(0, line.text_height + line.row_gap)
        area.setHeight(line.pron_height)
        self._paint_text(painter, area, line.pron, pron, colors[1])
        area.translate(0, line.pron_height + (line.row_gap if line.pron else 0))
        area.setHeight(line.trans_height)
        self._paint_text(painter, area, line.trans, trans, colors[2])

    def _paint_message(self, painter: QPainter):
        """가운데 안내와 그 아래의 작은 글"""
        text, kind, hint = self._message
        color = {"muted": self._colors.text(0.45), "error": self._colors.text(0.75)}.get(kind, self._colors.highlight())
        area = QRectF(_SIDE, 0, self._text_width(), self.height())
        if hint:
            area.setHeight(self.height() / 2)
        self._paint_text(painter, area, text, self._font(self._style.font_size, True), color,
                         Qt.AlignBottom if hint else Qt.AlignVCenter)
        if hint:
            area.translate(QPointF(0, area.height() + 8))
            self._paint_text(painter, area, hint, self._font(9), self._colors.text(0.55), Qt.AlignTop)

    @staticmethod
    def _paint_text(painter: QPainter, area: QRectF, text: str, font: QFont, color: QColor,
                    vertical=Qt.AlignVCenter):
        if text:
            painter.setFont(font)
            painter.setPen(color)
            painter.drawText(area, int(Qt.AlignHCenter | vertical | Qt.TextWordWrap), text)

    # ── 이벤트 ───────────────────────────────────────────────────────────

    def wheelEvent(self, event):
        """직접 넘겨 보기 — 따라가기를 멈춤"""
        event.accept()
        room = self._content_height - self.height()
        if not self._lines or room <= 0:
            return
        self._set_tracking(False)
        step = event.angleDelta().y() / 120 * _WHEEL_STEP
        self._scroll = max(0, min(room, self._scroll - step))
        self._fade = self._fade_room(self._scroll)
        self.update()

    def mouseMoveEvent(self, event):
        self._point_at(event.position().y())

    def leaveEvent(self, _event):
        self._point_at(None)

    def mousePressEvent(self, event):
        """누른 순간의 재생 위치에 싱크를 맞추므로 버튼을 뗄 때까지 기다리지 않음"""
        self._point_at(event.position().y())
        index = self._pointed_line()
        if event.button() != Qt.LeftButton or index < 0:
            event.ignore()   # 오버레이에서는 창을 끌어 옮길 수 있게 함
            return
        self._press(index)

    def mouseDoubleClickEvent(self, event):
        """두 번 누른 줄. 그사이 가사가 움직였을 수 있어 처음 누른 줄로 알림"""
        if event.button() != Qt.LeftButton or self._pressed_line < 0:
            self.mousePressEvent(event)   # 오버레이이거나, 너무 늦게 눌러 이미 한 번 누른 것으로 정함
            return
        ago = time.monotonic() - self._pressed_at
        self.line_double_clicked.emit(self._take_pressed(), ago)
        self.resume_tracking()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._btn_back.move((self.width() - self._btn_back.width()) // 2,
                            self.height() - self._btn_back.height() - 6)
        self._relayout()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.FontChange:
            self._relayout()


def _between(values: tuple, level: float) -> float:
    """강조 정도 0, 1, 2의 값 사이를 이음. 2를 조금 넘으면 그만큼 더 커짐"""
    low, middle, high = values
    return low + (middle - low) * level if level < 1 else middle + (high - middle) * (level - 1)


def _color_at(colors: tuple, level: float) -> QColor:
    """강조 정도에 맞게 섞은 색"""
    level = max(0.0, min(2.0, level))
    a, b = (colors[0], colors[1]) if level < 1 else (colors[1], colors[2])
    ratio = level if level < 1 else level - 1
    return QColor(*(round(x + (y - x) * ratio) for x, y in zip(a.getRgb(), b.getRgb())))
