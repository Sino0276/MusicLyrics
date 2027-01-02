"""관리 창과 메뉴의 아이콘. 끝과 모서리가 둥근 선으로 직접 그려, Windows 버전과 관계없이 굵기와 모양이 같음.

아이콘을 추가할 때는 ICONS에 넣는다. 좌표는 가로세로 16칸 기준이고, 선은 1.5~14.5 안에 둔다.
이모지나 특수 문자(⚙, ◉ 등)는 글꼴마다 색과 크기가 달라지므로 아이콘으로 쓰지 말 것.
"""
import math
from typing import Callable

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPolygonF

_GRID = 16
_LINE = 1.3          # 선 굵기
_CORNER = 2.4        # 채운 도형의 모서리를 깎는 테두리의 굵기

Shape = Callable[[QPainter], None]   # 선 색과 굵기가 정해진 QPainter에 그림


# ── 도형 ─────────────────────────────────────────────────────────────────

def _path(*steps: tuple, closed: bool = False) -> Shape:
    """이어진 선. 첫 점에서 시작해 (x, y)면 직선, 값이 여섯 개면 곡선(조절점 둘과 끝점)으로 이음"""
    path = QPainterPath(QPointF(*steps[0]))
    for step in steps[1:]:
        path.lineTo(*step) if len(step) == 2 else path.cubicTo(*step)
    if closed:
        path.closeSubpath()
    return lambda p: p.drawPath(path)


def _circle(x: float, y: float, radius: float) -> Shape:
    return lambda p: p.drawEllipse(QPointF(x, y), radius, radius)


def _arc(x: float, y: float, radius: float, start: float, sweep: float) -> Shape:
    """원의 일부. 각도는 오른쪽이 0이고 시계 반대 방향"""
    area = QRectF(x - radius, y - radius, radius * 2, radius * 2)
    return lambda p: p.drawArc(area, round(start * 16), round(sweep * 16))


def _box(x: float, y: float, width: float, height: float, radius: float) -> Shape:
    return lambda p: p.drawRoundedRect(QRectF(x, y, width, height), radius, radius)


def _gear(x: float, y: float, radius: float, teeth: int = 8) -> Shape:
    """톱니바퀴의 바깥선. 이의 모서리를 둥글게 함"""
    points = []
    for degree in range(0, 360, 3):
        angle = math.radians(degree)
        reach = radius + 0.75 * math.tanh(2.2 * math.cos(teeth * angle))
        points.append(QPointF(x + reach * math.cos(angle), y + reach * math.sin(angle)))
    return lambda p: p.drawPolygon(QPolygonF(points))


def _filled(shape: Shape, border: float = 0.0) -> Shape:
    """속을 채운 도형. border는 모서리를 둥글게 하는 테두리의 굵기"""
    def paint(p: QPainter):
        color = p.pen().color()
        p.save()
        p.setPen(QPen(color, border, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin) if border else Qt.NoPen)
        p.setBrush(color)
        shape(p)
        p.restore()
    return paint


def _dot(x: float, y: float, radius: float = 0.9) -> Shape:
    return _filled(_circle(x, y, radius))


def _triangle(left: float, right: float, half: float) -> Shape:
    """채운 삼각형. right 쪽이 뾰족함"""
    return _filled(_path((left, 8 - half), (right, 8), (left, 8 + half), closed=True), _CORNER)


def _bar(x: float, y: float, width: float) -> Shape:
    """양 끝이 둥근 채운 세로 막대. 위아래 가운데에 놓음"""
    return _filled(_box(x, y, width, _GRID - 2 * y, width / 2))


# ── 아이콘 ───────────────────────────────────────────────────────────────

_LOOP = (   # 도는 화살표
    _path((1.2, 8), (1.2, 6.6), (1.2, 4.4, 2.6, 3, 4.8, 3), (12.6, 3)), _path((10.9, 1.2), (12.7, 3), (10.9, 4.8)),
    _path((14.8, 8), (14.8, 9.4), (14.8, 11.6, 13.4, 13, 11.2, 13), (3.4, 13)),
    _path((5.1, 14.8), (3.3, 13), (5.1, 11.2)),
)

