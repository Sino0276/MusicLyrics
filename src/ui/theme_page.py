"""테마 페이지 — 오버레이의 색, 글꼴, 줄 전환 애니메이션, 내 테마 저장"""
from dataclasses import asdict

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor, QFont, QFontDatabase, QIcon, QPainter, QPainterPath, QPen, QPixmap,
)
from PySide6.QtWidgets import (
    QComboBox, QGridLayout, QLabel, QPushButton, QSlider,
    QSpinBox, QVBoxLayout, QWidget,
)

from src.config import OverlayConfig, SavedTheme
from src.i18n import I18n, tr
from src.sync.engine import LyricState
from src.ui.category_view import CategoryView
from src.ui.lyrics_view import LyricsStyle, LyricsView
from src.ui import color_dialog, dialogs, fonts, looks, theme
from src.ui.overlay_colors import OUTLINE_OFFSETS, PRESETS, OverlayColors
from src.ui.icons import paint_icon
from src.ui.widgets import (
    IconButton, SectionCard, ToggleSwitch, ignore_wheel, leave_undo_to_window, note,
    show_checked,
)

_CATEGORIES = ("presets", "effects", "font", "colors")
_PRESET_COLUMNS = 4
_PRESET_SIZE = (120, 120)   # 창을 가장 작게 해도 네 칸이 들어가는 크기
_SWATCH = 16                # 색 버튼에 칠하는 동그라미의 크기
_COLOR_FIELDS = ("highlight", "text", "background")
_WEIGHTS = ("regular", "current", "bold")
_PREVIEW_LINES = 100
_PREVIEW_FONT_SIZE = 15

# 화면 언어의 글자가 있는 글꼴을 목록 앞에 두기 위한 구분
_WRITING_SYSTEMS = {"ko": QFontDatabase.Korean, "ja": QFontDatabase.Japanese, "en": QFontDatabase.Latin}


def font_groups(language: str) -> tuple[list[str], list[str]]:
    """설치된 글꼴을 (화면 언어의 글자가 있는 글꼴, 나머지)로 나눔"""
    families = [f for f in QFontDatabase.families()
                if not f.startswith("@") and f != fonts.DEFAULT and not QFontDatabase.isPrivateFamily(f)]
    supported = set(QFontDatabase.families(_WRITING_SYSTEMS.get(language, QFontDatabase.Latin)))
    return [f for f in families if f in supported], [f for f in families if f not in supported]


def paint_backdrop(painter: QPainter, rect: QRect, colors: OverlayColors):
    """오버레이 배경. 비치는 정도가 보이도록 뒤에 어두운 면과 밝은 면을 비스듬히 나눠 깖"""
    painter.setRenderHint(QPainter.Antialiasing)
    clip = QPainterPath()
    clip.addRoundedRect(QRectF(rect), 8, 8)
    painter.save()
    painter.setClipPath(clip)
    painter.fillRect(rect, QColor("#4c5360"))
    slant = rect.height() / 4
    bright = QPainterPath(QPointF(rect.center().x() + slant, rect.top()))
    for corner in (rect.topRight() + QPoint(1, 0), rect.bottomRight() + QPoint(1, 1)):
        bright.lineTo(QPointF(corner))
    bright.lineTo(rect.center().x() - slant, rect.bottom() + 1)
    painter.fillPath(bright, QColor("#b9b4aa"))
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


def swatch(color: QColor) -> QIcon:
    """색을 칠한 동그라미. 바탕과 같은 색이어도 보이도록 가는 테두리를 두름"""
    scale = 3   # 화면 배율이 높아도 선명하도록 크게 그려 둠
    image = QPixmap(_SWATCH * scale, _SWATCH * scale)
    image.setDevicePixelRatio(scale)
    image.fill(Qt.transparent)
    p = QPainter(image)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(QPen(QColor(128, 128, 128, 160), 1))
    p.setBrush(color)
    p.drawEllipse(QRectF(0.5, 0.5, _SWATCH - 1, _SWATCH - 1))
    p.end()
    return QIcon(image)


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
        self.setMinimumSize(*_PRESET_SIZE)

    def look(self) -> SavedTheme:
        return self._look

    def paintEvent(self, _event):
        p = QPainter(self)
        base_font = QFont(p.font())
        if self._look.font_family:
            p.setFont(QFont(self._look.font_family))
        sample = self.rect().adjusted(4, 4, -4, -32)
        paint_sample(p, sample, self._look, 13)
        p.setFont(base_font)
        colors = theme.colors()
        chosen, hovered = self.isChecked(), self.underMouse() or self.hasFocus()
        if chosen or hovered:   # 그림과 조금 떨어진 테두리로 고른 테마를 표시
            ring = QColor(colors.accent if chosen else colors.text)
            ring.setAlphaF(1 if chosen else 0.25)
            p.setPen(QPen(ring, 2))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(QRectF(sample).adjusted(-3, -3, 3, 3), 11, 11)
        p.setPen(QColor(colors.text if chosen or hovered else colors.secondary))
        area = self.rect().adjusted(8, self.height() - 24, -8, 0)
        p.drawText(area, Qt.AlignCenter, p.fontMetrics().elidedText(self._title, Qt.ElideRight, area.width()))
        p.end()


