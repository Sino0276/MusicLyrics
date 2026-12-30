"""보이는 줄의 위젯만 만드는 목록.

줄마다 라벨과 버튼이 여러 개라, 항목이 많을 때 모두 만들면 열거나 검색할 때마다 화면이 멈춘다.
"""
from typing import Any, Callable

from PySide6.QtCore import QAbstractListModel, QModelIndex, QSize, Qt
from PySide6.QtWidgets import QAbstractItemView, QListView, QWidget

_MARGIN_ROWS = 3   # 스크롤할 때 빈 줄이 보이지 않도록 화면 위아래로 더 만들어 둘 줄 수


class _RowModel(QAbstractListModel):
    """줄의 데이터와 높이만 알려 주는 모델"""

    def __init__(self, row_height: int, parent=None):
        super().__init__(parent)
        self.rows: list[Any] = []
        self._size = QSize(0, row_height)

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.rows)

    def data(self, index, role=Qt.DisplayRole):
        return self._size if role == Qt.SizeHintRole else None

    def flags(self, _index):
        return Qt.ItemIsEnabled   # 선택 표시를 하지 않음

    def set_rows(self, rows: list[Any]):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()


class LazyRowList(QListView):
    """make_row(데이터)로 줄의 위젯을 만드는 목록. 모든 줄의 높이는 같음"""

    def __init__(self, make_row: Callable[[Any], QWidget], row_height: int, parent=None):
        super().__init__(parent)
        self._make_row = make_row
        self._made: set[int] = set()   # 위젯을 만들어 둔 줄
        self._model = _RowModel(row_height, self)
        self.setModel(self._model)
        self.setUniformItemSizes(True)
        self.setSpacing(2)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.verticalScrollBar().setSingleStep(row_height // 2)
        self.verticalScrollBar().valueChanged.connect(self._update_widgets)

    def set_rows(self, rows: list[Any], keep_position: bool = False):
        """목록을 바꿈. keep_position이면 보고 있던 위치를 유지하고, 아니면 맨 위로 이동"""
        position = self.verticalScrollBar().value() if keep_position else 0
        self._made.clear()             # 이전 위젯은 모델이 초기화될 때 Qt가 지움
        self._model.set_rows(rows)
        self.doItemsLayout()           # 스크롤 범위를 바로 계산해야 위치를 되돌릴 수 있음
        self.verticalScrollBar().setValue(position)
        self._update_widgets()

    def refresh_widgets(self):
        """데이터는 그대로 두고 보이는 줄의 위젯만 다시 만듦"""
        self._drop(self._made.copy())
        self._update_widgets()

    def _drop(self, rows: set[int]):
        """줄의 위젯을 지움"""
        for row in rows:
            self.setIndexWidget(self._model.index(row), None)
        self._made -= rows

    def _visible_rows(self) -> range:
        """화면에 보이는 줄의 범위 (위아래 여유 포함)"""
        count = len(self._model.rows)
        if not count or not self.isVisible():
            return range(0)
        first = self.visualRect(self._model.index(0))
        pitch = first.height() + 2 * self.spacing()
        top = -first.top() // pitch
        shown = self.viewport().height() // pitch + 1
        return range(max(0, top - _MARGIN_ROWS), min(count, top + shown + _MARGIN_ROWS))

    def _update_widgets(self, *_):
        """새로 보이는 줄의 위젯을 만들고, 화면에서 벗어난 줄의 위젯을 지움"""
        wanted = set(self._visible_rows())
        self._drop(self._made - wanted)
        for row in sorted(wanted - self._made):
            self.setIndexWidget(self._model.index(row), self._make_row(self._model.rows[row]))
        self._made |= wanted

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_widgets()

    def showEvent(self, event):
        super().showEvent(event)
        self._update_widgets()
