"""테마 페이지 — 오버레이의 색, 글꼴, 줄 전환 애니메이션, 내 테마 저장"""
from dataclasses import asdict, fields, replace

from PySide6.QtCore import QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QColorDialog, QComboBox, QGridLayout, QInputDialog, QLabel, QMessageBox, QPushButton, QSlider,
    QSpinBox, QVBoxLayout, QWidget,
)

from src.config import OverlayConfig, SavedTheme, ThemeConfig, read_saved_theme
from src.i18n import I18n, tr
from src.sync.engine import LyricState
from src.ui.lyrics_view import LyricsStyle, LyricsView
from src.ui.overlay_colors import OUTLINE_OFFSETS, PRESETS, OverlayColors
from src.ui.theme import ACCENT_BLUE, BORDER, TEXT_SECONDARY
from src.ui.widgets import SectionCard, ToggleSwitch, ignore_wheel, scroll_column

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


def paint_sample(painter: QPainter, rect: QRect, look: SavedTheme, font_px: int):
    """오버레이를 줄인 그림"""
    colors = OverlayColors(look.theme)
    paint_backdrop(painter, rect, colors)
    line_height = rect.height() // 3
    for row, (color, bold) in enumerate([
            (colors.text(0.50), False), (colors.highlight(), True), (colors.text(0.50), False)]):
        font = QFont(painter.font())
        font.setPixelSize(font_px if bold else font_px - 3)
        font.setBold(look.font_weight == "bold" or (bold and look.font_weight != "regular"))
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

    def __init__(self, title: str, look: SavedTheme, parent=None):
        super().__init__(parent)
        self._title = title
        self._look = look
        self.setAccessibleName(title)
        self.setToolTip(title)   # 긴 이름은 줄여서 표시하므로
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumSize(130, 108)

    def look(self) -> SavedTheme:
        return self._look

    def paintEvent(self, _event):
        p = QPainter(self)
        base_font = QFont(p.font())
        if self._look.font_family:
            p.setFont(QFont(self._look.font_family))
        paint_sample(p, self.rect().adjusted(3, 3, -3, -27), self._look, 14)
        p.setFont(base_font)
        active = self.isChecked() or self.underMouse() or self.hasFocus()
        p.setPen(QPen(QColor(ACCENT_BLUE if active else BORDER), 2 if self.isChecked() else 1))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 8, 8)
        p.setPen(self.palette().buttonText().color())
        area = self.rect().adjusted(8, self.height() - 26, -8, -2)
        p.drawText(area, Qt.AlignCenter, p.fontMetrics().elidedText(self._title, Qt.ElideRight, area.width()))
        p.end()


class SavedThemeButton(PresetButton):
    """내 테마. 오른쪽 위에 삭제 버튼이 있음"""

    delete_clicked = Signal()

    def __init__(self, title: str, look: SavedTheme, parent=None):
        super().__init__(title, look, parent)
        self._btn_delete = QPushButton("✕", self)
        self._btn_delete.setFixedSize(20, 20)
        self._btn_delete.setCursor(Qt.PointingHandCursor)
        self._btn_delete.setToolTip(tr("theme_delete"))
        self._btn_delete.setStyleSheet(
            "QPushButton { background: rgba(0,0,0,0.55); color: white; border: none;"
            " border-radius: 10px; padding: 0; font-size: 10px; }"
            "QPushButton:hover { background: #da3633; }")
        self._btn_delete.clicked.connect(self.delete_clicked)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._btn_delete.move(self.width() - 26, 6)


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
        self.select(family)

    def select(self, family: str):
        """설정의 글꼴을 선택 상태로 표시 (변경 신호 없음). 지운 글꼴이면 기본 글꼴로 표시"""
        self.blockSignals(True)
        if self.findData(family) < 0 and QFontDatabase.hasFamily(family):
            self.addItem(family, family)
        self.setCurrentIndex(max(0, self.findData(family)))
        self.blockSignals(False)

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
        self.blockSignals(False)
        self.select(family)

    def focusInEvent(self, event):
        self.fill()   # 목록을 펼치지 않고 방향키로 고를 때
        super().focusInEvent(event)

    def showPopup(self):
        self.fill()
        super().showPopup()