ICONS: dict[str, tuple[Shape, ...]] = {
    "now_playing": (   # 음표
        _path((5.5, 11.9), (5.5, 4.4), (5.5, 3.7, 5.9, 3.3, 6.5, 3.2), (12.3, 2.2),
              (13.0, 2.1, 13.5, 2.5, 13.5, 3.2), (13.5, 10.4)),
        _circle(3.7, 11.9, 1.8), _circle(11.7, 10.4, 1.8)),
    "library": (       # 꽂혀 있는 책
        _box(1.7, 2.5, 3.3, 11, 1.1), _box(5.0, 2.5, 3.3, 11, 1.1),
        _path((10.3, 3.5), (11.5, 3.2), (12.1, 3.1, 12.5, 3.3, 12.6, 3.9), (14.3, 11.8),
              (14.4, 12.4, 14.1, 12.8, 13.6, 12.9), (12.4, 13.2), (11.8, 13.3, 11.4, 13.1, 11.3, 12.5),
              (9.6, 4.6), (9.5, 4.0, 9.7, 3.6, 10.3, 3.5), closed=True)),
    "settings": (_gear(8, 8, 5.6), _circle(8, 8, 2.1)),
    "themes": (        # 물감판
        _path((8, 14.2), (4.5, 14.2, 1.8, 11.4, 1.8, 8), (1.8, 4.6, 4.6, 1.8, 8, 1.8),
              (11.4, 1.8, 14.2, 4.3, 14.2, 7.3), (14.2, 9.2, 12.8, 10.3, 11.1, 10.3), (10.0, 10.3),
              (8.8, 10.3, 8.3, 11.4, 8.9, 12.3), (9.5, 13.2, 9.0, 14.2, 8, 14.2), closed=True),
        _dot(4.9, 8.3), _dot(6.3, 5.2), _dot(9.7, 4.9), _dot(11.6, 7.3)),
    "help": (
        _circle(8, 8, 6.3), _path((6.1, 6.4), (6.1, 5.2, 6.9, 4.5, 8, 4.5), (9.1, 4.5, 9.9, 5.2, 9.9, 6.2),
                                  (9.9, 7.6, 8, 7.7, 8, 9.1)), _dot(8, 11.3, 0.8)),
    "refresh": (_arc(8, 8, 5.9, 24, 312), _path((13.5, 2.3), (13.5, 5.6), (10.2, 5.6))),
    "delete": (        # 휴지통
        _path((2.5, 4.3), (13.5, 4.3)),
        _path((3.9, 4.3), (4.5, 12.2), (4.6, 13.3, 5.2, 13.9, 6.2, 13.9), (9.8, 13.9),
              (10.8, 13.9, 11.4, 13.3, 11.5, 12.2), (12.1, 4.3)),
        _path((5.9, 4.1), (5.9, 3.4), (5.9, 2.5, 6.4, 2.0, 7.2, 2.0), (8.8, 2.0), (9.6, 2.0, 10.1, 2.5, 10.1, 3.4),
              (10.1, 4.1)),
        _path((6.6, 7.2), (6.6, 10.9)), _path((9.4, 7.2), (9.4, 10.9))),
    "more": (_dot(3, 8, 1.2), _dot(8, 8, 1.2), _dot(13, 8, 1.2)),
    "undo": (
        _path((5.6, 2.8), (2.4, 6), (5.6, 9.2)),
        _path((2.6, 6), (10, 6), (12.1, 6, 13.7, 7.6, 13.7, 9.6), (13.7, 11.6, 12.1, 13.2, 10, 13.2), (6.5, 13.2))),
    "choose": (        # 목록
        *(_dot(2.6, y) for y in (3.5, 8, 12.5)), *(_path((6, y), (14, y)) for y in (3.5, 8, 12.5))),
    "translate": (     # 한자와 A
        _path((1.6, 4), (9, 4)), _path((5.3, 2.1), (5.3, 4)),
        _path((7.4, 4), (6.9, 7, 5, 9.1, 2, 10.2)), _path((3.4, 6.2), (4.2, 7.7, 5.2, 8.8, 6.8, 9.6)),
        _path((8, 14), (11.2, 7.1), (14.4, 14)), _path((9.1, 11.8), (13.3, 11.8))),
    "add": (_path((8, 2.8), (8, 13.2)), _path((2.8, 8), (13.2, 8))),
    "close": (_path((3.5, 3.5), (12.5, 12.5)), _path((12.5, 3.5), (3.5, 12.5))),
    "grip": (_path((3, 6), (13, 6)), _path((3, 10), (13, 10))),
    "log": (           # 글이 적힌 종이
        _box(2.9, 1.8, 10.2, 12.4, 2.2), _path((5.7, 5.3), (10.3, 5.3)), _path((5.7, 8), (10.3, 8)),
        _path((5.7, 10.7), (8.2, 10.7))),
    "overlay": (       # 눈
        _path((1.5, 8), (3, 5.1, 5.3, 3.6, 8, 3.6), (10.7, 3.6, 13, 5.1, 14.5, 8),
              (13, 10.9, 10.7, 12.4, 8, 12.4), (5.3, 12.4, 3, 10.9, 1.5, 8), closed=True),
        _circle(8, 8, 2.1)),
    "lock": (
        _box(2.9, 7, 10.2, 7.2, 2.2), _dot(8, 10.6, 1.0),
        _path((5.1, 6.8), (5.1, 4.8), (5.1, 3.0, 6.3, 1.8, 8, 1.8), (9.7, 1.8, 10.9, 3.0, 10.9, 4.8), (10.9, 6.8))),
    "offset": (        # 초시계
        _circle(8, 9, 5.3), _path((8, 9), (8, 6.3)), _path((6.3, 1.7), (9.7, 1.7)), _path((12.5, 3.7), (13.3, 4.5))),
    "quit": (_arc(8, 8.6, 5.6, 125, 290), _path((8, 1.9), (8, 7.6))),
    "submenu": (_path((6, 3.5), (10.5, 8), (6, 12.5)),),
    "update": (        # 내려받기
        _path((8, 2), (8, 10)), _path((4.8, 7), (8, 10.2), (11.2, 7)),
        _path((2.3, 10.8), (2.3, 11.8), (2.3, 13.2, 3.1, 14, 4.5, 14), (11.5, 14), (12.9, 14, 13.7, 13.2, 13.7, 11.8),
              (13.7, 10.8))),
    "check": (_path((3, 8.5), (6.4, 11.9), (13, 4.6)),),
    "pick_color": (    # 스포이트
        _path((7.3, 4.1), (11.9, 8.7)),
        _path((9.0, 5.0), (10.9, 3.1), (11.8, 2.2, 12.9, 2.1, 13.4, 2.6), (13.9, 3.1, 13.8, 4.2, 12.9, 5.1), (11.0, 7.0)),
        _path((8.2, 5.8), (3.5, 10.5), (3.1, 10.9, 2.9, 11.3, 2.8, 11.8), (2.3, 13.7), (4.2, 13.2),
              (4.7, 13.1, 5.1, 12.9, 5.5, 12.5), (10.2, 7.8))),
    "play": (_triangle(4.9, 12.7, 4.6),),
    "pause": (_bar(3.4, 2.2, 3.4), _bar(9.2, 2.2, 3.4)),
    "next": (_triangle(3.3, 9.3, 3.8), _bar(12.1, 3, 2)),
    "previous": (_triangle(12.7, 6.7, 3.8), _bar(1.9, 3, 2)),
    "repeat": _LOOP,
    "repeat_one": (*_LOOP, _path((7.2, 6.7), (8.4, 6), (8.4, 10))),
}


def paint_icon(painter: QPainter, area: QRectF, name: str, color: QColor | str, size: int = 16):
    """영역 가운데에 아이콘을 그림. 작게 그려도 선이 너무 가늘어지지 않게 함"""
    scale = size / _GRID
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing)
    painter.translate(area.center() - QPointF(size / 2, size / 2))
    painter.scale(scale, scale)
    painter.setPen(QPen(QColor(color), _LINE / min(1.0, scale), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    painter.setBrush(Qt.NoBrush)
    for shape in ICONS[name]:
        shape(painter)
    painter.restore()
