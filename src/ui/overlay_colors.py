"""오버레이 색 — 기본 제공 테마와, 설정한 색에서 글자·배경색을 만드는 규칙"""
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import QGraphicsEffect

from src.config import ThemeConfig

# 이름 → 색. 이름은 locales의 theme_<이름>과 짝을 이룸
PRESETS = {
    "green": ThemeConfig(),
    "blue": ThemeConfig("#58a6ff", "#e6edf3", "#0d1524", 82),
    "pink": ThemeConfig("#ff7eb6", "#f8e8f0", "#1f1119", 82),
    "amber": ThemeConfig("#ffc14d", "#f5ead8", "#1c1610", 82),
    "mono": ThemeConfig("#ffffff", "#c9cdd2", "#111111", 82),
    "light": ThemeConfig("#0a7d43", "#1f2328", "#ffffff", 90),
    "clear": ThemeConfig("#00e676", "#ffffff", "#000000", 0),
}

# 배경이 이보다 옅으면(%) 뒤 화면과 섞이므로 글자를 더 진하게 하고 외곽선을 넣음
_SEE_THROUGH_BELOW = 50


class OverlayColors:
    """설정한 색을 글자·배경에 쓸 색으로 바꿈"""

    def __init__(self, theme: ThemeConfig):
        default = ThemeConfig()
        self._highlight = _color(theme.highlight, default.highlight)
        self._text = _color(theme.text, default.text)
        self.background = _color(theme.background, default.background)
        opacity = max(0, min(100, theme.background_opacity))
        self.background.setAlphaF(opacity / 100)
        self.see_through = opacity < _SEE_THROUGH_BELOW

    def highlight(self, alpha: float = 1.0) -> QColor:
        """현재 줄과 안내에 쓰는 강조색"""
        return _with_alpha(self._highlight, alpha)

    def text(self, alpha: float) -> QColor:
        """나머지 글자색. alpha가 낮을수록 흐림"""
        return _with_alpha(self._text, alpha + (1 - alpha) * 0.5 if self.see_through else alpha)

    def outline(self) -> QColor:
        """글자 둘레에 넣을 외곽선색 — 글자가 밝으면 검정, 어두우면 흰색"""
        return QColor("black" if self._text.lightness() >= 128 else "white")


# 외곽선을 만들 때 글자를 겹쳐 그릴 위치 (둘레 1픽셀)
OUTLINE_OFFSETS = [QPoint(x, y) for x in (-1, 0, 1) for y in (-1, 0, 1) if x or y]


def draw_outlined(painter: QPainter, position: QPoint, source: QPixmap, color: QColor):
    """그림 둘레에 외곽선을 넣어 그림"""
    outline = QPixmap(source)
    tint = QPainter(outline)
    tint.setCompositionMode(QPainter.CompositionMode_SourceIn)
    tint.fillRect(outline.rect(), color)
    tint.end()
    for shift in OUTLINE_OFFSETS:
        painter.drawPixmap(position + shift, outline)
    painter.drawPixmap(position, source)


class OutlineEffect(QGraphicsEffect):
    """배경이 비칠 때 뒤 화면이 어떤 색이든 글자가 보이도록 외곽선을 그림"""

    def __init__(self, color: QColor, parent=None):
        super().__init__(parent)
        self._color = color

    def boundingRectFor(self, rect):
        return rect.adjusted(-1, -1, 1, 1)

    def draw(self, painter: QPainter):
        offset = QPoint()
        source = self.sourcePixmap(Qt.LogicalCoordinates, offset, QGraphicsEffect.NoPad)
        if source.isNull():
            return
        draw_outlined(painter, offset, source, self._color)


def _color(value: str, fallback: str) -> QColor:
    """색 문자열을 읽음. 설정 파일을 잘못 고친 경우에는 기본색"""
    color = QColor(value)
    return color if color.isValid() else QColor(fallback)


def _with_alpha(color: QColor, alpha: float) -> QColor:
    result = QColor(color)
    result.setAlphaF(alpha)
    return result


def css(color: QColor) -> str:
    """스타일시트에 쓸 색 표기"""
    return f"rgba({color.red()},{color.green()},{color.blue()},{color.alphaF():.2f})"
