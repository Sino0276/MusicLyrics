"""색 고르기 창 — 색상판, 색상 막대, 색 번호 입력, 추천 색, 화면에서 고르기"""
import re
from typing import Iterable

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QAbstractButton, QHBoxLayout, QLineEdit, QWidget

from src.i18n import tr
from src.ui import theme
from src.ui.dialogs import FormDialog
from src.ui.widgets import IconButton

_WIDTH = 336            # 여백 24를 빼면 색상판의 너비는 288
_KNOB = 16
_HIDE_MS = 80            # 창이 화면에서 사라질 때까지 기다리는 시간
_HEX = re.compile(r"#?([0-9a-f]{6}|[0-9a-f]{3})", re.I)


def parse_hex(text: str) -> QColor | None:
    """#rrggbb나 rgb 형식의 색 번호. 아니면 None"""
    found = _HEX.fullmatch(text.strip())
    return QColor(f"#{found[1]}") if found else None


def _paint_knob(p: QPainter, center: QPointF, color: QColor):
    """지금 위치를 나타내는 고리. 어떤 색 위에서도 보이도록 흰 고리에 어두운 테두리를 두름"""
    radius = _KNOB / 2
    p.setBrush(color)
    p.setPen(QPen(QColor(0, 0, 0, 110), 4))
    p.drawEllipse(center, radius - 2, radius - 2)
    p.setPen(QPen(QColor("white"), 2))
    p.drawEllipse(center, radius - 2, radius - 2)


class _Slider2D(QWidget):
    """끌거나 방향키로 값(0~1)을 고르는 영역의 바탕"""

    moved = Signal()

    def __init__(self, name: str, height: int):
        super().__init__()
        self.x_value = self.y_value = 0.0
        self.setFixedHeight(height)
        self.setAccessibleName(name)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.CrossCursor)

    def set_values(self, x: float, y: float = 0.0):
        self.x_value, self.y_value = (min(1.0, max(0.0, value)) for value in (x, y))
        self.update()

    def _move(self, x: float, y: float):
        self.set_values(x, y)
        self.moved.emit()

    def _move_to(self, position: QPointF):
        self._move(position.x() / max(1, self.width() - 1), position.y() / max(1, self.height() - 1))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._move_to(event.position())

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.LeftButton:
            self._move_to(event.position())

    def keyPressEvent(self, event):
        step = 0.1 if event.modifiers() & Qt.ShiftModifier else 0.01
        x, y = {Qt.Key_Left: (-1, 0), Qt.Key_Right: (1, 0), Qt.Key_Up: (0, -1), Qt.Key_Down: (0, 1)}.get(event.key(), (0, 0))
        if x or y:
            self._move(self.x_value + x * step, self.y_value + y * step)
        else:
            super().keyPressEvent(event)

    def _start_paint(self, radius: float) -> tuple[QPainter, QRectF]:
        """둥근 모서리로 자른 영역에 그리기 시작"""
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        area = QRectF(self.rect())
        shape = QPainterPath()
        shape.addRoundedRect(area, radius, radius)
        p.setClipPath(shape)
        return p, area

    def _finish_paint(self, p: QPainter, radius: float, color: QColor):
        """키보드로 고를 때의 테두리와 지금 위치"""
        p.setClipping(False)
        if self.hasFocus():
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor(theme.colors().text), 1.5))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(0.75, 0.75, -0.75, -0.75), radius, radius)
        half = _KNOB / 2   # 끝에서도 고리가 잘리지 않게 함
        _paint_knob(p, QPointF(min(self.width() - half, max(half, self.x_value * self.width())),
                               min(self.height() - half, max(half, self.y_value * self.height()))), color)