class SaveLookButton(QPushButton):
    """지금 모양을 내 테마로 저장하는 칸. 테마와 같은 자리를 차지함"""

    def __init__(self, title: str, parent=None):
        super().__init__(title, parent)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumSize(*_PRESET_SIZE)

    def paintEvent(self, _event):
        colors = theme.colors()
        active = self.underMouse() or self.hasFocus()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        area = QRectF(self.rect()).adjusted(4, 4, -4, -32)
        fill = QColor(colors.text)
        fill.setAlphaF(0.16 if self.isDown() else 0.11 if active else 0.07)
        p.setPen(Qt.NoPen)
        p.setBrush(fill)
        p.drawRoundedRect(area, 8, 8)
        color = colors.text if active else colors.secondary
        paint_icon(p, area, "add", color, 18)
        p.setPen(QColor(color))
        p.drawText(self.rect().adjusted(0, self.height() - 24, 0, 0), Qt.AlignCenter, self.text())


class _DeleteButton(IconButton):
    """테마 그림 위에 놓는 삭제 버튼. 어떤 색 위에서도 보이게 어두운 바탕을 깖"""

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 210 if self.underMouse() or self.hasFocus() else 130))
        p.drawEllipse(self.rect())
        paint_icon(p, QRectF(self.rect()), "close", "#ffffff", 8)


class SavedThemeButton(PresetButton):
    """내 테마. 오른쪽 위에 삭제 버튼이 있음"""

    delete_clicked = Signal()

    def __init__(self, title: str, look: SavedTheme, parent=None):
        super().__init__(title, look, parent)
        self._btn_delete = _DeleteButton("close", tr("theme_delete"), 24, self)
        self._btn_delete.clicked.connect(self.delete_clicked)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._btn_delete.move(self.width() - 32, 8)


class OverlayPreview(QWidget):
    """현재 설정한 모양을 실제 가사 위젯으로 보여 줌"""

    def __init__(self, cfg: OverlayConfig, parent=None):
        super().__init__(parent)
        self._cfg = cfg
        self._line = 1
        self.setFixedHeight(128)
        self._view = LyricsView()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 8, 16, 8)
        layout.setSpacing(0)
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


