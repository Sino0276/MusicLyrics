"""테마 페이지 — 오버레이의 색, 글꼴, 줄 전환 애니메이션"""
from dataclasses import astuple, fields

from PySide6.QtCore import QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QColorDialog, QComboBox, QGridLayout, QLabel, QPushButton, QSlider, QSpinBox, QVBoxLayout, QWidget,
)

from src.config import OverlayConfig, ThemeConfig
from src.i18n import I18n, tr
from src.sync.engine import LyricState
from src.ui.lyrics_view import LyricsStyle, LyricsView
from src.ui.overlay_colors import OUTLINE_OFFSETS, PRESETS, OverlayColors
from src.ui.theme import ACCENT_BLUE, BORDER, TEXT_SECONDARY
from src.ui.widgets import SectionCard, ToggleSwitch, scroll_column

_PRESET_COLUMNS = 4
_COLOR_FIELDS = ("highlight", "text", "background")
_WEIGHTS = ("regular", "current", "bold")
_PREVIEW_LINES = 100
_PREVIEW_FONT_SIZE = 15

# 화면 언어의 글자가 있는 글꼴을 목록 앞에 두기 위한 구분
_WRITING_SYSTEMS = {"ko": QFontDatabase.Korean, "ja": QFontDatabase.Japanese, "en": QFontDatabase.Latin}


def font_groups(language: str) -> tuple[list[str], list[str]]:
    """설치된 글꼴을 (화면 언어의 글자가 있는 글꼴, 나머지)로 나눔"""
    families = [f for f in QFontDatabase.families()
                if not f.startswith("@") and not QFontDatabase.isPrivateFamily(f)]
    supported = set(QFontDatabase.families(_WRITING_SYSTEMS.get(language, QFontDatabase.Latin)))
    return [f for f in families if f in supported], [f for f in families if f not in supported]


def paint_backdrop(painter: QPainter, rect: QRect, colors: OverlayColors):
    """오버레이 배경. 비치는 정도가 보이도록 뒤에 어둡고 밝은 배경을 깖"""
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
    painter.restore()


def paint_sample(painter: QPainter, rect: QRect, theme: ThemeConfig, font_px: int):
    """오버레이를 줄인 그림"""
    colors = OverlayColors(theme)
    paint_backdrop(painter, rect, colors)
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
        base_font = QFont(p.font())
        paint_sample(p, self.rect().adjusted(3, 3, -3, -27), self._theme, 14)
        p.setFont(base_font)
        active = self.isChecked() or self.underMouse() or self.hasFocus()
        p.setPen(QPen(QColor(ACCENT_BLUE if active else BORDER), 2 if self.isChecked() else 1))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 8, 8)
        p.setPen(self.palette().buttonText().color())
        p.drawText(self.rect().adjusted(0, self.height() - 26, 0, -2), Qt.AlignCenter, self.text())
        p.end()


class OverlayPreview(QWidget):
    """현재 설정한 모양을 실제 가사 위젯으로 보여 줌"""

    def __init__(self, cfg: OverlayConfig, parent=None):
        super().__init__(parent)
        self._cfg = cfg
        self._line = 1
        self.setFixedHeight(130)
        self._view = LyricsView()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 6, 12, 6)
        layout.addWidget(self._view)
        self._view.load([tr("theme_preview_line", n=n) for n in range(1, _PREVIEW_LINES + 1)])
        self._view.update_state(LyricState(line_index=self._line))
        self.refresh()

    def refresh(self):
        """설정이 바뀌었을 때 모양을 다시 읽음"""
        self._view.set_style(LyricsStyle.from_config(self._cfg, font_size=_PREVIEW_FONT_SIZE))
        self.update()

    def next_line(self):
        """줄 전환 애니메이션을 한 번 보여 줌"""
        self._line = self._line % (_PREVIEW_LINES - 2) + 1
        self._view.update_state(LyricState(line_index=self._line))

    def paintEvent(self, _event):
        p = QPainter(self)
        paint_backdrop(p, self.rect(), OverlayColors(self._cfg.theme))
        p.end()


