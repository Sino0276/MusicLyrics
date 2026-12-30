"""가사 표시 위젯 — 오버레이, Now Playing 화면, 테마 미리 보기가 함께 사용.

- 전체 가사를 그리고 현재 줄을 가운데로 따라감
- 줄이 바뀌면 스크롤·색·크기를 함께 움직임 (LyricsStyle.motion이 0이면 바로 바꿈)
- 이어지는 가사가 있는 위아래 끝은 흐리게 (LyricsStyle.fade)
- 마우스 휠로 넘겨 보면 따라가기를 멈추고 "현재로" 버튼 표시

모든 줄은 현재 줄 크기로 자리를 잡고 나머지 줄은 줄여서 그린다. 줄이 바뀌어도
높이와 줄바꿈이 그대로라 움직이는 동안 글자가 튀지 않는다.
"""
from dataclasses import dataclass, field

from PySide6.QtCore import QEasingCurve, QEvent, QPoint, QPointF, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QPixmap
from PySide6.QtWidgets import QPushButton, QWidget

from src.config import OverlayConfig, ThemeConfig
from src.i18n import tr
from src.sync.engine import LyricState
from src.ui.overlay_colors import OutlineEffect, OverlayColors, css, draw_outlined

_EDGE = 8           # 첫 줄 위와 마지막 줄 아래의 여백
_SIDE = 6           # 좌우 여백. 강하게 움직일 때 커진 글자가 잘리지 않게 함
_LINE_PAD = 4       # 줄 위아래의 여백
_WHEEL_STEP = 60    # 마우스 휠 한 칸에 넘기는 높이
_FADE_RATIO = 0.25  # 위아래 끝에서 흐리게 할 높이 (위젯 높이에 대한 비율)
_ERROR_COLOR = QColor(255, 90, 90, 191)
_FLAGS = Qt.AlignHCenter | Qt.AlignVCenter | Qt.TextWordWrap


@dataclass
class LyricsStyle:
    """가사를 그리는 모양"""
    theme: ThemeConfig = field(default_factory=ThemeConfig)
    font_size: int = 18
    font_family: str = ""         # 비어 있으면 창의 글꼴
    font_weight: str = "current"  # regular: 모두 보통, current: 현재 줄만 굵게, bold: 모두 굵게
    motion: int = 0               # 애니메이션 강도 (1~100). 0이면 끔
    fade: bool = False            # 이어지는 가사가 있는 위아래 끝을 흐리게

    @classmethod
    def from_config(cls, cfg: OverlayConfig, **changes) -> "LyricsStyle":
        """오버레이 설정의 모양. changes는 다르게 쓸 항목"""
        values = dict(theme=cfg.theme, font_size=cfg.font_size, font_family=cfg.font_family,
                      font_weight=cfg.font_weight, motion=motion_of(cfg), fade=cfg.edge_fade)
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

    @property
    def height(self) -> float:
        return self.text_height + self.pron_height + self.trans_height + 2 * _LINE_PAD


