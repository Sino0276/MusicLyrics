"""공용 커스텀 위젯"""

from PySide6.QtCore import QEasingCurve, QEvent, QObject, QRectF, QSize, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QKeySequence, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractButton, QAbstractSpinBox, QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QScrollArea, QSlider, QStyle, QStyleOptionButton, QVBoxLayout, QWidget,
)

from src.ui import fonts, theme
from src.ui.icons import paint_icon

PAGE_MARGIN = 32       # 화면 가장자리의 여백. 제목, 탭, 묶음의 왼쪽 끝이 모두 여기에 맞음
COLUMN_WIDTH = 720     # 이름과 버튼이 멀어지지 않도록 창을 넓혀도 이보다 넓어지지 않음
_ROW_HEIGHT = 48
_HINT_ROW_HEIGHT = 56   # 설명이 있는 줄
_ROW_PADDING = 16
TOGGLE_SIZE = QSize(40, 24)
_TOGGLE_MS = 160
_SHADE_HEIGHT = 24



def text_style(widget: QWidget, tone: str = "text", size: int | None = None, strong: bool = False):
    """글자의 색 역할(theme.TONES)과 크기(theme.TEXT_SIZES)를 정하고 그 위젯을 반환. 화면에 넣기 전에 호출"""
    widget.setProperty("tone", tone)
    if size:
        widget.setProperty("textSize", size)
    if strong:
        widget.setProperty("strong", True)
    return widget


def show_name(label: QLabel, name: str):
    """곡 제목이나 가수를 표시. 가나가 있으면 일본어 글꼴 사용"""
    label.setText(name)
    script = "ja" if fonts.has_kana(name) else ""
    if (label.property("script") or "") != script:
        set_state(label, "script", script)


def show_checked(button: QAbstractButton, checked: bool):
    """신호 없이 켜짐 표시만 맞춤. 켜짐 표시가 있는 버튼은 clicked 대신 toggled로 받고 표시는 이 함수로 바꿀 것.
    화면 읽기 프로그램은 누르지 않고 표시만 바꾸므로, clicked로 받으면 아무 일도 일어나지 않음"""
    button.blockSignals(True)
    button.setChecked(checked)
    button.blockSignals(False)


def page_title(text: str) -> QLabel:
    """화면 맨 위의 제목"""
    label = QLabel(text)
    label.setObjectName("pageTitle")
    return label


def note(text: str = "") -> QLabel:
    """여러 줄이 될 수 있는 작은 설명"""
    label = text_style(QLabel(text), "secondary", 12)
    label.setWordWrap(True)
    return label


def set_state(widget: QWidget, name: str, value: bool | str):
    """스타일시트에서 구분하는 상태(active, capturing 등)를 바꾸고 바로 다시 그림"""
    widget.setProperty(name, value)
    widget.style().unpolish(widget)
    widget.style().polish(widget)


class _EdgeShade(QWidget):
    """스크롤 영역의 끝에서 내용이 뚝 잘려 보이지 않게 바탕색으로 서서히 가림"""

    def __init__(self, area: QScrollArea, at_top: bool):
        super().__init__(area)
        self._at_top = at_top
        self.setAttribute(Qt.WA_TransparentForMouseEvents)

    def paintEvent(self, _event):
        solid = QColor(theme.colors().background)
        clear = QColor(solid)
        clear.setAlpha(0)
        shade = QLinearGradient(0, 0, 0, self.height())
        shade.setColorAt(0, solid if self._at_top else clear)
        shade.setColorAt(1, clear if self._at_top else solid)
        QPainter(self).fillRect(self.rect(), shade)


