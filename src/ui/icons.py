"""관리 창의 아이콘. Windows에 들어 있는 아이콘 글꼴을 써서 굵기와 크기가 모두 같음.

Windows 11은 Segoe Fluent Icons, 10은 Segoe MDL2 Assets이고 글자 번호는 같다.
이모지나 특수 문자(⚙, ◉ 등)는 글꼴마다 색과 크기가 달라지므로 아이콘으로 쓰지 말 것.
"""
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter

_FAMILIES = ["Segoe Fluent Icons", "Segoe MDL2 Assets"]

# 이름 → 아이콘 글꼴의 글자
GLYPHS = {
    "now_playing": "\uE8D6",
    "library": "\uE8F1",
    "settings": "\uE713",
    "themes": "\uE790",
    "help": "\uE897",
    "refresh": "\uE72C",
    "delete": "\uE74D",
    "more": "\uE712",
    "undo": "\uE7A7",
    "choose": "\uE8FD",
    "translate": "\uF2B7",
    "add": "\uE710",
    "close": "\uE711",
    "grip": "\uE76F",
    "log": "\uE8A5",
    "overlay": "\uE7B3",
    "lock": "\uE72E",
    "offset": "\uE916",
    "quit": "\uE7E8",
    "submenu": "\uE76C",
    "update": "\uE896",
    "check": "\uE73E",
    "pick_color": "\uEF3C",
    "previous": "\uE892",
    "next": "\uE893",
    "play": "\uE768",
    "pause": "\uE769",
    "repeat": "\uE8ED",
}


def paint_icon(painter: QPainter, area: QRectF, name: str, color: QColor | str, size: int = 16):
    """영역 가운데에 아이콘을 그림"""
    painter.save()
    font = QFont(_FAMILIES)
    font.setPixelSize(size)
    font.setStyleStrategy(QFont.PreferAntialias)
    painter.setFont(font)
    painter.setPen(QColor(color))
    painter.drawText(area, Qt.AlignCenter, GLYPHS[name])
    painter.restore()
