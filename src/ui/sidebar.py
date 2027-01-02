"""관리 창의 왼쪽 메뉴 — 화면 목록과 재생 중인 곡"""
from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QAbstractButton, QVBoxLayout, QWidget

from src.i18n import tr
from src.ui import theme
from src.ui.icons import paint_icon
from src.ui.now_playing import MiniPlayer
from src.ui.widgets import show_checked

_WIDTHS = (200, 248)   # 가장 좁은 너비와 넓은 너비
_WIDTH_RATIO = 0.255    # 창 너비에서 메뉴가 차지하는 비율
_BUTTON_HEIGHT = 44


class NavButton(QAbstractButton):
    """아이콘과 이름이 있는 메뉴 하나"""

    def __init__(self, icon: str, parent=None):
        super().__init__(parent)
        self._icon = icon
        self.setCheckable(True)
        self.setFixedHeight(_BUTTON_HEIGHT)
        self.setCursor(Qt.PointingHandCursor)

    def paintEvent(self, _event):
        colors = theme.colors()
        chosen, hovered = self.isChecked(), self.underMouse() or self.hasFocus()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        strength = 0.16 if self.isDown() else 0.10 if chosen else 0.05 if hovered else 0
        if strength:
            fill = QColor(colors.text)
            fill.setAlphaF(strength)
            p.setPen(Qt.NoPen)
            p.setBrush(fill)
            p.drawRoundedRect(QRectF(self.rect()), 8, 8)
        paint_icon(p, QRectF(16, 0, 16, self.height()), self._icon, colors.accent if chosen else colors.secondary)
        p.setPen(QColor(colors.text if chosen or hovered else colors.secondary))
        p.drawText(self.rect().adjusted(44, 0, -8, 0), Qt.AlignLeft | Qt.AlignVCenter, self.text())


class Sidebar(QWidget):
    """화면을 고르면 page_chosen(화면 이름)을 보냄. 이름은 locales의 nav_<이름>, 아이콘은 icons.ICONS"""

    page_chosen = Signal(str)

    def __init__(self, page_ids: list[str], parent=None):
        super().__init__(parent)
        self.setObjectName("sidebar")
        self.setAttribute(Qt.WA_StyledBackground)
        self.setFixedWidth(_WIDTHS[1])
        self._buttons = {page_id: NavButton(page_id) for page_id in page_ids}
        self.mini_player = MiniPlayer()
        self.mini_player.clicked.connect(lambda: self.page_chosen.emit("now_playing"))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(4)
        for page_id, button in self._buttons.items():
            button.toggled.connect(lambda _, chosen=page_id: self.page_chosen.emit(chosen))
            layout.addWidget(button)
        layout.addStretch()
        layout.addWidget(self.mini_player)
        self.retranslate()

    def fit(self, window_width: int):
        """작은 창에서는 메뉴를 좁혀 내용이 들어갈 자리를 남김"""
        narrowest, widest = _WIDTHS
        self.setFixedWidth(max(narrowest, min(widest, round(window_width * _WIDTH_RATIO / 8) * 8)))

    def retranslate(self):
        """언어를 바꿨을 때 이름 갱신"""
        for page_id, button in self._buttons.items():
            button.setText(tr(f"nav_{page_id}"))

    def select(self, page_id: str):
        """보고 있는 화면을 표시"""
        for other, button in self._buttons.items():
            show_checked(button, other == page_id)
