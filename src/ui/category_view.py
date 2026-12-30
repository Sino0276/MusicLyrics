"""왼쪽 메뉴에서 분류를 고르면 오른쪽에 그 분류의 카드만 보여 주는 페이지 (설정·테마 화면 공용)"""
from typing import Iterable

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QStackedWidget, QVBoxLayout, QWidget

from src.ui.widgets import scroll_column, set_state

_MENU_WIDTH = 150


class CategoryView(QWidget):
    """분류별 페이지의 바탕. 하위 클래스가 add_category로 분류를 채움"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._names: list[str] = []
        self._buttons: dict[str, QPushButton] = {}
        self._stack = QStackedWidget()

        menu = QWidget()
        menu.setObjectName("categoryMenu")
        menu.setAttribute(Qt.WA_StyledBackground)   # 오른쪽 경계선을 그리기 위해 필요
        menu.setFixedWidth(_MENU_WIDTH)
        self._menu = QVBoxLayout(menu)
        self._menu.setContentsMargins(10, 16, 10, 16)
        self._menu.setSpacing(4)
        self._menu.addStretch()

        self._content = QVBoxLayout()
        self._content.setSpacing(0)
        self._content.addWidget(self._stack, 1)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(menu)
        layout.addLayout(self._content, 1)

    def set_header(self, widget: QWidget):
        """분류나 스크롤 위치와 관계없이 위쪽에 항상 보이는 위젯"""
        header = QVBoxLayout()
        header.setContentsMargins(20, 16, 20, 0)
        header.addWidget(widget)
        self._content.insertLayout(0, header)

    def add_category(self, name: str, title: str, cards: Iterable[QWidget]):
        """메뉴에 분류를 추가하고 카드를 위에서부터 쌓음"""
        button = QPushButton(title)
        button.setObjectName("categoryBtn")
        button.setCursor(Qt.PointingHandCursor)
        button.clicked.connect(lambda: self.show_category(name))
        self._menu.insertWidget(len(self._names), button)
        self._buttons[name] = button
        self._names.append(name)
        scroll, column = scroll_column()
        for card in cards:
            column.addWidget(card)
        column.addStretch()
        self._stack.addWidget(scroll)

    def category(self) -> str:
        """보고 있는 분류"""
        return self._names[self._stack.currentIndex()]

    def show_category(self, name: str):
        """분류의 카드를 표시"""
        self._stack.setCurrentIndex(self._names.index(name))
        for other, button in self._buttons.items():
            set_state(button, "active", other == name)

    def restore_place(self, old: "CategoryView"):
        """새로 만든 페이지에서 이전 페이지의 분류와 스크롤 위치를 이어서 보여 줌"""
        self.show_category(old.category())
        position = old._stack.currentWidget().verticalScrollBar().value()
        bar = self._stack.currentWidget().verticalScrollBar()
        QTimer.singleShot(0, bar, lambda: bar.setValue(position))   # 배치가 끝나야 스크롤 범위가 정해짐
