"""관리 창의 색과 스타일시트.

색은 WindowColors 한곳에서 정하고, 위젯은 색을 직접 적지 않는다.
- 글자: widgets.text_style로 역할(tone)만 정함
- 직접 그리는 위젯: paintEvent에서 colors()를 읽음
그래서 테마를 바꿀 때 스타일시트만 다시 적용하면 된다.
"""
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtGui import QColor, QIcon

from src.config import ThemeConfig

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
    """관리 창의 색. 기본값은 기본 테마의 색"""
    background: str = "#0d1117"
    card: str = "#161b22"
    sidebar: str = "#0f1923"
    border: str = "#30363d"
    text: str = "#e6edf3"
    secondary: str = "#8b949e"
    dim: str = "#484f58"
    accent: str = "#00e676"         # 켜짐, 선택한 메뉴
    link: str = "#58a6ff"           # 누르거나 입력하는 것
    link_hover: str = "#79b8ff"
    on_link: str = "#0d1117"        # link 위의 글자
    warning: str = "#ffa500"
    danger: str = "#ff5a5a"
    special: str = "#bb86fc"        # 로컬 파일 표시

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
        background=background, card=_mix(background, text, 0.045), sidebar=_mix(background, accent, 0.05),
        border=_mix(background, text, 0.17), text=text, secondary=secondary, dim=_mix(background, text, 0.35),
        accent=accent, link=accent, link_hover=_mix(accent, text, 0.25),
        on_link=max("#0d1117", "#ffffff", key=lambda color: contrast(color, accent)),
        warning=_signal("#ffa500", "#8f5400"), danger=_signal("#ff5a5a", "#c62828"),
        special=_signal("#bb86fc", "#7132b8"))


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