class ShadeField(_Slider2D):
    """한 색상의 진하기(가로)와 밝기(세로)를 고르는 판"""

    def __init__(self, name: str):
        super().__init__(name, 160)
        self.hue = 0.0

    def color(self) -> QColor:
        return QColor.fromHsvF(self.hue, self.x_value, 1 - self.y_value)

    def paintEvent(self, _event):
        p, area = self._start_paint(8)
        across = QLinearGradient(area.topLeft(), area.topRight())
        across.setColorAt(0, QColor("white"))
        across.setColorAt(1, QColor.fromHsvF(self.hue, 1, 1))
        p.fillRect(area, across)
        down = QLinearGradient(area.topLeft(), area.bottomLeft())
        down.setColorAt(0, QColor(0, 0, 0, 0))
        down.setColorAt(1, QColor("black"))
        p.fillRect(area, down)
        self._finish_paint(p, 8, self.color())


class HueBar(_Slider2D):
    """색상(빨강~보라)을 고르는 막대"""

    def __init__(self, name: str):
        super().__init__(name, _KNOB)

    def paintEvent(self, _event):
        p, area = self._start_paint(_KNOB / 2)
        rainbow = QLinearGradient(area.topLeft(), area.topRight())
        for i in range(7):
            rainbow.setColorAt(i / 6, QColor.fromHsvF(i / 6 % 1, 1, 1))
        p.fillRect(area, rainbow)
        self._finish_paint(p, _KNOB / 2, QColor.fromHsvF(self.x_value % 1, 1, 1))


class _Swatch(QAbstractButton):
    """누르면 고르는 추천 색"""

    def __init__(self, color: QColor):
        super().__init__()
        self.color = color
        self.setFixedSize(24, 24)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName(color.name())
        self.setToolTip(color.name().upper())

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        active = self.underMouse() or self.hasFocus()
        # 바탕과 같은 색이어도 보이도록 테두리를 두름
        p.setPen(QPen(QColor(theme.colors().text) if active else QColor(128, 128, 128, 160), 2 if active else 1))
        p.setBrush(self.color)
        p.drawEllipse(QRectF(self.rect()).adjusted(1, 1, -1, -1))


class _Compare(QWidget):
    """원래 색(왼쪽)과 고른 색(오른쪽)"""

    def __init__(self, before: QColor):
        super().__init__()
        self._before = self.after = before
        self.setFixedSize(64, 32)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        area = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        shape = QPainterPath()
        shape.addRoundedRect(area, 8, 8)
        p.setClipPath(shape)
        p.fillRect(QRectF(0, 0, 32, 32), self._before)
        p.fillRect(QRectF(32, 0, 32, 32), self.after)
        p.setClipping(False)
        p.setPen(QPen(QColor(128, 128, 128, 160), 1))
        p.drawPath(shape)