class FontCombo(QComboBox):
    """오버레이 글꼴 목록. 글꼴이 수백 개라 앱 시작이 느려지지 않도록 처음 열 때 채움"""

    def __init__(self, family: str, parent=None):
        super().__init__(parent)
        self._filled = False
        self.setMaxVisibleItems(16)
        # 모든 항목의 너비를 재지 않음
        self.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.addItem(tr("theme_font_default"), "")
        if family and QFontDatabase.hasFamily(family):   # 지운 글꼴이면 기본 글꼴로 표시
            self.addItem(family, family)
            self.setCurrentIndex(1)

    def fill(self):
        """설치된 글꼴을 모두 추가. 고른 글꼴은 유지"""
        if self._filled:
            return
        self._filled = True
        family = self.currentData()
        readable = set(QFontDatabase.families(QFontDatabase.Latin))
        self.blockSignals(True)
        while self.count() > 1:
            self.removeItem(1)
        for group in font_groups(I18n.instance().current_language()):
            self.insertSeparator(self.count())
            for name in group:
                self.addItem(name, name)
                if name in readable:   # 기호 글꼴로 이름을 쓰면 읽을 수 없음
                    self.setItemData(self.count() - 1, QFont(name), Qt.FontRole)
        self.setCurrentIndex(max(0, self.findData(family)))
        self.blockSignals(False)

    def focusInEvent(self, event):
        self.fill()   # 목록을 펼치지 않고 방향키로 고를 때
        super().focusInEvent(event)

    def showPopup(self):
        self.fill()
        super().showPopup()

    def wheelEvent(self, event):
        event.ignore()


class StrengthSlider(QSlider):
    """애니메이션 강도. 페이지를 스크롤하다가 바뀌지 않도록 휠은 무시"""

    def wheelEvent(self, event):
        event.ignore()


class ThemePage(QWidget):
    """오버레이 모양 페이지. 미리 보기는 스크롤해도 위에 남아 있음"""

    changed = Signal()   # 모양이 바뀜 (설정에는 이미 반영됨)

    def __init__(self, cfg: OverlayConfig, parent=None):
        super().__init__(parent)
        self._cfg = cfg
        self._theme = cfg.theme
        self._presets: dict[str, PresetButton] = {}
        self._color_buttons: dict[str, QPushButton] = {}
        scroll, column = scroll_column()
        column.addWidget(self._build_presets())
        column.addWidget(self._build_custom())
        column.addWidget(self._build_font())
        column.addWidget(self._build_animation())
        column.addStretch()
        self._preview = OverlayPreview(cfg)
        top = QVBoxLayout()
        top.setContentsMargins(20, 16, 20, 0)
        top.addWidget(self._preview)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addLayout(top)
        layout.addWidget(scroll, 1)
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
        """항목별 색 바꾸기"""
        card = SectionCard(tr("theme_custom"))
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

    def _build_font(self) -> SectionCard:
        """글꼴과 굵기"""
        card = SectionCard(tr("theme_font_section"))
        self._cmb_font = FontCombo(self._cfg.font_family)
        self._cmb_font.setFixedWidth(240)
        self._cmb_font.currentIndexChanged.connect(
            lambda _: self._set("font_family", self._cmb_font.currentData()))
        card.add_row(tr("theme_font"), self._cmb_font)

        self._cmb_weight = QComboBox()
        self._cmb_weight.setFixedWidth(240)
        for weight in _WEIGHTS:
            self._cmb_weight.addItem(tr(f"theme_weight_{weight}"), weight)
        self._cmb_weight.setCurrentIndex(max(0, self._cmb_weight.findData(self._cfg.font_weight)))
        self._cmb_weight.currentIndexChanged.connect(
            lambda _: self._set("font_weight", self._cmb_weight.currentData()))
        card.add_row(tr("theme_weight"), self._cmb_weight)
        return card

    def _build_animation(self) -> SectionCard:
        """줄 전환 애니메이션 켜기와 강도"""
        card = SectionCard(tr("theme_animation_section"))
        self._toggle_animation = ToggleSwitch(self._cfg.line_animation)
        self._toggle_animation.toggled.connect(self._on_animation_toggled)
        card.add_row(tr("theme_animation"), self._toggle_animation)

        self._sld_strength = StrengthSlider(Qt.Horizontal)
        self._sld_strength.setRange(1, 100)
        self._sld_strength.setPageStep(10)
        self._sld_strength.setFixedWidth(200)
        self._sld_strength.setValue(self._cfg.animation_strength)
        self._sld_strength.setEnabled(self._cfg.line_animation)
        self._lbl_strength = QLabel(f"{self._sld_strength.value()} %")
        self._lbl_strength.setFixedWidth(44)
        self._lbl_strength.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self._sld_strength.valueChanged.connect(self._on_strength_changed)
        card.add_row(tr("theme_animation_strength"), self._sld_strength).addWidget(self._lbl_strength)
        hint = QLabel(tr("theme_animation_hint"))
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 11px;")
        card.add_widget(hint)
        return card

    def _set(self, name: str, value):
        """오버레이 설정 하나를 바꾸고 적용"""
        setattr(self._cfg, name, value)
        self._apply()

    def _on_animation_toggled(self, enabled: bool):
        self._sld_strength.setEnabled(enabled)
        self._set("line_animation", enabled)
        self._preview.next_line()

    def _on_strength_changed(self, value: int):
        self._lbl_strength.setText(f"{value} %")
        self._set("animation_strength", value)
        self._preview.next_line()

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
        self._preview.refresh()
