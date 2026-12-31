"""관리 창의 색과 스타일시트.

색은 WindowColors 한곳에서 정하고, 위젯은 색을 직접 적지 않는다.
- 글자: widgets.text_style로 역할(tone)만 정함
- 직접 그리는 위젯: paintEvent에서 colors()를 읽음
그래서 테마를 바꿀 때 스타일시트만 다시 적용하면 된다.
"""
import ctypes
import sys
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtGui import QColor, QIcon
from PySide6.QtWidgets import QWidget

from src.config import ThemeConfig
from src.i18n import I18n
from src.ui import fonts

# 스타일시트에서 쓰는 그림 (화살표, 체크 표시)과 앱 아이콘
_ICONS = (Path(__file__).parent / "icons").as_posix()

_MIN_CONTRAST = 4.5         # 읽기 편한 글자의 최소 명암비 (WCAG AA)
_MIN_ACCENT_CONTRAST = 3.0  # 강조색의 최소 명암비
_MIN_SIGNAL_CONTRAST = 2.5  # 경고색의 최소 명암비


def app_icon() -> QIcon:
    """앱 아이콘 (크기별 그림이 들어 있음). 모양은 packaging/make_icon.py로 바꿈"""
    return QIcon(f"{_ICONS}/app.ico")


@dataclass(frozen=True)
class WindowColors:
    """관리 창의 색. 기본값은 기본 테마의 색.

    바탕과 글자는 무채색이고 색이 있는 것은 accent 하나뿐이다. 켜짐, 선택, 재생 중인 곡처럼
    눈에 띄어야 하는 것에만 쓰고, 경고색은 정말 문제가 있을 때만 쓴다.
    """
    background: str = "#161618"
    sidebar: str = "#1c1c1f"        # 왼쪽 메뉴와 제목 표시줄
    card: str = "#212124"           # 설정을 묶는 바탕, 펼친 목록
    border: str = "#313136"
    text: str = "#f1f1f3"
    secondary: str = "#a3a3ab"
    dim: str = "#5d5d65"            # 끈 항목
    accent: str = "#35d07f"         # 켜짐, 선택, 재생 중
    accent_hover: str = "#5fdb9a"
    on_accent: str = "#0b1a12"      # accent 위의 글자
    warning: str = "#e8a33d"
    danger: str = "#f0655d"

    @property
    def is_light(self) -> bool:
        return QColor(self.background).lightness() >= 128


def window_colors(theme: ThemeConfig) -> WindowColors:
    """오버레이 테마에서 관리 창의 색을 만듦. 배경의 투명도는 쓰지 않고, 읽기 어려운 조합은 바꿈"""
    default = ThemeConfig()
    if (theme.highlight, theme.text, theme.background) == (default.highlight, default.text, default.background):
        return WindowColors()
    background = _valid(theme.background, default.background)
    best = max("#ffffff", "#111418", key=lambda color: contrast(color, background))
    text = _valid(theme.text, default.text)
    if contrast(text, background) < _MIN_CONTRAST:
        text = best
    accent = _valid(theme.highlight, default.highlight)
    if contrast(accent, background) < _MIN_ACCENT_CONTRAST:
        accent = text
    # 보조 글자는 바탕색을 섞어 흐리게 하되, 읽을 수 있는 만큼만
    secondary = next((color for ratio in (0.59, 0.7, 0.8, 0.9)
                      if contrast(color := _mix(background, text, ratio), background) >= _MIN_CONTRAST), text)

    def _signal(on_dark: str, on_light: str) -> str:
        """경고처럼 뜻이 정해진 색. 바탕에서 더 잘 보이는 쪽을 쓰고, 둘 다 묻히면 글자색"""
        color = max(on_dark, on_light, key=lambda value: contrast(value, background))
        return color if contrast(color, background) >= _MIN_SIGNAL_CONTRAST else text

    return WindowColors(
        background=background, sidebar=_mix(background, text, 0.03), card=_mix(background, text, 0.05),
        border=_mix(background, text, 0.13), text=text, secondary=secondary, dim=_mix(background, text, 0.35),
        accent=accent, accent_hover=_mix(accent, text, 0.25),
        on_accent=max("#111113", "#ffffff", key=lambda color: contrast(color, accent)),
        warning=_signal("#e8a33d", "#8f5400"), danger=_signal("#f0655d", "#c62828"))


def contrast(a: str, b: str) -> float:
    """두 색의 명암비 (1~21)"""
    light, dark = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