class ThemePage(QWidget):
    """오버레이 모양 페이지. 미리 보기는 스크롤해도 위에 남아 있음"""

    changed = Signal()   # 모양이 바뀜 (설정에는 이미 반영됨)

    def __init__(self, cfg: OverlayConfig, parent=None):
        super().__init__(parent)
        self._cfg = cfg
        self._theme = cfg.theme
        self._presets: dict[str, PresetButton] = {}
        self._saved: dict[str, SavedThemeButton] = {}
        self._color_buttons: dict[str, QPushButton] = {}
        scroll, column = scroll_column()
        column.addWidget(self._build_presets())
        column.addWidget(self._build_animation())
        column.addWidget(self._build_font())
        column.addWidget(self._build_custom())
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
        ignore_wheel(self)
        self._refresh()

    def _build_presets(self) -> SectionCard:
        """기본 테마와 내 테마 목록"""
        card = SectionCard(tr("theme_presets"))
        hint = QLabel(tr("theme_hint"))
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 11px;")
        card.add_widget(hint)
        box = QWidget()
        self._grid = QGridLayout(box)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setSpacing(10)
        for name, theme in PRESETS.items():
            button = PresetButton(tr(f"theme_{name}"), SavedTheme(theme))
            button.clicked.connect(lambda _, t=theme: self._use(t))
            self._presets[name] = button
        self._btn_save = QPushButton(tr("theme_save"))
        self._btn_save.setMinimumSize(130, 108)
        self._btn_save.setCursor(Qt.PointingHandCursor)
        self._btn_save.setStyleSheet(
            f"QPushButton {{ background: transparent; border: 1px dashed {TEXT_SECONDARY};"
            f" border-radius: 8px; padding: 4px; }} QPushButton:hover {{ border-color: {ACCENT_BLUE}; }}")
        self._btn_save.clicked.connect(self._save_look)
        self._fill_grid()
        card.add_widget(box)
        return card

    def _fill_grid(self):
        """기본 테마, 내 테마, 저장 버튼 순서로 다시 배치"""
        for button in self._saved.values():
            self._grid.removeWidget(button)
            button.hide()
            button.deleteLater()
        self._saved = {}
        for name, data in self._cfg.saved_themes.items():
            look = read_saved_theme(data)
            button = SavedThemeButton(name, look)
            button.clicked.connect(lambda _, s=look: self._use_saved(s))
            button.delete_clicked.connect(lambda n=name: self._delete_look(n))
            self._saved[name] = button
        for i, button in enumerate([*self._presets.values(), *self._saved.values(), self._btn_save]):
            self._grid.addWidget(button, i // _PRESET_COLUMNS, i % _PRESET_COLUMNS)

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

        self._sld_strength = QSlider(Qt.Horizontal)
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
        """테마의 색을 모두 적용"""
        for f in fields(theme):
            setattr(self._theme, f.name, getattr(theme, f.name))
        self._apply()

    def _look(self) -> SavedTheme:
        """현재 모양 (색, 글꼴, 굵기)"""
        return SavedTheme(replace(self._theme), self._cfg.font_family, self._cfg.font_weight)

    def _use_saved(self, look: SavedTheme):
        """내 테마의 색, 글꼴, 굵기를 적용"""
        self._cfg.font_family, self._cfg.font_weight = look.font_family, look.font_weight
        self._use(look.theme)

    def _save_look(self):
        """현재 모양에 이름을 붙여 저장. 같은 이름이 있으면 바꿀지 확인"""
        saved = self._cfg.saved_themes
        number = next(n for n in range(1, len(saved) + 2) if tr("theme_save_default", n=n) not in saved)
        name, accepted = QInputDialog.getText(
            self, tr("theme_save_title"), tr("theme_save_name"), text=tr("theme_save_default", n=number))
        name = name.strip()
        if not accepted or not name:
            return
        if name in saved and not self._confirm("theme_save_title", "theme_replace_confirm", name):
            return
        saved[name] = asdict(self._look())
        self._fill_grid()
        self._apply()

    def _delete_look(self, name: str):
        """내 테마 삭제. 지금 쓰는 모양은 그대로 둠"""
        if self._confirm("theme_delete", "theme_delete_confirm", name):
            del self._cfg.saved_themes[name]
            self._fill_grid()
            self._apply()

    def _confirm(self, title: str, text: str, name: str) -> bool:
        return QMessageBox.question(
            self, tr(title), tr(text, name=name),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes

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
        """현재 모양을 버튼, 글꼴 칸, 미리 보기에 반영"""
        look = self._look()
        for button in self._saved.values():
            button.setChecked(button.look() == look)
        in_saved = any(button.isChecked() for button in self._saved.values())
        for button in self._presets.values():
            button.setChecked(not in_saved and button.look().theme == look.theme)
        self._cmb_font.select(self._cfg.font_family)
        self._cmb_weight.blockSignals(True)
        self._cmb_weight.setCurrentIndex(max(0, self._cmb_weight.findData(self._cfg.font_weight)))
        self._cmb_weight.blockSignals(False)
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