class ColumnScroll(QScrollArea):
    """카드를 쌓는 세로 스크롤 영역. 스크롤 막대가 생겨도 카드의 너비는 그대로"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        container = QWidget()
        container.setObjectName("scrollContent")
        self.column = QVBoxLayout(container)
        self.column.setContentsMargins(PAGE_MARGIN, 16, PAGE_MARGIN, 32)
        self.column.setSpacing(32)
        self.setWidget(container)
        self._shades = _EdgeShade(self, at_top=True), _EdgeShade(self, at_top=False)
        bar = self.verticalScrollBar()
        bar.rangeChanged.connect(self._fit)
        bar.valueChanged.connect(self._update_shades)
        self._fit()

    def _fit(self, *_):
        """스크롤 막대의 너비만큼 오른쪽 여백을 줄임"""
        bar = self.verticalScrollBar()
        taken = bar.sizeHint().width() if bar.maximum() > 0 else 0
        margins = self.column.contentsMargins()
        margins.setRight(PAGE_MARGIN - taken)
        self.column.setContentsMargins(margins)
        self.widget().setMaximumWidth(COLUMN_WIDTH + 2 * PAGE_MARGIN - taken)
        self._update_shades()

    def _update_shades(self, *_):
        """더 볼 내용이 있는 쪽만 흐리게"""
        bar = self.verticalScrollBar()
        width, height = self.viewport().width(), _SHADE_HEIGHT
        top, bottom = self._shades
        top.setGeometry(0, 0, width, height)
        bottom.setGeometry(0, self.height() - height, width, height)
        top.setVisible(bar.value() > 0)
        bottom.setVisible(bar.value() < bar.maximum())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_shades()


def in_column(widget: QWidget) -> QHBoxLayout:
    """스크롤 영역 밖에 있는 위젯도 카드와 같은 너비까지만 넓어지게 함"""
    widget.setMaximumWidth(COLUMN_WIDTH)
    row = QHBoxLayout()
    row.addWidget(widget, 1)
    row.addStretch()
    return row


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


def paint_toggle(p: QPainter, area: QRectF, position: float, checked: bool, pressed: bool = False):
    """스위치 그림 (메뉴와 함께 사용). position은 손잡이의 위치 (0: 꺼짐, 1: 켜짐)"""
    colors = theme.colors()
    track = QColor(colors.accent if checked else colors.dim)
    p.setPen(Qt.NoPen)
    p.setBrush(track)
    p.drawRoundedRect(area, 12, 12)
    # 강조색이 흰색에 가까우면 손잡이가 묻히므로 바탕색으로 칠함
    p.setBrush(QColor("white" if theme.contrast("#ffffff", track.name()) > 1.3 else colors.background))
    grow = 4 if pressed else 0   # 누르는 순간 손잡이가 길어져 반응을 알림
    p.drawRoundedRect(QRectF(area.x() + 4 + (16 - grow) * position, area.y() + 4, 16 + grow, 16), 8, 8)


class ToggleSwitch(QAbstractButton):
    """켜고 끄는 스위치. Tab으로 옮겨 가 스페이스로도 바꿀 수 있음"""

    def __init__(self, checked: bool = False, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setFixedSize(TOGGLE_SIZE)
        self.setCursor(Qt.PointingHandCursor)
        self._position = float(checked)   # 손잡이의 위치 (0: 꺼짐, 1: 켜짐)
        self._slide = QVariantAnimation(self)
        self._slide.setDuration(_TOGGLE_MS)
        self._slide.setEasingCurve(QEasingCurve.OutCubic)
        self._slide.valueChanged.connect(self._move_knob)
        self.setChecked(checked)
        self.toggled.connect(self._start_slide)

    def is_checked(self) -> bool:
        return self.isChecked()

    def set_checked(self, value: bool):
        """신호 없이 상태만 맞춤 (단축키 등으로 바뀐 값을 표시할 때)"""
        show_checked(self, value)
        self._slide.stop()
        self._move_knob(float(value))

    def _start_slide(self, checked: bool):
        """지금 위치에서 움직이므로 도중에 다시 눌러도 튀지 않음"""
        self._slide.stop()
        if not self.isVisible():
            self._move_knob(float(checked))
            return
        self._slide.setStartValue(self._position)
        self._slide.setEndValue(float(checked))
        self._slide.start()

    def _move_knob(self, position: float):
        self._position = position
        self.update()

    def sizeHint(self) -> QSize:
        return self.size()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        paint_toggle(p, QRectF(self.rect()), self._position, self.isChecked(), self.isDown())
        if self.hasFocus():
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor(theme.colors().text), 1.5))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(0.75, 0.75, -0.75, -0.75), 11.25, 11.25)


class IconButton(QPushButton):
    """아이콘만 있는 버튼. 이름은 도움말 풍선과 화면 읽기 프로그램에 쓰임. filled면 평소에도 네모난 바탕을 칠함"""

    def __init__(self, icon: str, name: str, size: int = 32, icon_size: int = 16, filled: bool = False, parent=None):
        super().__init__(parent)
        self._icon, self._icon_size, self._filled = icon, icon_size, filled
        self.setFixedSize(size, size)
        self.setCursor(Qt.PointingHandCursor)
        self.set_name(name)

    def set_name(self, name: str):
        self.setToolTip(name)
        self.setAccessibleName(name)

    def set_icon(self, icon: str, name: str):
        """상태에 따라 하는 일이 달라지는 버튼의 아이콘과 이름을 바꿈"""
        self._icon = icon
        self.set_name(name)
        self.update()

    def paintEvent(self, _event):
        colors = theme.colors()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        area = QRectF(self.rect())
        active = self.isEnabled() and (self.underMouse() or self.isDown() or self.hasFocus())
        strength = (0.16 if self.isDown() else 0.09) if active else 0
        if self._filled:
            strength = strength * 1.5 or 0.08
        if strength:
            p.setPen(Qt.NoPen)
            fill = QColor(colors.text)
            fill.setAlphaF(strength)
            p.setBrush(fill)
            p.drawRoundedRect(area, 8, 8)
        color = colors.text if active or self._filled else colors.secondary
        if not self.isEnabled():
            color = colors.dim
        if self.isChecked():   # 켜 둔 기능 (한 곡 반복 등)
            color = colors.accent
        paint_icon(p, area, self._icon, color, self._icon_size)


class LabeledButton(QPushButton):
    """아이콘과 글자가 있는 버튼. 바탕은 다른 버튼처럼 스타일시트가 칠함"""

    _ICON_SPACE = 24

    def __init__(self, icon: str, text: str = "", parent=None):
        super().__init__(text, parent)
        self._icon = icon
        self.setCursor(Qt.PointingHandCursor)

    def sizeHint(self) -> QSize:
        return super().sizeHint() + QSize(self._ICON_SPACE, 0)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def paintEvent(self, _event):
        option = QStyleOptionButton()
        self.initStyleOption(option)
        p = QPainter(self)
        self.style().drawControl(QStyle.CE_PushButtonBevel, option, p, self)
        colors = theme.colors()
        width = self._ICON_SPACE + self.fontMetrics().horizontalAdvance(self.text())
        area = QRectF((self.width() - width) / 2, 0, width, self.height())
        enabled = self.isEnabled()
        paint_icon(p, QRectF(area.x(), 0, 16, self.height()), self._icon,
                   colors.secondary if enabled else colors.dim)
        p.setPen(QColor(colors.text if enabled else colors.dim))
        p.drawText(area.adjusted(self._ICON_SPACE, 0, 1, 0), Qt.AlignLeft | Qt.AlignVCenter, self.text())


class SectionCard(QWidget):
    """제목, 설정 줄을 묶은 바탕, 그 아래의 설명"""

    def __init__(self, title: str = "", parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        if title:
            layout.addWidget(text_style(QLabel(title), "text", 14, strong=True))
        self._group = QWidget()
        self._group.setObjectName("cardGroup")
        self._group.setAttribute(Qt.WA_StyledBackground)   # 없으면 바탕이 칠해지지 않음
        self._rows = QVBoxLayout(self._group)
        self._rows.setContentsMargins(0, 0, 0, 0)
        self._rows.setSpacing(0)
        layout.addWidget(self._group)

    def add_row(self, label: str, widget: QWidget, hint: str = "") -> QHBoxLayout:
        """왼쪽에 이름(과 작은 설명), 오른쪽에 조작할 것을 둔 한 줄"""
        row = self._new_row()
        texts = QVBoxLayout()
        texts.setSpacing(4)
        name = QLabel(label)
        name.setBuddy(widget)
        texts.addWidget(name)
        if hint:
            texts.addWidget(note(hint))
            row.setContentsMargins(_ROW_PADDING, 4, _ROW_PADDING, 4)   # 두 줄짜리도 정한 높이 안에 들어가게 함
            row.parentWidget().setMinimumHeight(_HINT_ROW_HEIGHT - row.parentWidget().property("lineHeight"))
        row.addLayout(texts, 1)
        row.addSpacing(16)
        row.addWidget(widget)
        if not widget.accessibleName():
            widget.setAccessibleName(label)
        widget.setAccessibleIdentifier(label)   # 없으면 Qt가 모든 줄에 같은 식별자를 주어 화면 조작 도구가 구별하지 못함
        return row

    def add_widget(self, widget: QWidget):
        """너비를 모두 쓰는 한 줄"""
        self._new_row().addWidget(widget)

    def add_note(self, label: QLabel):
        """묶음 아래의 설명"""
        self.layout().addWidget(label)

    def add_action(self, button: QPushButton):
        """묶음 아래의 버튼. 글자 길이만큼만 차지함"""
        self.layout().addWidget(button, 0, Qt.AlignLeft)

    def _new_row(self) -> QHBoxLayout:
        """앞 줄과 가는 선으로 나눈 새 줄"""
        line_height = 1 if self._rows.count() else 0
        if line_height:
            line = QFrame()
            line.setObjectName("rowLine")
            line.setFixedHeight(line_height)
            inset = QHBoxLayout()
            inset.setContentsMargins(_ROW_PADDING, 0, 0, 0)
            inset.addWidget(line)
            self._rows.addLayout(inset)
        row = QWidget()
        row.setMinimumHeight(_ROW_HEIGHT - line_height)   # 선까지 합쳐 8의 배수
        row.setProperty("lineHeight", line_height)
        layout = QHBoxLayout(row)
        layout.setContentsMargins(_ROW_PADDING, 8 - line_height, _ROW_PADDING, 8)
        layout.setSpacing(8)
        self._rows.addWidget(row)
        return layout


class AlbumArt(QWidget):
    """모서리가 둥근 정사각형 앨범 그림. 그림이 없으면 음표"""

    def __init__(self, size: int, radius: int, parent=None):
        super().__init__(parent)
        self._radius = radius
        self._image = QPixmap()
        self._scaled = QPixmap()   # 지금 크기로 줄여 둔 그림
        self.setFixedSize(size, size)

    def pixmap(self) -> QPixmap:
        return self._image

    def clear_image(self):
        self._show(QPixmap())

    def set_image(self, data: bytes):
        """PNG/JPEG bytes를 표시"""
        image = QPixmap()
        image.loadFromData(data)
        self._show(image)

    def _show(self, image: QPixmap):
        self._image, self._scaled = image, QPixmap()
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        area = QRectF(self.rect())
        shape = QPainterPath()
        shape.addRoundedRect(area, self._radius, self._radius)
        colors = theme.colors()
        if self._image.isNull():
            fill = QColor(colors.text)
            fill.setAlphaF(0.07)
            p.fillPath(shape, fill)
            paint_icon(p, area, "now_playing", colors.dim, max(16, self.width() // 4))
            return
        side = round(self.width() * self.devicePixelRatioF())   # 화면 배율이 높아도 흐려지지 않게 함
        if self._scaled.width() != side:
            image = self._image.scaled(side, side, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            self._scaled = image.copy((image.width() - side) // 2, (image.height() - side) // 2, side, side)
        p.setClipPath(shape)
        p.drawPixmap(self.rect(), self._scaled)