def _luminance(value: str) -> float:
    """사람 눈에 보이는 밝기 (WCAG의 상대 휘도)"""
    def _linear(channel: float) -> float:
        return channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4
    color = QColor(value)
    return 0.2126 * _linear(color.redF()) + 0.7152 * _linear(color.greenF()) + 0.0722 * _linear(color.blueF())


def _valid(value: str, fallback: str) -> str:
    """색 문자열을 #rrggbb로 읽음. 설정 파일을 잘못 고친 경우에는 기본색"""
    color = QColor(value)
    return color.name() if color.isValid() else fallback


def _mix(a: str, b: str, ratio: float) -> str:
    """a에 b를 ratio만큼 섞은 색"""
    pairs = zip(QColor(a).getRgb()[:3], QColor(b).getRgb()[:3])
    return QColor(*(round(x + (y - x) * ratio) for x, y in pairs)).name()


def alpha(value: str, opacity: float) -> str:
    """반투명한 색의 스타일시트 표기"""
    color = QColor(value)
    return f"rgba({color.red()},{color.green()},{color.blue()},{opacity:.2f})"


_current = WindowColors()


def colors() -> WindowColors:
    """지금 관리 창에 쓰는 색"""
    return _current


def use_theme(theme: ThemeConfig) -> bool:
    """관리 창의 색을 테마에 맞춤. 바뀌었으면 True (창에 stylesheet()를 다시 적용해야 함)"""
    global _current
    previous, _current = _current, window_colors(theme)
    return _current != previous


def _font_families(language: str) -> str:
    """스타일시트의 글꼴 목록"""
    return ", ".join(f"'{name}'" for name in fonts.families(language))


def paint_title_bar(window: QWidget):
    """Windows가 그리는 제목 표시줄을 왼쪽 메뉴와 같은 색으로 칠함 (Windows 11. 그 전에는 어둡게만)"""
    if sys.platform != "win32":
        return
    c = colors()
    _set_window_attribute(window, 20, int(not c.is_light))    # DWMWA_USE_IMMERSIVE_DARK_MODE
    _set_window_attribute(window, 35, _bgr(c.sidebar))        # DWMWA_CAPTION_COLOR
    _set_window_attribute(window, 36, _bgr(c.secondary))      # DWMWA_TEXT_COLOR


def paint_popup(window: QWidget):
    """메뉴처럼 제목 표시줄이 없는 창의 모서리를 둥글게 하고 테두리 색을 맞춤 (Windows 11. 그 전에는 각진 모서리)"""
    if sys.platform != "win32":
        return
    _set_window_attribute(window, 33, 2)                      # DWMWA_WINDOW_CORNER_PREFERENCE: 둥글게
    _set_window_attribute(window, 34, _bgr(colors().border))  # DWMWA_BORDER_COLOR


def _set_window_attribute(window: QWidget, attribute: int, value: int):
    """Windows가 그리는 창 모양을 바꿈. 지원하지 않는 버전에서는 아무 일도 하지 않음"""
    data = ctypes.c_int(value)
    ctypes.windll.dwmapi.DwmSetWindowAttribute(
        ctypes.c_void_p(int(window.winId())), attribute, ctypes.byref(data), ctypes.sizeof(data))


def _bgr(value: str) -> int:
    """Windows의 색 표기"""
    color = QColor(value)
    return color.red() | color.green() << 8 | color.blue() << 16


