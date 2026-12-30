"""테마 페이지 — 오버레이 색을 기본 테마에서 고르거나 직접 지정"""
from dataclasses import astuple, fields

from PySide6.QtCore import QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QColorDialog, QGridLayout, QLabel, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from src.config import ThemeConfig
from src.i18n import tr
from src.ui.overlay_colors import OUTLINE_OFFSETS, PRESETS, OverlayColors
from src.ui.theme import ACCENT_BLUE, BORDER, TEXT_SECONDARY
from src.ui.widgets import SectionCard, scroll_column

_PRESET_COLUMNS = 4
_COLOR_FIELDS = ("highlight", "text", "background")


def paint_preview(painter: QPainter, rect: QRect, theme: ThemeConfig, font_px: int):
    """오버레이를 줄인 그림. 비치는 정도가 보이도록 뒤에 어둡고 밝은 배경을 깖"""
    colors = OverlayColors(theme)
    painter.setRenderHint(QPainter.Antialiasing)
    clip = QPainterPath()
    clip.addRoundedRect(QRectF(rect), 8, 8)
    painter.save()
    painter.setClipPath(clip)
    backdrop = QLinearGradient(rect.topLeft(), rect.topRight())
    backdrop.setColorAt(0, QColor("#2b3a55"))
    backdrop.setColorAt(1, QColor("#a9bcd3"))
    painter.fillRect(rect, backdrop)
    painter.fillRect(rect, colors.background)

    line_height = rect.height() // 3
    for row, (color, bold) in enumerate([
            (colors.text(0.50), False), (colors.highlight(), True), (colors.text(0.50), False)]):
        font = QFont(painter.font())
        font.setPixelSize(font_px if bold else font_px - 3)
        font.setBold(bold)
        painter.setFont(font)
        area = QRect(rect.x(), rect.y() + row * line_height, rect.width(), line_height)
        text = tr("theme_sample_current" if bold else "theme_sample_line")
        if colors.see_through:
            painter.setPen(colors.outline())
            for offset in OUTLINE_OFFSETS:
                painter.drawText(area.translated(offset), Qt.AlignCenter, text)
        painter.setPen(color)
        painter.drawText(area, Qt.AlignCenter, text)
    painter.restore()


class PresetButton(QPushButton):
    """테마 하나의 미리 보기 그림과 이름"""

    def __init__(self, name: str, parent=None):
        super().__init__(tr(f"theme_{name}"), parent)
        self._theme = PRESETS[name]
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumSize(130, 108)

    def paintEvent(self, _event):
        p = QPainter(self)
        paint_preview(p, self.rect().adjusted(3, 3, -3, -27), self._theme, 14)
        active = self.isChecked() or self.underMouse() or self.hasFocus()
        p.setPen(QPen(QColor(ACCENT_BLUE if active else BORDER), 2 if self.isChecked() else 1))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 8, 8)
        p.setPen(self.palette().buttonText().color())
        p.drawText(self.rect().adjusted(0, self.height() - 26, 0, -2), Qt.AlignCenter, self.text())
        p.end()


class ThemePreview(QWidget):
    """현재 설정한 색을 크게 보여 줌"""

    def __init__(self, theme: ThemeConfig, parent=None):
        super().__init__(parent)
        self._theme = theme
        self.setFixedHeight(120)

    def paintEvent(self, _event):
        p = QPainter(self)
        paint_preview(p, self.rect(), self._theme, 20)
        p.end()


class ThemePage(QWidget):
    """오버레이 테마 선택 페이지"""

    changed = Signal()   # 색이 바뀜 (설정에는 이미 반영됨)

    def __init__(self, theme: ThemeConfig, parent=None):
        super().__init__(parent)
        self._theme = theme
        self._presets: dict[str, PresetButton] = {}
        self._color_buttons: dict[str, QPushButton] = {}
        scroll, column = scroll_column()
        column.addWidget(self._build_presets())
        column.addWidget(self._build_custom())
        column.addStretch()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(scroll)
        self._refresh()

    def _build_presets(self) -> SectionCard:
        """기본 테마 목록"""
        card = SectionCard(tr("theme_presets"))
        hint = QLabel(tr("theme_hint"))
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 11px;")
        card.add_widget(hint)
        box = QWidget()
        grid = QGridLayout(box)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(10)
        for i, name in enumerate(PRESETS):
            button = PresetButton(name)
            button.clicked.connect(lambda _, n=name: self._use(PRESETS[n]))
            grid.addWidget(button, i // _PRESET_COLUMNS, i % _PRESET_COLUMNS)
            self._presets[name] = button
        card.add_widget(box)
        return card

    def _build_custom(self) -> SectionCard:
        """현재 색 미리 보기와 항목별 색 바꾸기"""
        card = SectionCard(tr("theme_custom"))
        self._preview = ThemePreview(self._theme)
        card.add_widget(self._preview)
        for name in _COLOR_FIELDS:
            button = QPushButton()
            button.setFixedWidth(120)
            button.clicked.connect(lambda _, n=name: self._pick_color(n))
            card.add_row(tr(f"theme_{name}_color"), button)
            self._color_buttons[name] = button
        self._spn_opacity = QSpinBox()
        self._spn_opacity.setRange(0, 100)
        self._spn_opacity.setSingleStep(5)
        self._spn_opacity.setSuffix(" %")
        self._spn_opacity.valueChanged.connect(self._on_opacity_changed)
        card.add_row(tr("theme_background_opacity"), self._spn_opacity)
        return card

    def _use(self, theme: ThemeConfig):
        """기본 테마의 색을 모두 적용"""
        for f in fields(theme):
            setattr(self._theme, f.name, getattr(theme, f.name))
        self._apply()

    def _pick_color(self, name: str):
        """색 고르기 창을 열고, 고르면 적용"""
        color = QColorDialog.getColor(
            QColor(getattr(self._theme, name)), self, tr(f"theme_{name}_color"))
        if color.isValid():
            setattr(self._theme, name, color.name())
            self._apply()

    def _on_opacity_changed(self, value: int):
        self._theme.background_opacity = value
        self._apply()

    def _apply(self):
        self._refresh()
        self.changed.emit()

    def _refresh(self):
        """현재 색을 버튼과 미리 보기에 반영"""
        for name, button in self._presets.items():
            button.setChecked(astuple(PRESETS[name]) == astuple(self._theme))
        for name, button in self._color_buttons.items():
            color = QColor(getattr(self._theme, name))
            button.setText(color.name().upper())
            button.setStyleSheet(
                f"QPushButton {{ background: {color.name()}; padding: 5px 8px;"
                f" color: {'#000000' if color.lightness() >= 128 else '#ffffff'}; }}")
        self._spn_opacity.blockSignals(True)
        self._spn_opacity.setValue(int(self._theme.background_opacity))
        self._spn_opacity.blockSignals(False)
        self._preview.update()