class ScreenPicker(QWidget):
    """모니터 하나의 화면을 그대로 띄우고, 누른 곳의 색을 알림. Esc나 오른쪽 버튼은 취소"""

    picked = Signal(object)   # QColor 또는 None(취소)

    def __init__(self, screen, parent: QWidget | None = None):
        super().__init__(parent, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self._shot = screen.grabWindow(0)
        self._image = self._shot.toImage()
        self.setCursor(Qt.CrossCursor)
        self.setGeometry(screen.geometry())

    def color_at(self, position: QPointF) -> QColor:
        ratio = self._shot.devicePixelRatio()
        x = min(self._image.width() - 1, max(0, int(position.x() * ratio)))
        y = min(self._image.height() - 1, max(0, int(position.y() * ratio)))
        return QColor(self._image.pixelColor(x, y).rgb())

    def paintEvent(self, _event):
        QPainter(self).drawPixmap(0, 0, self._shot)

    def mousePressEvent(self, event):
        self.picked.emit(self.color_at(event.position()) if event.button() == Qt.LeftButton else None)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.picked.emit(None)

    def closeEvent(self, event):
        super().closeEvent(event)
        self.picked.emit(None)   # Alt+F4로 닫아도 색 고르기 창으로 돌아가게 함


class ColorDialog(FormDialog):
    """색 하나를 고르는 창"""

    def __init__(self, title: str, color: QColor, suggestions: Iterable[str] = (), parent: QWidget | None = None):
        super().__init__(title, tr("color_use"), parent, width=_WIDTH)
        self._color = QColor(color)
        self._screens: list[ScreenPicker] = []
        self.field = ShadeField(tr("color_shade"))
        self.hue = HueBar(tr("color_hue"))
        self.edit = QLineEdit()
        self.edit.setMaxLength(7)
        self.edit.setAccessibleName(tr("color_code"))
        self._compare = _Compare(self._color)
        self.btn_screen = IconButton("pick_color", tr("color_from_screen"))
        self.btn_screen.setAutoDefault(False)

        self.body.setSpacing(16)
        self.body.addWidget(self.field)
        self.body.addWidget(self.hue)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(self._compare)
        row.addWidget(self.edit, 1)
        row.addWidget(self.btn_screen)
        self.body.addLayout(row)
        self.swatches = [_Swatch(QColor(value)) for value in dict.fromkeys(s.lower() for s in suggestions)]
        row = QHBoxLayout()
        row.setSpacing(8)
        for swatch in self.swatches:
            swatch.clicked.connect(lambda _=False, s=swatch: self.set_color(s.color))
            row.addWidget(swatch)
        row.addStretch()
        self.body.addLayout(row)

        self.field.moved.connect(self._on_moved)
        self.hue.moved.connect(self._on_moved)
        self.edit.textEdited.connect(self._on_typed)
        self.btn_screen.clicked.connect(self._pick_from_screen)
        self.set_color(self._color)
        self.field.setFocus()

    def color(self) -> QColor:
        return self._color

    def set_color(self, color: QColor):
        """고른 색을 색상판, 막대, 색 번호에 표시"""
        self._show_on_sliders(color)
        self.edit.setText(color.name().upper())
        self._update(color)

    def _show_on_sliders(self, color: QColor):
        hue, saturation, value, _ = color.getHsvF()
        if hue >= 0:   # 회색에는 색상이 없으므로 보고 있던 색상을 유지
            self.field.hue = hue
            self.hue.set_values(hue)
        self.field.set_values(saturation, 1 - value)

    def _on_moved(self):
        """색상판이나 막대를 움직임"""
        self.field.hue = self.hue.x_value % 1   # 막대의 양 끝은 같은 빨강
        self.field.update()
        color = QColor(self.field.color().rgb())
        self.edit.setText(color.name().upper())
        self._update(color)

    def _on_typed(self, text: str):
        """색 번호를 입력. 다 적기 전에는 사용할 수 없음"""
        color = parse_hex(text)
        self.btn_accept.setEnabled(color is not None)
        if color:
            self._show_on_sliders(color)
            self._update(color)

    def _update(self, color: QColor):
        self._color = self._compare.after = QColor(color)
        self._compare.update()
        self.btn_accept.setEnabled(True)

    # ── 화면에서 고르기 ──────────────────────────────────────────────────

    def _pick_from_screen(self):
        """모든 모니터의 화면을 찍어 띄우고 누르기를 기다림. 이 창이 찍히지 않도록 잠시 투명하게 함"""
        self.setWindowOpacity(0)
        QTimer.singleShot(_HIDE_MS, self._show_screens)

    def _show_screens(self):
        # 이 창을 부모로 해야 이 창이 열려 있는 동안에도 누를 수 있음
        self._screens = [ScreenPicker(screen, self) for screen in QGuiApplication.screens()]
        for picker in self._screens:
            picker.picked.connect(self._on_screen_picked)
            picker.show()
        self._screens[0].activateWindow()

    def _on_screen_picked(self, color: QColor | None):
        screens, self._screens = self._screens, []
        for picker in screens:
            picker.picked.disconnect()
            picker.hide()
            picker.deleteLater()
        self.setWindowOpacity(1)
        self.activateWindow()
        if color:
            self.set_color(color)


def pick_color(parent: QWidget | None, title: str, color: QColor, suggestions: Iterable[str] = ()) -> QColor | None:
    """색을 고름. 취소하면 None"""
    dialog = ColorDialog(title, color, suggestions, parent)
    return dialog.color() if dialog.ask() else None