def stylesheet() -> str:
    """지금 색으로 만든 앱 공통 스타일시트.

    영역은 선 대신 바탕의 밝기로 나눈다. 테두리는 입력칸을 고르거나 단축키를 기다릴 때처럼
    지금 상태를 알릴 때만 쓴다.

    크기와 간격은 8의 배수, 좁은 곳은 4의 배수. 테두리는 안쪽에 포함하므로 높이가 32인 칸은
    min-height 30에 테두리 1씩이다.
    """
    c = colors()
    shade = "_on_light" if c.is_light else ""
    check = "check" if QColor(c.on_accent).lightness() < 128 else "check_white"
    on_danger = max("#111113", "#ffffff", key=lambda color: contrast(color, c.danger))
    fill, fill_hover, fill_pressed = alpha(c.text, 0.07), alpha(c.text, 0.11), alpha(c.text, 0.16)
    css = f"""
QWidget {{
    background-color: transparent;
    color: {c.text};
    font-family: {_font_families(I18n.instance().current_language())};
    font-size: 14px;
}}

/* 창 배경 — 위의 QWidget 규칙보다 뒤에 있어야 적용됨 (색 고르기, 확인 창 포함) */
QMainWindow, QDialog, #contentFrame, #scrollContent {{
    background-color: {c.background};
}}
#sidebar {{
    background-color: {c.sidebar};
}}
QToolTip {{
    background-color: {c.card};
    color: {c.text};
    border: 1px solid {c.border};
    padding: 4px 8px;
}}

/* 화면 제목 */
#pageTitle {{
    font-size: 24px;
    font-weight: 600;
    letter-spacing: -0.4px;
}}
#songTitle {{
    font-size: 20px;
    font-weight: 600;
    letter-spacing: -0.2px;
}}

/* 설정·테마의 분류 */
#categoryBtn {{
    background-color: transparent;
    border: none;
    border-radius: 8px;
    min-height: 32px;
    padding: 0 12px;
    color: {c.secondary};
}}
#categoryBtn:hover {{
    color: {c.text};
    background-color: {alpha(c.text, 0.05)};
}}
#categoryBtn:pressed {{
    background-color: {fill_pressed};
}}
#categoryBtn[active="true"] {{
    background-color: {alpha(c.text, 0.10)};
    color: {c.text};
}}

/* 설정 묶음 */
#cardGroup {{
    background-color: {c.card};
    border-radius: 12px;
}}
#rowLine {{
    background-color: {alpha(c.text, 0.07)};
}}

/* 입력칸 */
QLineEdit, QSpinBox, QComboBox {{
    background-color: {fill};
    border: 1px solid transparent;
    border-radius: 8px;
    min-height: 30px;
    padding: 0 11px;
    color: {c.text};
    selection-background-color: {c.accent};
    selection-color: {c.on_accent};
}}
QLineEdit:hover, QSpinBox:hover, QComboBox:hover {{
    background-color: {fill_hover};
}}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus {{
    border-color: {c.accent};
}}
QLineEdit:disabled, QSpinBox:disabled, QComboBox:disabled {{
    color: {c.dim};
}}
QComboBox::drop-down {{
    border: none;
    width: 32px;
}}
QSpinBox {{
    padding-right: 24px;
    max-height: 30px;   /* 숫자 칸은 Qt가 위아래로 더 늘림 */
}}
QSpinBox > QLineEdit {{    /* 숫자 칸 안의 글자. 바깥 칸의 모양을 두 번 적용하지 않음 */
    background-color: transparent;
    border: none;
    min-height: 0;
    padding: 0;
}}
QSpinBox::up-button, QSpinBox::down-button {{
    subcontrol-origin: border;
    width: 24px;
    border: none;
    background-color: transparent;
}}
QSpinBox::up-button {{
    subcontrol-position: top right;
    border-top-right-radius: 8px;
}}
QSpinBox::down-button {{
    subcontrol-position: bottom right;
    border-bottom-right-radius: 8px;
}}
QSpinBox::up-button:hover, QSpinBox::down-button:hover {{
    background-color: {fill};
}}
QSpinBox::up-button:pressed, QSpinBox::down-button:pressed {{
    background-color: {fill_pressed};
}}
QSpinBox::up-arrow, QSpinBox::down-arrow, QComboBox::down-arrow {{
    width: 12px;
    height: 12px;
}}
QSpinBox::up-arrow {{
    image: url("{_ICONS}/arrow_up{shade}.svg");
}}
QSpinBox::down-arrow, QComboBox::down-arrow {{
    image: url("{_ICONS}/arrow_down{shade}.svg");
}}
QSpinBox::up-arrow:off, QSpinBox::up-arrow:disabled {{
    image: url("{_ICONS}/arrow_up_dim{shade}.svg");
}}
QSpinBox::down-arrow:off, QSpinBox::down-arrow:disabled, QComboBox::down-arrow:disabled {{
    image: url("{_ICONS}/arrow_down_dim{shade}.svg");
}}
QComboBox QAbstractItemView {{
    background-color: {c.card};
    border: 1px solid {c.border};
    outline: none;
    selection-background-color: {fill_pressed};
    selection-color: {c.text};
}}

/* 체크박스 (Qt가 여는 창에서 사용) */
QCheckBox {{
    spacing: 8px;
}}
QCheckBox::indicator {{
    width: 16px;
    height: 16px;
    border: 1px solid {c.dim};
    border-radius: 4px;
}}
QCheckBox::indicator:checked {{
    background-color: {c.accent};
    border-color: {c.accent};
    image: url("{_ICONS}/{check}.svg");
}}

/* 버튼 */
QPushButton {{
    background-color: {fill};
    border: 1px solid transparent;
    border-radius: 8px;
    padding: 0 15px;
    color: {c.text};
}}
.QPushButton, LabeledButton, HotkeyButton {{    /* 크기를 따로 정하는 버튼(아이콘, 테마 그림)은 제외 */
    min-height: 30px;
}}
QPushButton:hover {{
    background-color: {fill_hover};
}}
QPushButton:pressed {{
    background-color: {fill_pressed};
}}
QPushButton:focus {{
    border-color: {alpha(c.text, 0.35)};
}}
QPushButton:disabled {{
    color: {c.dim};
}}
#primaryBtn {{
    background-color: {c.accent};
    color: {c.on_accent};
    font-weight: 600;
}}
#primaryBtn:hover {{
    background-color: {c.accent_hover};
}}
#primaryBtn:disabled {{
    background-color: {fill};
    color: {c.dim};
}}
#dangerBtn {{
    background-color: {c.danger};
    color: {on_danger};
    font-weight: 600;
}}
#dangerBtn:hover {{
    background-color: {_mix(c.danger, c.text, 0.15)};
}}
#keyCap {{    /* 누르는 키를 알려 주는 글자 */
    background-color: {fill};
    border-radius: 8px;
    padding: 4px 8px;
}}
#hotkeyBtn[capturing="true"] {{
    border-color: {c.accent};
    color: {c.accent};
}}

/* 메뉴 */
QMenu {{
    background-color: {c.card};
    border: 1px solid {c.border};
    padding: 4px;
}}
QMenu::item {{
    padding: 8px 24px 8px 12px;
    border-radius: 4px;
}}
QMenu::item:selected {{
    background-color: {fill_hover};
}}
QMenu::separator {{
    height: 1px;
    margin: 4px 8px;
    background-color: {c.border};
}}

/* 스크롤바 */
QScrollBar:vertical {{
    background: transparent;
    width: 12px;
}}
QScrollBar::handle:vertical {{
    background: {alpha(c.text, 0.18)};
    border-radius: 2px;
    margin: 4px;
    min-height: 32px;
}}
QScrollBar::handle:vertical:hover {{
    background: {alpha(c.text, 0.34)};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0;
}}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: transparent;
}}

/* 목록 */
QListView, QPlainTextEdit {{
    background-color: transparent;
    border: none;
    outline: none;
}}
#candidateList, #lyricsPreview {{
    background-color: {c.card};
    border-radius: 12px;
    padding: 8px;
}}
QSplitter::handle {{
    background: transparent;
    width: 16px;
}}
QListView::item {{
    border-radius: 8px;
}}
QListView::item:hover {{
    background-color: {alpha(c.text, 0.05)};
}}
QListView::item:selected {{
    background-color: {alpha(c.text, 0.10)};
    color: {c.text};
}}

/* 막대 */
QSlider::groove:horizontal {{
    height: 4px;
    background: {alpha(c.text, 0.16)};
    border-radius: 2px;
}}
QSlider::handle:horizontal {{
    width: 16px;
    height: 16px;
    border-radius: 8px;
    background: {c.text};
    margin: -6px 0;
}}
QSlider::sub-page:horizontal {{
    background: {c.accent};
    border-radius: 2px;
}}
QSlider::handle:horizontal:disabled, QSlider::sub-page:horizontal:disabled {{
    background: {c.dim};
}}
"""
    return css + _text_rules(c)


# text_style에서 고를 수 있는 글자색의 역할과 크기
TONES = ("text", "secondary", "dim", "accent", "warning", "danger")
TEXT_SIZES = (12, 14, 16, 20)


def _text_rules(c: WindowColors) -> str:
    """widgets.text_style로 정한 역할과 크기의 규칙"""
    rules = [f'*[tone="{tone}"] {{ color: {getattr(c, tone)}; }}' for tone in TONES]
    rules += [f'*[textSize="{size}"] {{ font-size: {size}px; }}' for size in TEXT_SIZES]
    rules.append('*[strong="true"] { font-weight: 600; }')
    # 가나가 있는 제목은 한자까지 일본어 글꼴로 표시해 글자 모양이 섞이지 않게 함
    rules.append(f'*[script="ja"] {{ font-family: {_font_families("ja")}; }}')
    return "\n".join(rules)