class LyricsView(QWidget):
    def __init__(self, style: LyricsStyle | None = None, parent=None):
        super().__init__(parent)
        self._lines: list[_Line] = []
        self._message: tuple[str, str, str] | None = None   # 가사 대신 표시할 안내 (글, 종류, 덧붙일 글)
        self._current = -1
        self._progress: float | None = None   # 싱크 없는 가사의 어림 위치 (0~1)
        self._tracking = True
        self._content_height = 0.0
        self._scroll = 0.0
        self._levels: dict[int, float] = {}   # 줄의 강조 정도. 2: 현재 줄, 1: 앞뒤 줄, 없으면 0
        self._fade = (0.0, 0.0)               # 위와 아래에서 흐리게 할 수 있는 높이

        self._start = self._goal = (0.0, {}, self._fade)  # 움직임의 처음과 끝 (스크롤, 강조 정도, 흐리게 할 높이)
        self._curve = QEasingCurve()
        self._animation = QVariantAnimation(self)
        self._animation.setStartValue(0.0)
        self._animation.setEndValue(1.0)
        self._animation.valueChanged.connect(self._on_frame)

        self._btn_back = QPushButton(self)
        self._btn_back.setFixedSize(100, 26)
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
        self._pron_colors = (colors.text(0.32), colors.text(0.32), colors.highlight(0.60))
        self._trans_colors = (colors.text(0.30), colors.text(0.30), colors.text(0.58))
        size = style.font_size
        self._scales = (max(10, size - 3) / size, max(10, size - 2) / size, 1.0)
        self._curve = motion_curve(style.motion)
        self._animation.setDuration(motion_duration(style.motion))
        self._btn_back.setGraphicsEffect(
            OutlineEffect(colors.outline(), self._btn_back) if colors.see_through else None)
        self._btn_back.setStyleSheet(
            f"QPushButton {{"
            f"  background: {css(colors.highlight(0.15))}; color: {css(colors.highlight())};"
            f"  border: 1px solid {css(colors.highlight(0.4))}; border-radius: 12px;"
            f"  font-size: 11px; padding: 0 14px;"
            f"}}"
            f"QPushButton:hover {{ background: {css(colors.highlight(0.30))}; }}")
        self._relayout()

    def _font(self, size: float, bold: bool = False) -> QFont:
        font = QFont(self.font())
        if self._style.font_family:
            font.setFamilies([self._style.font_family, *font.families()])
        font.setPointSizeF(size)
        font.setBold(bold)
        return font

    def _fonts(self) -> tuple[QFont, QFont, QFont, QFont]:
        """현재 줄, 나머지 줄, 발음, 번역의 글꼴"""
        size, weight = self._style.font_size, self._style.font_weight
        everything = weight == "bold"
        return (self._font(size, weight != "regular"), self._font(size, everything),
                self._font(max(9, size - 4), everything), self._font(max(9, size - 3), everything))

    # ── 내용 ─────────────────────────────────────────────────────────────

    def load(self, texts: list[str]):
        """가사 전체를 표시. 비어 있으면 음표만 표시"""
        self._reset()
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

    def _reset(self):
        """이전 곡의 내용과 위치를 비움"""
        self._animation.stop()
        self._lines, self._message = [], None
        self._current, self._progress = -1, None
        self._levels, self._scroll, self._fade = {}, 0.0, (0.0, 0.0)
        self._set_tracking(True)

    # ── 현재 줄 따라가기 ─────────────────────────────────────────────────

    def update_state(self, state: LyricState):
        """재생 위치에 맞는 줄로 이동. 바뀐 것이 없으면 건너뜀"""
        if state.line_index != self._current:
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
        return round(max(0, min(room, line.top + (line.height - self.height()) / 2)))

    def _fade_room(self, scroll: float) -> tuple[float, float]:
        """위아래에서 흐리게 할 수 있는 높이. 따라가는 동안에는 현재 줄을 가리지 않게 함"""
        if not self._style.fade:
            return 0.0, 0.0
        most = self.height() * _FADE_RATIO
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
            self.update()

    def _on_frame(self, time: float):
        """움직이는 동안의 한 장면"""
        ratio = self._curve.valueForProgress(time) if time < 1 else 1.0
        (scroll, levels, fade), (goal_scroll, goal_levels, goal_fade) = self._start, self._goal
        if self._tracking:   # 움직이는 도중에 휠을 돌리면 스크롤은 그대로 둠
            self._scroll = scroll + (goal_scroll - scroll) * ratio
            self._fade = tuple(a + (b - a) * min(1.0, ratio) for a, b in zip(fade, goal_fade))
        if time >= 1:
            self._levels = goal_levels
        else:
            self._levels = {
                i: levels.get(i, 0.0) + (goal_levels.get(i, 0.0) - levels.get(i, 0.0)) * ratio
                for i in levels.keys() | goal_levels.keys()}
        self.update()

    # ── 배치와 그리기 ────────────────────────────────────────────────────

    def _relayout(self):
        """줄마다 높이를 재서 자리를 정하고 현재 줄에 다시 맞춤"""
        area = QRectF(0, 0, self._text_width(), 100000)
        main, _, pron, trans = (QFontMetricsF(font) for font in self._fonts())

        def _height(metrics: QFontMetricsF, text: str) -> float:
            return metrics.boundingRect(area, int(_FLAGS), text).height() if text else 0

        top = _EDGE
        for line in self._lines:
            line.top = top
            line.text_height = _height(main, line.text or " ")
            line.pron_height = _height(pron, line.pron)
            line.trans_height = _height(trans, line.trans)
            top += line.height
        self._content_height = top + _EDGE
        self._move()
        self.update()

    def _text_width(self) -> int:
        return max(1, self.width() - 2 * _SIDE)

    def paintEvent(self, _event):
        painter = QPainter(self)
        fade = self._fade_heights()
        if self._colors.see_through or any(fade):
            painter.drawPixmap(0, 0, self._layer(fade))
        else:
            self._paint_content(painter)
        painter.end()

    def _fade_heights(self) -> tuple[float, float]:
        """지금 위아래에서 흐리게 할 높이. 그쪽에 이어지는 가사가 없으면 0"""
        hidden_below = self._content_height - self.height() - self._scroll
        return max(0.0, min(self._fade[0], self._scroll)), max(0.0, min(self._fade[1], hidden_below))

    def _layer(self, fade: tuple[float, float]) -> QPixmap:
        """외곽선과 흐린 끝을 넣은 그림. 창에 바로 그리면 뒤의 배경까지 흐려지므로 따로 그림"""
        content = self._blank_layer()
        painter = QPainter(content)
        self._paint_content(painter)
        painter.end()
        if self._colors.see_through:
            plain, content = content, self._blank_layer()
            painter = QPainter(content)
            draw_outlined(painter, QPoint(), plain, self._colors.outline())
            painter.end()
        painter = QPainter(content)
        painter.setCompositionMode(QPainter.CompositionMode_DestinationIn)
        height = self.height()
        for edge, inner in ((0, fade[0]), (height, height - fade[1])):
            if edge != inner:
                gradient = QLinearGradient(0, edge, 0, inner)
                gradient.setColorAt(0, Qt.transparent)
                gradient.setColorAt(1, Qt.black)
                painter.fillRect(QRectF(0, min(edge, inner), self.width(), abs(inner - edge)), gradient)
        painter.end()
        return content

    def _blank_layer(self) -> QPixmap:
        """이 위젯과 같은 크기의 투명한 그림"""
        ratio = self.devicePixelRatioF()
        layer = QPixmap(self.size() * ratio)
        layer.setDevicePixelRatio(ratio)
        layer.fill(Qt.transparent)
        return layer

    def _paint_content(self, painter: QPainter):
        """안내 또는 화면에 보이는 줄들"""
        painter.setRenderHint(QPainter.TextAntialiasing)
        if self._message:
            self._paint_message(painter)
        elif self._lines:
            fonts = self._fonts()
            painter.translate(0, -round(self._scroll))
            for i, line in enumerate(self._lines):
                if line.top + line.height > self._scroll and line.top < self._scroll + self.height():
                    self._paint_line(painter, line, self._levels.get(i, 0.0), fonts)

    def _paint_line(self, painter: QPainter, line: _Line, level: float, fonts: tuple):
        """줄 하나. 강조 정도(level)에 맞춰 색을 섞고 크기를 줄임"""
        current, other, pron, trans = fonts
        area = QRectF(_SIDE, line.top + _LINE_PAD, self._text_width(), line.text_height)
        scale = _between(self._scales, level)
        center = area.center()
        painter.save()
        painter.translate(center)
        painter.scale(scale, scale)
        painter.translate(-center)
        self._paint_text(painter, area, line.text, current if level > 1.5 else other,
                         _color_at(self._text_colors, level))
        painter.restore()
        area.translate(0, line.text_height)
        area.setHeight(line.pron_height)
        self._paint_text(painter, area, line.pron, pron, _color_at(self._pron_colors, level))
        area.translate(0, line.pron_height)
        area.setHeight(line.trans_height)
        self._paint_text(painter, area, line.trans, trans, _color_at(self._trans_colors, level))

    def _paint_message(self, painter: QPainter):
        """가운데 안내와 그 아래의 작은 글"""
        text, kind, hint = self._message
        color = {"muted": self._colors.text(0.45), "error": _ERROR_COLOR}.get(kind, self._colors.highlight())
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
