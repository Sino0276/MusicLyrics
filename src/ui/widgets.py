"""공용 커스텀 위젯"""
from PySide6.QtCore import QEvent, QObject, Qt, Signal, QSize
from PySide6.QtGui import QPainter, QColor, QPixmap
from PySide6.QtWidgets import (
    QAbstractSpinBox, QComboBox, QFrame, QScrollArea, QSlider,
    QWidget, QLabel, QHBoxLayout, QVBoxLayout,
    QPushButton, QSizePolicy,
)

from src.ui.theme import ACCENT, BG_CARD, BG_DARK, BORDER, TEXT_PRIMARY, TEXT_SECONDARY


def scroll_column() -> tuple[QScrollArea, QVBoxLayout]:
    """카드를 위에서부터 쌓는 세로 스크롤 영역과 그 안의 레이아웃"""
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    container = QWidget()
    container.setObjectName("scrollContent")
    container.setStyleSheet(f"#scrollContent {{ background-color: {BG_DARK}; }}")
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
        track_color = QColor(ACCENT) if self._checked else QColor("#484f58")
        p.setBrush(track_color)
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(0, 4, 44, 16, 8, 8)
        # 핸들
        x = 22 if self._checked else 2
        p.setBrush(QColor("white"))
        p.drawEllipse(x, 2, 20, 20)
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
        lbl.setStyleSheet(
            f"color: {TEXT_SECONDARY}; font-size: 11px; font-weight: bold; "
            f"letter-spacing: 1px; text-transform: uppercase;"
        )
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
        lbl = QLabel(label)
        lbl.setStyleSheet(f"color: {TEXT_PRIMARY};")
        hl.addWidget(lbl)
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
        self.setStyleSheet(
            f"background-color: {BG_CARD}; border: 1px solid {BORDER}; border-radius: 6px;"
        )
        self.setText("♫")
        self.setStyleSheet(
            self.styleSheet() + f" color: {TEXT_SECONDARY}; font-size: 28px;"
        )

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
