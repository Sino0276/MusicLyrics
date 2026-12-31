"""도움말 페이지 — 사용법과 문제 해결. 글은 locales의 help_<주제>_title / help_<주제>_body"""
import html
from dataclasses import asdict

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget

from src.config import HotkeyConfig
from src.i18n import tr
from src.ui.hotkeys import display_name
from src.ui.widgets import PAGE_MARGIN, ColumnScroll, LabeledButton, page_title, text_style

_TOPICS = ("start", "move", "look", "missing", "sync", "translation", "service", "problem")


class HelpPage(QWidget):
    """주제별 도움말. 본문의 {동작 이름}에는 현재 단축키를 넣음"""

    open_log = Signal()
    open_welcome = Signal()

    def __init__(self, hotkeys: HotkeyConfig, parent=None):
        super().__init__(parent)
        self._hotkeys = hotkeys
        self._bodies: dict[str, QLabel] = {}
        scroll = ColumnScroll()
        column = scroll.column
        column.setContentsMargins(PAGE_MARGIN, 24, PAGE_MARGIN, 32)
        column.addWidget(page_title(tr("nav_help")))
        for topic in _TOPICS:
            section = QVBoxLayout()
            section.setSpacing(8)
            section.addWidget(text_style(QLabel(tr(f"help_{topic}_title")), "text", 16, strong=True))
            body = text_style(QLabel(), "secondary")
            body.setTextFormat(Qt.RichText)
            body.setWordWrap(True)
            body.setTextInteractionFlags(Qt.TextSelectableByMouse)
            section.addWidget(body)
            column.addLayout(section)
            self._bodies[topic] = body
            if topic == "start":
                btn_welcome = QPushButton(tr("welcome_again"))
                btn_welcome.clicked.connect(self.open_welcome)
                section.addWidget(btn_welcome, 0, Qt.AlignLeft)
        btn_log = LabeledButton("log", tr("open_log"))
        btn_log.clicked.connect(self.open_log)
        section.addWidget(btn_log, 0, Qt.AlignLeft)   # 마지막 주제(문제가 생겼을 때)에서 바로 열 수 있게 함
        column.addStretch()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(scroll)
        self.refresh()

    def refresh(self):
        """바뀐 단축키를 본문에 반영"""
        names = {action: display_name(hotkey) or tr("hk_none")
                 for action, hotkey in asdict(self._hotkeys).items()}
        for topic, body in self._bodies.items():
            text = html.escape(tr(f"help_{topic}_body", **names)).replace("\n", "<br>")
            body.setText(f'<div style="line-height: 24px">{text}</div>')
