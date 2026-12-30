"""공용 커스텀 위젯"""
from PySide6.QtCore import QEvent, QObject, Qt, Signal, QSize
from PySide6.QtGui import QKeySequence, QPainter, QColor, QPixmap
from PySide6.QtWidgets import (
    QAbstractSpinBox, QComboBox, QFrame, QLineEdit, QScrollArea, QSlider,
    QWidget, QLabel, QHBoxLayout, QVBoxLayout,
    QPushButton, QSizePolicy,
)

from src.ui import theme


def text_style(widget: QWidget, tone: str = "text", size: int | None = None, strong: bool = False):
    """글자의 색 역할(theme.TONES)과 크기(theme.TEXT_SIZES)를 정하고 그 위젯을 반환. 화면에 넣기 전에 호출"""
    widget.setProperty("tone", tone)
    if size:
        widget.setProperty("textSize", size)
    if strong:
        widget.setProperty("strong", True)
    return widget


def set_state(widget: QWidget, name: str, value: bool):
    """스타일시트에서 구분하는 상태(active, capturing 등)를 바꾸고 바로 다시 그림"""
    widget.setProperty(name, value)
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def scroll_column() -> tuple[QScrollArea, QVBoxLayout]:
    """카드를 위에서부터 쌓는 세로 스크롤 영역과 그 안의 레이아웃"""
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    container = QWidget()
    container.setObjectName("scrollContent")
    column = QVBoxLayout(container)
    column.setContentsMargins(20, 20, 20, 20)
    column.setSpacing(14)
    scroll.setWidget(container)
    return scroll, column


class _WheelGuard(QObject):
    """휠을 입력칸 대신 바깥 페이지로 넘김"""

    def eventFilter(self, _obj, event):
        if event.type() == QEvent.Wheel:
            event.ignore()   # 처리하지 않은 휠은 Qt가 부모에게 전달
            return True
        return False


def ignore_wheel(page: QWidget):
    """페이지를 휠로 넘기다가 숫자 칸·목록·막대의 값이 바뀌지 않게 함. 페이지를 다 만든 뒤에 호출"""
    guard = _WheelGuard(page)
    for kind in (QAbstractSpinBox, QComboBox, QSlider):
        for widget in page.findChildren(kind):
            widget.installEventFilter(guard)


class _UndoGuard(QObject):
    """입력칸의 자체 되돌리기를 막아 창의 단축키가 대신 실행되게 함"""

    def eventFilter(self, _obj, event):
        if event.type() == QEvent.ShortcutOverride and (
                event.matches(QKeySequence.Undo) or event.matches(QKeySequence.Redo)):
            event.ignore()
            return True
        return False


def leave_undo_to_window(page: QWidget):
    """입력칸에 커서가 있어도 Ctrl+Z가 설정 되돌리기로 동작하게 함. 페이지를 다 만든 뒤에 호출.
    특히 가려진 입력칸(API 키)의 자체 되돌리기는 내용을 모두 지우므로 그대로 두면 안 됨"""
    guard = _UndoGuard(page)
    for kind in (QLineEdit, QAbstractSpinBox):
        for widget in page.findChildren(kind):
            widget.installEventFilter(guard)


class ToggleSwitch(QWidget):
    """iOS 스타일 토글 스위치"""
    toggled = Signal(bool)

    def __init__(self, checked: bool = False, parent=None):
        super().__init__(parent)
        self._checked = checked
        self.setFixedSize(44, 24)
        self.setCursor(Qt.PointingHandCursor)

    def is_checked(self) -> bool:
        return self._checked

    def set_checked(self, val: bool, emit: bool = False):
        self._checked = val
        self.update()
        if emit:
            self.toggled.emit(val)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._checked = not self._checked
            self.update()
            self.toggled.emit(self._checked)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        # 트랙
        colors = theme.colors()
        track = colors.accent if self._checked else colors.dim
        p.setBrush(QColor(track))
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(0, 1, 44, 22, 11, 11)
        # 핸들 — 밝은 테마의 바탕에 묻히지 않도록 트랙 안쪽에 그림
        x = 23 if self._checked else 3
        # 강조색이 흰색에 가까우면 손잡이가 묻히므로 바탕색으로 칠함
        p.setBrush(QColor("white" if theme.contrast("#ffffff", track) > 1.3 else colors.background))
        p.drawEllipse(x, 3, 18, 18)
        p.end()


class SectionCard(QWidget):
    """섹션 제목 + 내용을 담는 카드 위젯"""

    def __init__(self, title: str, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        # 섹션 제목
        lbl = QLabel(title)
        lbl.setObjectName("sectionTitle")
        layout.addWidget(lbl)

        # 내용 영역
        self.content = QWidget()
        content_layout = QVBoxLayout(self.content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(8)
        layout.addWidget(self.content)

    def add_row(self, label: str, widget: QWidget) -> QHBoxLayout:
        """라벨 + 위젯 가로 행 추가"""
        row = QWidget()
        hl = QHBoxLayout(row)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.addWidget(QLabel(label))
        hl.addStretch()
        hl.addWidget(widget)
        self.content.layout().addWidget(row)
        return hl

    def add_widget(self, widget: QWidget):
        self.content.layout().addWidget(widget)


class AlbumArtLabel(QLabel):
    """앨범 아트를 표시하는 정사각형 레이블"""

    def __init__(self, size: int = 72, parent=None):
        super().__init__(parent)
        self._size = size
        self.setFixedSize(size, size)
        self.setAlignment(Qt.AlignCenter)
        self.setObjectName("albumArt")
        self.setText("♫")

    def clear_image(self):
        """이미지를 지우고 기본 아이콘으로 복원"""
        self.clear()
        self.setText("♫")

    def set_image(self, data: bytes):
        """PNG/JPEG bytes를 표시"""
        px = QPixmap()
        px.loadFromData(data)
        self.setPixmap(
            px.scaled(self._size, self._size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        )
        self.setText("")