class ThemePage(CategoryView):
    """오버레이 모양 페이지. 미리 보기는 어느 분류에서나 위에 남아 있음"""

    changed = Signal()   # 모양이 바뀜 (설정에는 이미 반영됨)

    def __init__(self, cfg: OverlayConfig, parent=None):
        super().__init__(tr("nav_themes"), parent)
        self._cfg = cfg
        self._theme = cfg.theme
        self._presets: dict[str, PresetButton] = {}
        self._saved: dict[str, SavedThemeButton] = {}
        self._color_buttons: dict[str, QPushButton] = {}
        self._preview = OverlayPreview(cfg)
        self.set_header(self._preview)
        for name in _CATEGORIES:
            self.add_category(name, tr(f"theme_menu_{name}"), [getattr(self, f"_build_{name}")()])
        ignore_wheel(self)
        leave_undo_to_window(self)
        self.show_category(_CATEGORIES[0])
        self.refresh()

    def _build_presets(self) -> QWidget:
        """기본 테마와 내 테마 목록"""
        page = QWidget()   # 그림이 이미 묶음처럼 보이므로 바탕을 한 겹 더 깔지 않음
        column = QVBoxLayout(page)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(16)
        box = QWidget()
        self._grid = QGridLayout(box)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setSpacing(16)
        self._btn_save = SaveLookButton(tr("theme_save"))
        self._btn_save.clicked.connect(self._save_look)
        self._fill_grid()
        column.addWidget(box)
        column.addWidget(note(tr("theme_hint")))
        return page

    def _fill_grid(self):
        """기본 테마, 내 테마, 저장 버튼 순서로 다시 배치"""
        for button in self._theme_buttons():
            self._grid.removeWidget(button)
            button.hide()
            button.deleteLater()
        self._choices = looks.choices(self._cfg)
        presets = []
        self._saved = {}
        for choice in self._choices:
            if choice.is_saved:
                button = self._saved[choice.title] = SavedThemeButton(choice.title, choice.look)
                button.delete_clicked.connect(lambda n=choice.title: self._delete_look(n))
            else:
                button = PresetButton(choice.title, choice.look)
                presets.append(button)
            button.toggled.connect(lambda _, c=choice: self._use(c))
        self._presets = dict(zip(PRESETS, presets))
        for i, button in enumerate([*self._theme_buttons(), self._btn_save]):
            self._grid.addWidget(button, i // _PRESET_COLUMNS, i % _PRESET_COLUMNS)

    def _theme_buttons(self) -> list[PresetButton]:
        """테마 버튼을 목록 순서대로"""
        return [*self._presets.values(), *self._saved.values()]

    def _build_colors(self) -> SectionCard:
        """항목별 색 바꾸기"""
        card = SectionCard()
        for name in _COLOR_FIELDS:
            button = QPushButton()
            button.setFixedWidth(120)
            button.setIconSize(QSize(_SWATCH, _SWATCH))
            button.clicked.connect(lambda _, n=name: self._pick_color(n))
            card.add_row(tr(f"theme_{name}_color"), button)
            self._color_buttons[name] = button
        self._spn_opacity = QSpinBox()
        self._spn_opacity.setRange(0, 100)
        self._spn_opacity.setSingleStep(5)
        self._spn_opacity.setSuffix(" %")
        self._spn_opacity.setFixedWidth(120)
        self._spn_opacity.valueChanged.connect(self._on_opacity_changed)
        card.add_row(tr("theme_background_opacity"), self._spn_opacity)
        return card

    def _build_font(self) -> SectionCard:
        """글꼴과 굵기"""
        card = SectionCard()
        self._cmb_font = FontCombo(self._cfg.font_family)
        self._cmb_font.setFixedWidth(272)
        self._cmb_font.currentIndexChanged.connect(
            lambda _: self._set("font_family", self._cmb_font.currentData()))
        card.add_row(tr("theme_font"), self._cmb_font)

        self._cmb_weight = QComboBox()
        self._cmb_weight.setFixedWidth(272)
        for weight in _WEIGHTS:
            self._cmb_weight.addItem(tr(f"theme_weight_{weight}"), weight)
        self._cmb_weight.currentIndexChanged.connect(
            lambda _: self._set("font_weight", self._cmb_weight.currentData()))
        card.add_row(tr("theme_weight"), self._cmb_weight)
        return card

    def _build_effects(self) -> SectionCard:
        """줄 전환 애니메이션 켜기와 강도, 위아래 흐리게"""
        card = SectionCard()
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
        self._lbl_strength.setFixedWidth(48)
        self._lbl_strength.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self._sld_strength.valueChanged.connect(self._on_strength_changed)
        card.add_row(tr("theme_animation_strength"), self._sld_strength,
                     tr("theme_animation_hint")).addWidget(self._lbl_strength)

        self._toggle_fade = ToggleSwitch(self._cfg.edge_fade)
        self._toggle_fade.toggled.connect(lambda enabled: self._set("edge_fade", enabled))
        card.add_row(tr("theme_edge_fade"), self._toggle_fade)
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

    def _use(self, choice: looks.Choice):
        """목록에서 고른 모양을 적용"""
        looks.use(self._cfg, choice)
        self._apply()

    def _save_look(self):
        """현재 모양에 이름을 붙여 저장. 같은 이름이 있으면 바꿀지 확인"""
        saved = self._cfg.saved_themes
        number = next(n for n in range(1, len(saved) + 2) if tr("theme_save_default", n=n) not in saved)
        name = dialogs.ask_text(self, tr("theme_save_title"), tr("theme_save_name"), tr("dialog_save"),
                                text=tr("theme_save_default", n=number))
        if not name:
            return
        if name in saved and not dialogs.confirm(
                self, tr("theme_save_title"), tr("theme_replace_confirm", name=name), tr("theme_replace"),
                tr("theme_undo_details")):
            return
        saved[name] = asdict(looks.current_look(self._cfg))
        self._fill_grid()
        self._apply()

    def _delete_look(self, name: str):
        """내 테마 삭제. 지금 쓰는 모양은 그대로 둠"""
        if dialogs.confirm(self, tr("theme_delete"), tr("theme_delete_confirm", name=name), tr("lib_delete"),
                           tr("theme_undo_details"), danger=True):
            del self._cfg.saved_themes[name]
            self._fill_grid()
            self._apply()

    def _pick_color(self, name: str):
        """색 고르기 창을 열고, 고르면 적용"""
        suggestions = [getattr(preset, name) for preset in PRESETS.values()]
        color = color_dialog.pick_color(
            self, tr(f"theme_{name}_color"), QColor(getattr(self._theme, name)), suggestions)
        if color:
            setattr(self._theme, name, color.name())
            self._apply()

    def _on_opacity_changed(self, value: int):
        self._theme.background_opacity = value
        self._apply()

    def _apply(self):
        self.refresh()
        self.changed.emit()

    def refresh(self):
        """현재 모양을 버튼, 글꼴 칸, 미리 보기에 반영 (트레이에서 바꾸거나 백업을 불러왔을 때도 호출됨)"""
        if looks.choices(self._cfg) != self._choices:
            self._fill_grid()
        for button, chosen in zip(self._theme_buttons(), looks.selected(self._cfg, self._choices)):
            show_checked(button, chosen)
        self._cmb_font.select(self._cfg.font_family)
        self._cmb_weight.blockSignals(True)
        self._cmb_weight.setCurrentIndex(max(0, self._cmb_weight.findData(self._cfg.font_weight)))
        self._cmb_weight.blockSignals(False)
        for name, button in self._color_buttons.items():
            color = QColor(getattr(self._theme, name))
            button.setText(f" {color.name().upper()}")   # 동그라미와 조금 띄움
            button.setIcon(swatch(color))
        self._spn_opacity.blockSignals(True)
        self._spn_opacity.setValue(int(self._theme.background_opacity))
        self._spn_opacity.blockSignals(False)
        self._preview.refresh()
