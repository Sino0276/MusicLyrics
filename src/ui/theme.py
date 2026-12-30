"""앱 전체 다크 테마 스타일시트 및 색상 상수"""
from pathlib import Path

# 스타일시트에서 쓰는 그림 (화살표, 체크 표시)
_ICONS = (Path(__file__).parent / "icons").as_posix()

# 색상 팔레트
BG_DARK = "#0d1117"
BG_CARD = "#161b22"
BG_SIDEBAR = "#0f1923"
ACCENT = "#00e676"          # 현재 가사 하이라이트 (초록)
ACCENT_BLUE = "#58a6ff"
TEXT_PRIMARY = "#e6edf3"
TEXT_SECONDARY = "#8b949e"
TEXT_DIM = "#484f58"
BORDER = "#30363d"
TOGGLE_ON = "#00e676"
TOGGLE_OFF = "#484f58"


APP_STYLESHEET = f"""
QWidget {{
    background-color: transparent;
    color: {TEXT_PRIMARY};
    font-family: 'Segoe UI', sans-serif;
    font-size: 13px;
}}

/* 창 배경 — 위의 QWidget 규칙보다 뒤에 있어야 적용됨 (색 고르기, 삭제 확인 창 포함) */
QMainWindow, QDialog {{
    background-color: {BG_DARK};
}}

/* 사이드바 */
#sidebar {{
    background-color: {BG_SIDEBAR};
    border-right: 1px solid {BORDER};
}}

#sidebarBtn {{
    background: transparent;
    border: none;
    color: {TEXT_SECONDARY};
    padding: 14px 0;
    text-align: center;
    font-size: 20px;
    border-radius: 0;
}}
#sidebarBtn:hover {{
    background-color: rgba(255,255,255,0.05);
    color: {TEXT_PRIMARY};
}}
#sidebarBtn[active="true"] {{
    color: {ACCENT};
    border-left: 3px solid {ACCENT};
    background-color: rgba(0,230,118,0.08);
}}

/* 콘텐츠 카드 */
#card {{
    background-color: {BG_CARD};
    border: 1px solid {BORDER};
    border-radius: 8px;
}}

/* 섹션 제목 */
#sectionTitle {{
    color: {TEXT_PRIMARY};
    font-size: 13px;
    font-weight: bold;
    padding-bottom: 4px;
    border-bottom: 1px solid {BORDER};
}}

/* 입력 위젯 */
QLineEdit, QSpinBox, QComboBox {{
    background-color: {BG_DARK};
    border: 1px solid {BORDER};
    border-radius: 6px;
    padding: 6px 10px;
    color: {TEXT_PRIMARY};
}}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus {{
    border-color: {ACCENT_BLUE};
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
    border-left: 1px solid {BORDER};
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
    background-color: {BORDER};
}}
QSpinBox::up-arrow, QSpinBox::down-arrow, QComboBox::down-arrow {{
    width: 10px;
    height: 10px;
}}
QSpinBox::up-arrow {{
    image: url("{_ICONS}/arrow_up.svg");
}}
QSpinBox::down-arrow, QComboBox::down-arrow {{
    image: url("{_ICONS}/arrow_down.svg");
}}
QSpinBox::up-arrow:off, QSpinBox::up-arrow:disabled {{
    image: url("{_ICONS}/arrow_up_dim.svg");
}}
QSpinBox::down-arrow:off, QSpinBox::down-arrow:disabled, QComboBox::down-arrow:disabled {{
    image: url("{_ICONS}/arrow_down_dim.svg");
}}
QComboBox QAbstractItemView {{
    background-color: {BG_CARD};
    border: 1px solid {BORDER};
    selection-background-color: {ACCENT_BLUE};
}}

/* 체크박스 */
QCheckBox {{
    color: {TEXT_PRIMARY};
    spacing: 8px;
}}
QCheckBox::indicator {{
    width: 16px;
    height: 16px;
    border: 1px solid {BORDER};
    border-radius: 4px;
    background-color: {BG_DARK};
}}
QCheckBox::indicator:checked {{
    background-color: {ACCENT_BLUE};
    border-color: {ACCENT_BLUE};
    image: url("{_ICONS}/check.svg");
}}

/* 버튼 */
QPushButton {{
    background-color: {BG_CARD};
    border: 1px solid {BORDER};
    border-radius: 6px;
    padding: 7px 16px;
    color: {TEXT_PRIMARY};
}}
QPushButton:hover {{
    background-color: rgba(255,255,255,0.08);
    border-color: {ACCENT_BLUE};
}}
QPushButton:pressed {{
    background-color: rgba(255,255,255,0.12);
}}
#primaryBtn {{
    background-color: {ACCENT_BLUE};
    border: none;
    color: #0d1117;
    font-weight: bold;
}}
#primaryBtn:hover {{
    background-color: #79b8ff;
}}

#primaryBtn:disabled {{
    background-color: {BORDER};
    color: {TEXT_SECONDARY};
}}

/* 스크롤바 */
QScrollBar:vertical {{
    background: {BG_DARK};
    width: 8px;
    border-radius: 4px;
}}
QScrollBar::handle:vertical {{
    background: {BORDER};
    border-radius: 4px;
    min-height: 30px;
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0;
}}

/* 리스트 */
QListWidget {{
    background-color: {BG_DARK};
    border: 1px solid {BORDER};
    border-radius: 6px;
}}
QListWidget::item {{
    padding: 6px 10px;
    border-radius: 4px;
}}
QListWidget::item:selected {{
    background-color: rgba(88,166,255,0.2);
    color: {ACCENT_BLUE};
}}
QListWidget::item:hover {{
    background-color: rgba(255,255,255,0.04);
}}

/* 슬라이더 */
QSlider::groove:horizontal {{
    height: 4px;
    background: {BORDER};
    border-radius: 2px;
}}
QSlider::handle:horizontal {{
    width: 14px;
    height: 14px;
    border-radius: 7px;
    background: {ACCENT_BLUE};
    margin: -5px 0;
}}
QSlider::sub-page:horizontal {{
    background: {ACCENT_BLUE};
    border-radius: 2px;
}}
/* 끈 항목은 흐리게 */
QSlider::handle:horizontal:disabled, QSlider::sub-page:horizontal:disabled {{
    background: {TEXT_DIM};
}}
"""