def stylesheet() -> str:
    """지금 색으로 만든 앱 공통 스타일시트"""
    c = colors()
    shade = "_on_light" if c.is_light else ""
    check = "check" if QColor(c.on_link).lightness() < 128 else "check_white"
    css = f"""
QWidget {{
    background-color: transparent;
    color: {c.text};
    font-family: 'Segoe UI', sans-serif;
    font-size: 13px;
}}

/* 창 배경 — 위의 QWidget 규칙보다 뒤에 있어야 적용됨 (색 고르기, 삭제 확인 창 포함) */
QMainWindow, QDialog {{
    background-color: {c.background};
}}

/* 사이드바 */
#sidebar {{
    background-color: {c.sidebar};
    border-right: 1px solid {c.border};
}}

#sidebarBtn {{
    background: transparent;
    border: none;
    color: {c.secondary};
    padding: 14px 0;
    text-align: center;
    font-size: 20px;
    border-radius: 0;
}}
#sidebarBtn:hover {{
    background-color: {alpha(c.text, 0.05)};
    color: {c.text};
}}
#sidebarBtn[active="true"] {{
    color: {c.accent};
    border-left: 3px solid {c.accent};
    background-color: {alpha(c.accent, 0.08)};
}}

/* 창의 영역 */
#contentFrame, #scrollContent {{
    background-color: {c.background};
}}
#nowPlayingPanel {{
    background-color: {c.card};
    border-bottom: 1px solid {c.border};
}}
#albumArt {{
    background-color: {c.card};
    border: 1px solid {c.border};
    border-radius: 6px;
    color: {c.secondary};
    font-size: 28px;
}}
#lyricsPreview {{
    background-color: {c.card};
    border: 1px solid {c.border};
    border-radius: 6px;
    padding: 6px;
}}

/* 설정의 분류 메뉴 */
#categoryMenu {{
    border-right: 1px solid {c.border};
}}
#categoryBtn {{
    background-color: transparent;
    border: none;
    border-radius: 6px;
    padding: 9px 12px;
    text-align: left;
    color: {c.secondary};
}}
#categoryBtn:hover {{
    background-color: {alpha(c.text, 0.05)};
    color: {c.text};
}}
#categoryBtn[active="true"] {{
    background-color: {alpha(c.accent, 0.12)};
    color: {c.accent};
    font-weight: bold;
}}

/* 콘텐츠 카드 */
#card {{
    background-color: {c.card};
    border: 1px solid {c.border};
    border-radius: 8px;
}}

/* 섹션 제목 */
#sectionTitle {{
    color: {c.secondary};
    font-size: 11px;
    font-weight: bold;
    letter-spacing: 1px;
    text-transform: uppercase;
    padding-bottom: 4px;
    border-bottom: 1px solid {c.border};
}}

/* 입력 위젯 */
QLineEdit, QSpinBox, QComboBox {{
    background-color: {c.background};
    border: 1px solid {c.border};
    border-radius: 6px;
    padding: 6px 10px;
    color: {c.text};
    selection-background-color: {c.link};
    selection-color: {c.on_link};
}}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus {{
    border-color: {c.link};
}}
QComboBox::drop-down {{
    border: none;
    width: 26px;
}}
QSpinBox {{
    padding-right: 26px;
}}
QSpinBox::up-button, QSpinBox::down-button {{
    subcontrol-origin: border;
    width: 22px;
    border: none;
    border-left: 1px solid {c.border};
    background-color: transparent;
}}
QSpinBox::up-button {{
    subcontrol-position: top right;
    border-top-right-radius: 6px;
}}
QSpinBox::down-button {{
    subcontrol-position: bottom right;
    border-bottom-right-radius: 6px;
}}
QSpinBox::up-button:hover, QSpinBox::down-button:hover {{
    background-color: {c.border};
}}
QSpinBox::up-arrow, QSpinBox::down-arrow, QComboBox::down-arrow {{
    width: 10px;
    height: 10px;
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
    selection-background-color: {c.link};
    selection-color: {c.on_link};
}}

/* 체크박스 */
QCheckBox {{
    color: {c.text};
    spacing: 8px;
}}
QCheckBox::indicator {{
    width: 16px;
    height: 16px;
    border: 1px solid {c.border};
    border-radius: 4px;
    background-color: {c.background};
}}
QCheckBox::indicator:checked {{
    background-color: {c.link};
    border-color: {c.link};
    image: url("{_ICONS}/{check}.svg");
}}

/* 버튼 */
QPushButton:disabled {{
    color: {c.dim};
    background-color: transparent;
}}
QPushButton {{
    background-color: {c.card};
    border: 1px solid {c.border};
    border-radius: 6px;
    padding: 7px 16px;
    color: {c.text};
}}
QPushButton:hover {{
    background-color: {alpha(c.text, 0.08)};
    border-color: {c.link};
}}
QPushButton:pressed {{
    background-color: {alpha(c.text, 0.12)};
}}
#primaryBtn {{
    background-color: {c.link};
    border: none;
    color: {c.on_link};
    font-weight: bold;
}}
#primaryBtn:hover {{
    background-color: {c.link_hover};
}}

#primaryBtn:disabled {{
    background-color: {c.border};
    color: {c.secondary};
}}

/* 스크롤바 */
QScrollBar:vertical {{
    background: {c.background};
    width: 8px;
    border-radius: 4px;
}}
QScrollBar::handle:vertical {{
    background: {c.border};
    border-radius: 4px;
    min-height: 30px;
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0;
}}

/* 리스트 */
QListWidget {{
    background-color: {c.background};
    border: 1px solid {c.border};
    border-radius: 6px;
}}
QListWidget::item {{
    padding: 6px 10px;
    border-radius: 4px;
}}
QListWidget::item:selected {{
    background-color: {alpha(c.link, 0.2)};
    color: {c.link};
}}
QListWidget::item:hover {{
    background-color: {alpha(c.text, 0.04)};
}}

/* 슬라이더 */
QSlider::groove:horizontal {{
    height: 4px;
    background: {c.border};
    border-radius: 2px;
}}
QSlider::handle:horizontal {{
    width: 14px;
    height: 14px;
    border-radius: 7px;
    background: {c.link};
    margin: -5px 0;
}}
QSlider::sub-page:horizontal {{
    background: {c.link};
    border-radius: 2px;
}}
/* 끈 항목은 흐리게 */
QSlider::handle:horizontal:disabled, QSlider::sub-page:horizontal:disabled {{
    background: {c.dim};
}}

/* 저장된 가사 목록 */
#libraryList {{
    background: transparent;
    border: none;
}}
#libraryList::item {{
    background: {c.card};
    border: 1px solid {c.border};
    border-radius: 6px;
    padding: 0;
    margin: 1px 0;
}}
#libraryList::item:hover {{
    border-color: {c.link};
}}

/* 단축키와 테마 저장 버튼 */
#hotkeyBtn {{
    color: {c.link};
    padding: 3px 8px;
    border-radius: 4px;
}}
#hotkeyBtn[capturing="true"] {{
    border-color: {c.link};
}}
#saveThemeBtn {{
    background: transparent;
    border: 1px dashed {c.secondary};
    border-radius: 8px;
    padding: 4px;
}}
#saveThemeBtn:hover {{
    border-color: {c.link};
}}
"""
    return css + _text_rules(c)


# text_style에서 고를 수 있는 글자색의 역할과 크기
TONES = ("text", "secondary", "dim", "accent", "link", "warning", "danger", "special")
TEXT_SIZES = (10, 11, 12, 14)


def _text_rules(c: WindowColors) -> str:
    """widgets.text_style로 정한 역할과 크기의 규칙"""
    rules = [f'*[tone="{tone}"] {{ color: {getattr(c, tone)}; }}' for tone in TONES]
    rules += [f'*[textSize="{size}"] {{ font-size: {size}px; }}' for size in TEXT_SIZES]
    rules.append('*[strong="true"] { font-weight: bold; }')
    for tone in ("warning", "danger"):   # 지우는 버튼처럼 주의해서 누를 버튼
        color = getattr(c, tone)
        rules.append(f'QPushButton[tone="{tone}"] {{ border-color: {alpha(color, 0.35)}; }}')
        rules.append(f'QPushButton[tone="{tone}"]:hover {{ background: {alpha(color, 0.12)};'
                     f' border-color: {alpha(color, 0.7)}; }}')
    rules.append('QPushButton[compact="true"] { padding: 0 6px; }')   # 높이가 낮은 버튼
    return "\n".join(rules)
