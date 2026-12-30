"""위쪽 탭에서 분류를 고르면 그 분류의 카드만 보여 주는 페이지 (설정·테마 화면 공용)"""
from typing import Iterable

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QStackedWidget, QVBoxLayout, QWidget

from src.ui.widgets import PAGE_MARGIN, ColumnScroll, in_column, page_title, set_state


class CategoryView(QWidget):
    """분류별 페이지의 바탕. 하위 클래스가 add_category로 분류를 채움"""

    def __init__(self, title: str, parent=None):
        super().__init__(parent)
        self._names: list[str] = []
        self._buttons: dict[str, QPushButton] = {}
        self._stack = QStackedWidget()

        self._tabs = QHBoxLayout()
        self._tabs.setContentsMargins(0, 0, 0, 0)
        self._tabs.setSpacing(2)
        self._tabs.addStretch()
        self._header = QVBoxLayout()
        self._header.setContentsMargins(PAGE_MARGIN, 24, PAGE_MARGIN, 8)
        self._header.setSpacing(14)
        self._header.addWidget(page_title(title))
        self._header.addLayout(self._tabs)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addLayout(self._header)
        layout.addWidget(self._stack, 1)

    def set_header(self, widget: QWidget):
        """분류나 스크롤 위치와 관계없이 탭 아래에 항상 보이는 위젯"""
        self._header.addLayout(in_column(widget))

    def add_category(self, name: str, title: str, cards: Iterable[QWidget]):
        """탭에 분류를 추가하고 카드를 위에서부터 쌓음"""
        button = QPushButton(title)
        button.setObjectName("categoryBtn")
        button.setCursor(Qt.PointingHandCursor)
        button.clicked.connect(lambda: self.show_category(name))
        self._tabs.insertWidget(len(self._names), button)
        self._buttons[name] = button
        self._names.append(name)
        scroll = ColumnScroll()
        for card in cards:
            scroll.column.addWidget(card)
        scroll.column.addStretch()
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
