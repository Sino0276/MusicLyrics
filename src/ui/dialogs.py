"""관리 창과 같은 모양의 작은 창 — 확인(confirm)과 이름 입력(ask_text).

Qt가 만들어 주는 QMessageBox와 QInputDialog는 아이콘, 버튼 순서, 여백이 앱과 달라 사용하지 않는다.
버튼에는 "예" 대신 누르면 일어날 일을 적는다.
"""
from PySide6.QtCore import Qt
from PySide6.QtGui import QCursor, QGuiApplication
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from src.i18n import tr
from src.ui import theme
from src.ui.widgets import text_style

_WIDTH = 400
_BUTTON_WIDTH = 80
_MAX_NAME = 40


class AppDialog(QDialog):
    """테마 색을 따르는 창. 부모가 없으면 관리 창 없이 연 것이므로 마우스가 있는 모니터의 맨 앞에 표시"""

    def __init__(self, title: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(title)
        if parent is None:
            self.setWindowFlag(Qt.WindowStaysOnTopHint)
        self.apply_colors()   # 창 종류를 바꾸면 창이 새로 만들어지므로 그 뒤에 칠함

    def apply_colors(self):
        """관리 창과 같은 테마 색을 적용"""
        self.setStyleSheet(theme.stylesheet())
        # 한 번도 꾸미지 않은 창을 지우면 Qt가 그 색을 잊지 않아, 같은 메모리에 생긴 다음 창이 이전 색으로 보임
        self.ensurePolished()
        theme.paint_title_bar(self)

    def bring_to_front(self):
        """창을 보여 줌. 단축키로 열면 Windows가 다른 창 뒤에 둘 수 있어 위로 올림"""
        self.show()
        self.raise_()
        self.activateWindow()

    def move_to_cursor_screen(self):
        """마우스가 있는 모니터의 가운데로 이동. 화면보다 크면 제목 표시줄이 보이게 위를 맞춤"""
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        frame = self.frameGeometry()
        available = screen.availableGeometry()
        frame.moveCenter(available.center())
        frame.moveTop(max(frame.top(), available.top()))
        self.move(frame.topLeft())


class FormDialog(AppDialog):
    """내용(body)과 오른쪽 아래의 취소·실행 버튼으로 된 창"""

    def __init__(self, title: str, accept: str, parent: QWidget | None = None, danger: bool = False, width: int = _WIDTH):
        super().__init__(title, parent)
        self._width = width
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(24)
        self.body = QVBoxLayout()
        self.body.setSpacing(8)
        layout.addLayout(self.body, 1)

        self.btn_cancel = QPushButton(tr("dialog_cancel"))
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_accept = QPushButton(accept)
        self.btn_accept.setObjectName("dangerBtn" if danger else "primaryBtn")
        self.btn_accept.clicked.connect(self.accept)
        self.buttons = QHBoxLayout()
        self.buttons.setSpacing(8)
        self.buttons.addStretch()
        for button in (self.btn_cancel, self.btn_accept):
            button.setMinimumWidth(_BUTTON_WIDTH)
            self.buttons.addWidget(button)
        layout.addLayout(self.buttons)
        # 되돌릴 수 없는 일은 Enter를 잘못 눌러도 실행되지 않게 함
        first = self.btn_cancel if danger else self.btn_accept
        first.setDefault(True)
        first.setFocus()

    def fit(self):
        """내용을 다 넣은 뒤 글자가 잘리지 않는 높이로 맞추고, 버튼이 내용 다음에 오게 함"""
        for button in (self.btn_cancel, self.btn_accept):
            button.raise_()   # 먼저 만들었으므로 그대로 두면 화면 읽기 프로그램이 버튼부터 읽음
        for widget in self.findChildren(QWidget):
            widget.ensurePolished()   # 스타일시트의 글자 크기를 반영해야 높이를 알 수 있음
        self.setFixedWidth(self._width)
        layout = self.layout()
        layout.activate()
        height = layout.totalHeightForWidth(self._width) if layout.hasHeightForWidth() else layout.totalSizeHint().height()
        self.setFixedHeight(-(-height // 8) * 8)

    def ask(self) -> bool:
        """창을 띄우고 실행 버튼을 눌렀는지 반환"""
        self.fit()
        if self.parent() is None:
            self.move_to_cursor_screen()
            self.bring_to_front()
        accepted = self.exec() == QDialog.Accepted
        self.deleteLater()
        return accepted


class ConfirmDialog(FormDialog):
    """질문 하나와 작은 설명"""

    def __init__(self, title: str, question: str, accept: str, details: str = "", danger: bool = False,
                 parent: QWidget | None = None):
        super().__init__(title, accept, parent, danger)
        for label in (text_style(QLabel(question), "text", 16, strong=True),
                      text_style(QLabel(details), "secondary") if details else None):
            if label:
                label.setTextFormat(Qt.PlainText)   # 테마 이름에 <b> 같은 글자가 있어도 그대로 표시
                label.setWordWrap(True)
                self.body.addWidget(label)


class TextDialog(FormDialog):
    """한 줄 입력. 비어 있으면 실행할 수 없음"""

    def __init__(self, title: str, label: str, accept: str, text: str = "", parent: QWidget | None = None):
        super().__init__(title, accept, parent)
        self.edit = QLineEdit(text)
        self.edit.setMaxLength(_MAX_NAME)
        self.edit.setAccessibleName(label)
        self.edit.textChanged.connect(self._check)
        self.body.addWidget(text_style(QLabel(label), "secondary"))
        self.body.addWidget(self.edit)
        self.edit.selectAll()   # 바로 입력하면 추천 이름을 대신하게 함
        self.edit.setFocus()
        self._check()

    def value(self) -> str:
        return self.edit.text().strip()

    def _check(self):
        self.btn_accept.setEnabled(bool(self.value()))


def confirm(parent: QWidget | None, title: str, question: str, accept: str, details: str = "",
            danger: bool = False) -> bool:
    """해도 되는지 물음. danger는 지우는 일처럼 조심해야 하는 동작"""
    return ConfirmDialog(title, question, accept, details, danger, parent).ask()


def ask_text(parent: QWidget | None, title: str, label: str, accept: str, text: str = "") -> str | None:
    """이름을 입력받음. 취소하면 None"""
    dialog = TextDialog(title, label, accept, text, parent)
    return dialog.value() if dialog.ask() else None
