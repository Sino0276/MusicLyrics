"""관리 창의 아이콘. Windows에 들어 있는 아이콘 글꼴을 써서 굵기와 크기가 모두 같음.

Windows 11은 Segoe Fluent Icons, 10은 Segoe MDL2 Assets이고 글자 번호는 같다.
각져 보이는 재생 조작 아이콘만 직접 그린다(_SHAPES).
이모지나 특수 문자(⚙, ◉ 등)는 글꼴마다 색과 크기가 달라지므로 아이콘으로 쓰지 말 것.
"""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF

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
}

_GRID = 16   # 직접 그리는 아이콘의 좌표 범위


def _fill_triangle(p: QPainter, left: float, right: float, half: float):
    """모서리가 둥근 삼각형. 뾰족한 끝이 right 쪽"""
    p.setPen(QPen(p.brush(), 2.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))   # 굵고 둥근 테두리가 모서리를 깎음
    p.drawPolygon(QPolygonF([QPointF(left, 8 - half), QPointF(right, 8), QPointF(left, 8 + half)]))


def _fill_bar(p: QPainter, x: float, y: float, width: float):
    """양 끝이 둥근 세로 막대. 위아래 가운데에 놓음"""
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(QRectF(x, y, width, _GRID - 2 * y), width / 2, width / 2)


def _paint_play(p: QPainter):
    _fill_triangle(p, 4.9, 12.7, 4.6)


def _paint_pause(p: QPainter):
    _fill_bar(p, 3.4, 2.2, 3.4)
    _fill_bar(p, 9.2, 2.2, 3.4)


def _paint_next(p: QPainter):
    _fill_triangle(p, 3.3, 9.3, 3.8)
    _fill_bar(p, 12.1, 3.0, 2.0)


def _paint_previous(p: QPainter):
    """다음 곡 아이콘을 좌우로 뒤집음"""
    p.translate(_GRID, 0)
    p.scale(-1, 1)
    _paint_next(p)


def _paint_repeat(p: QPainter):
    """둥글게 도는 화살표 두 개와 가운데의 1"""
    p.setPen(QPen(p.brush(), 1.3, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    for _ in range(2):   # 위쪽 절반을 그린 뒤 반 바퀴 돌려 아래쪽도 그림
        path = QPainterPath(QPointF(1.2, 8.0))
        path.lineTo(1.2, 6.6)
        path.cubicTo(1.2, 4.4, 2.6, 3.0, 4.8, 3.0)
        path.lineTo(12.6, 3.0)
        path.moveTo(10.9, 1.2)
        path.lineTo(12.7, 3.0)
        path.lineTo(10.9, 4.8)
        p.drawPath(path)
        p.translate(_GRID, _GRID)
        p.rotate(180)
    p.drawPolyline(QPolygonF([QPointF(7.2, 6.7), QPointF(8.4, 6.0), QPointF(8.4, 10.0)]))


# 아이콘 글꼴의 모양이 각져서 직접 그리는 아이콘
_SHAPES = {
    "previous": _paint_previous,
    "next": _paint_next,
    "play": _paint_play,
    "pause": _paint_pause,
    "repeat": _paint_repeat,
}


def paint_icon(painter: QPainter, area: QRectF, name: str, color: QColor | str, size: int = 16):
    """영역 가운데에 아이콘을 그림"""
    painter.save()
    if name in _SHAPES:
        painter.setRenderHint(QPainter.Antialiasing)
        painter.translate(area.center() - QPointF(size / 2, size / 2))
        painter.scale(size / _GRID, size / _GRID)
        painter.setBrush(QColor(color))
        _SHAPES[name](painter)
        painter.restore()
        return
    font = QFont(_FAMILIES)
    font.setPixelSize(size)
    font.setStyleStrategy(QFont.PreferAntialias)
    painter.setFont(font)
    painter.setPen(QColor(color))
    painter.drawText(area, Qt.AlignCenter, GLYPHS[name])
    painter.restore()
