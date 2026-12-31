"""설정의 업데이트 카드 — 지금 버전, 새 버전 확인과 업데이트"""
from typing import Callable

from PySide6.QtWidgets import QLabel, QPushButton

from src import updater
from src.config import AppConfig
from src.i18n import tr
from src.updater import Updater
from src.ui.widgets import SectionCard, ToggleSwitch, note
from src.version import VERSION


class UpdateCard(SectionCard):
    def __init__(self, cfg: AppConfig, source: Updater, on_update: Callable[[], None],
                 on_open_page: Callable[[], None], on_toggled: Callable[[bool], None], parent=None):
        super().__init__(tr("section_update"), parent)
        self._updater = source
        self._on_update = on_update
        version = tr("update_version", version=VERSION)
        self._note = note()
        if source.kind == updater.SOURCE:
            self.add_widget(QLabel(version))
            self._note.setText(tr("update_from_source"))
            self.add_note(self._note)
            return
        self._button = QPushButton()
        self._button.clicked.connect(self._press)
        self.add_row(version, self._button)
        self._toggle = ToggleSwitch(cfg.check_updates)
        self._toggle.toggled.connect(on_toggled)
        self.add_row(tr("check_updates"), self._toggle)
        self.add_note(self._note)
        self._page = QPushButton(tr("update_open_page"))
        self._page.clicked.connect(on_open_page)
        self.add_action(self._page)
        source.changed.connect(self.refresh)
        self.refresh()

    def _press(self):
        """새 버전이 있으면 업데이트하고, 없으면 확인"""
        if self._updater.release:
            self._on_update()
        else:
            self._updater.check()

    def refresh(self):
        """버튼과 안내를 지금 상태에 맞춤"""
        source, release = self._updater, self._updater.release
        action = "update_check" if not release else "update_now" if source.can_install() else "update_open_page"
        self._button.setText(tr(action))
        self._button.setAccessibleName(tr(action))   # 줄의 이름은 "지금 버전"이라 할 일을 알 수 없음
        self._button.setEnabled(not source.is_busy())
        self._page.setVisible(source.can_install())   # 바로 업데이트할 수 없으면 위의 버튼이 페이지를 엶
        self._note.setText(tr(f"update_state_{source.state}", version=release.version if release else "",
                              percent=source.progress))
