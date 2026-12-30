"""도움말 페이지 — 사용법과 문제 해결. 글은 locales의 help_<주제>_title / help_<주제>_body"""
from dataclasses import asdict

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget

from src.config import HotkeyConfig
from src.i18n import tr
from src.ui.hotkeys import display_name
from src.ui.widgets import SectionCard, scroll_column

_TOPICS = ("start", "move", "look", "missing", "sync", "translation", "service", "problem")


class HelpPage(QWidget):
    """주제별 도움말. 본문의 {동작 이름}에는 현재 단축키를 넣음"""

    open_log = Signal()

    def __init__(self, hotkeys: HotkeyConfig, parent=None):
        super().__init__(parent)
        self._hotkeys = hotkeys
        self._bodies: dict[str, QLabel] = {}
        scroll, column = scroll_column()
        for topic in _TOPICS:
            card = SectionCard(tr(f"help_{topic}_title"))
            body = QLabel()
            body.setWordWrap(True)
            body.setTextInteractionFlags(Qt.TextSelectableByMouse)
            card.add_widget(body)
            column.addWidget(card)
            self._bodies[topic] = body
        btn_log = QPushButton(tr("open_log"))
        btn_log.clicked.connect(self.open_log)
        card.add_widget(btn_log)   # 마지막 주제(문제가 생겼을 때)에서 바로 열 수 있게 함
        column.addStretch()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(scroll)
        self.refresh()

    def refresh(self):
        """바뀐 단축키를 본문에 반영"""
        names = {action: display_name(hotkey) or tr("hk_none")
                 for action, hotkey in asdict(self._hotkeys).items()}
        for topic, body in self._bodies.items():
            body.setText(tr(f"help_{topic}_body", **names))
