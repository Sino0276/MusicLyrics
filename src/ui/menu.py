"""관리 창과 같은 모양의 메뉴 — 트레이와 보관함이 함께 사용.

항목의 자리는 Qt가 스타일시트의 여백으로 정하고(_LAYOUT), 모양은 paintEvent에서 직접 그린다.
색은 그릴 때마다 theme.colors()에서 읽으므로 테마를 바꿔도 다시 만들지 않아도 된다.
"""
from collections.abc import Callable

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPen
from PySide6.QtWidgets import QMenu

from src.ui import theme
from src.ui.icons import paint_icon
from src.ui.widgets import TOGGLE_SIZE, paint_toggle

_PADDING = 12        # 항목의 좌우 여백
_TEXT_LEFT = 44      # 아이콘 다음에 글자가 시작하는 자리
_RIGHT_SPACE = 24    # 하위 메뉴 화살표나 고른 항목 표시의 자리
_IMAGE_SIZE = 24     # 테마의 색 그림
_MIN_WIDTH = 256
# 항목 높이 40, 구분선은 위아래 여백까지 8. 글자가 창의 스타일시트와 같은 크기가 되게 함
_LAYOUT = """
QMenu { font-size: 14px; padding: 8px; border: none; }
QMenu::item { min-width: %dpx; height: 40px; padding: 0 %dpx 0 %dpx; margin: 0; border: none; }
QMenu::icon { width: 0; }
QMenu::indicator { width: 0; }
QMenu::right-arrow { width: 0; }
QMenu::separator { height: 1px; margin: 4px 0 3px 0; }
"""


class PopupMenu(QMenu):
    """아이콘, 글자, 단축키, 스위치를 한 줄에 표시하는 메뉴"""

    def __init__(self, title: str = "", parent=None):
        super().__init__(title, parent)
        self._reserve(_RIGHT_SPACE)

    def _reserve(self, right: int):
        """글자 오른쪽에 비워 둘 너비를 정함"""
        self._right = right
        self.setStyleSheet(_LAYOUT % (_MIN_WIDTH - _TEXT_LEFT - right, right + _PADDING, _TEXT_LEFT))

    def add(self, icon: str | QIcon, text: str, handler: Callable[[], None], shortcut: str = "") -> QAction:
        """항목 추가. 아이콘은 icons.GLYPHS의 이름이나 그림"""
        action = self.addAction(f"{text}\t{shortcut}" if shortcut else text)   # 탭 뒤의 글자는 오른쪽 끝에 표시
        self._set_icon(action, icon)
        action.triggered.connect(lambda: handler())
        return action

    def add_toggle(self, icon: str, text: str, handler: Callable[[], None], shortcut: str = "") -> QAction:
        """켜고 끄는 항목. 지금 상태는 스위치로 표시"""
        action = self.add(icon, text, handler, shortcut)
        action.setCheckable(True)
        action.setProperty("toggle", True)
        self._reserve(max(self._right, TOGGLE_SIZE.width() + _PADDING))
        return action

    def add_menu(self, icon: str, text: str) -> "PopupMenu":
        """하위 메뉴 추가"""
        menu = PopupMenu(text, self)
        self._set_icon(self.addMenu(menu), icon)
        return menu

    @staticmethod
    def _set_icon(action: QAction, icon: str | QIcon):
        if isinstance(icon, QIcon):
            action.setIcon(icon)
        else:
            action.setProperty("glyph", icon)

    def showEvent(self, event):
        super().showEvent(event)
        theme.paint_popup(self)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        colors = theme.colors()
        p.fillRect(self.rect(), QColor(colors.card))
        for action in self.actions():
            if action.isVisible():
                self._paint_action(p, action, QRectF(self.actionGeometry(action)))

    def _paint_action(self, p: QPainter, action: QAction, area: QRectF):
        colors = theme.colors()
        if action.isSeparator():
            line = QColor(colors.text)
            line.setAlphaF(0.08)
            p.fillRect(QRectF(area.x() + _PADDING, round(area.center().y()), area.width() - 2 * _PADDING, 1), line)
            return
        enabled = action.isEnabled()
        active = enabled and action is self.activeAction()
        if active:
            fill = QColor(colors.text)
            fill.setAlphaF(0.08)
            p.setPen(Qt.NoPen)
            p.setBrush(fill)
            p.drawRoundedRect(area, 8, 8)

        if glyph := action.property("glyph"):
            paint_icon(p, QRectF(area.x() + _PADDING, area.y(), 16, area.height()), glyph,
                       colors.dim if not enabled else colors.text if active else colors.secondary)
        else:
            image = QRectF(area.x() + _PADDING - 4, area.center().y() - _IMAGE_SIZE / 2, _IMAGE_SIZE, _IMAGE_SIZE)
            action.icon().paint(p, image.toRect())

        text, _, shortcut = action.text().partition("\t")
        inner = area.adjusted(_TEXT_LEFT, 0, -self._right - _PADDING, 0)
        p.setPen(QColor(colors.text if enabled else colors.dim))
        p.drawText(inner, int(Qt.AlignLeft | Qt.AlignVCenter | Qt.TextShowMnemonic), text)
        end = QRectF(area.right() - _PADDING - 16, area.y(), 16, area.height())
        if action.property("toggle"):
            spot = QRectF(end.right() - TOGGLE_SIZE.width(), area.center().y() - TOGGLE_SIZE.height() / 2,
                          TOGGLE_SIZE.width(), TOGGLE_SIZE.height())
            paint_toggle(p, spot, float(action.isChecked()), action.isChecked())
        elif action.menu():
            paint_icon(p, end, "submenu", colors.secondary, 12)
        elif action.isChecked():
            paint_icon(p, end, "check", colors.accent)
        if shortcut:
            p.setPen(QPen(QColor(colors.secondary if enabled else colors.dim)))
            font = p.font()
            font.setPixelSize(12)
            p.save()
            p.setFont(font)
            right = -_PADDING if not action.property("toggle") else -_PADDING - TOGGLE_SIZE.width() - _PADDING
            p.drawText(area.adjusted(0, 0, right, 0), Qt.AlignRight | Qt.AlignVCenter, shortcut)
            p.restore()
