"""설정의 백업 카드 — 파일로 내보내기와 불러오기"""
import logging
from datetime import date
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QStandardPaths, QTimer
from PySide6.QtWidgets import QFileDialog, QPushButton, QScrollArea

from src import backup
from src.config import AppConfig
from src.i18n import tr
from src.log import describe
from src.lyrics import cache
from src.ui import dialogs
from src.ui.widgets import SectionCard, note

log = logging.getLogger(__name__)

_FILTER = "JSON (*.json)"


class BackupCard(SectionCard):
    def __init__(self, cfg: AppConfig, apply: Callable[[backup.Backup], bool], parent=None):
        """apply는 사용자가 확인한 내용을 앱에 넣는 함수. 저장하지 못하면 False를 반환"""
        super().__init__(tr("section_backup"), parent)
        self._cfg = cfg
        self._apply = apply
        for label, action, handler in (("backup_export", "backup_export_button", self._export),
                                       ("backup_import", "backup_import_button", self._import)):
            button = QPushButton(tr(action))
            button.clicked.connect(handler)
            self.add_row(tr(label), button)
        self._note = note(tr("backup_hint"))   # 끝난 뒤에는 결과를 표시
        self.add_note(self._note)

    def _export(self):
        """저장할 곳을 물어 내보냄"""
        try:
            content = backup.collect(self._cfg)
        except cache.ERRORS as e:
            log.warning("백업할 가사를 읽지 못함: %s", describe(e))
            self._show(tr("lib_storage_failed"))
            return
        if content.is_empty():
            self._show(tr("backup_empty"))
            return
        folder = QStandardPaths.writableLocation(QStandardPaths.DocumentsLocation)
        name = f"lyrics-overlay-backup-{date.today().isoformat()}.json"
        path, _ = QFileDialog.getSaveFileName(self, tr("backup_export"), str(Path(folder) / name), _FILTER)
        if not path:
            return
        try:
            backup.write(Path(path), content)
        except OSError as e:
            log.warning("백업을 저장하지 못함: %s", describe(e))
            self._show(tr("backup_export_failed"))
            return
        self._show(tr("backup_exported", items=self._describe(content)))

    def _import(self):
        """파일을 골라 내용을 보여 주고, 확인하면 불러옴"""
        path, _ = QFileDialog.getOpenFileName(self, tr("backup_import"), "", _FILTER)
        if not path:
            return
        try:
            content = backup.read(Path(path))
        except (OSError, ValueError, RecursionError) as e:   # JSON이나 글자가 깨진 것도 ValueError
            log.warning("백업을 읽지 못함: %s", describe(e))
            self._show(tr("backup_import_failed"))
            return
        items = self._describe(content)
        if content.is_empty():
            self._show(tr("backup_empty_file"))
        elif dialogs.confirm(self, tr("backup_import"), tr("backup_confirm", items=items), tr("backup_accept"),
                             tr("backup_confirm_details")):
            self._show(tr("backup_imported", items=items) if self._apply(content) else tr("backup_import_unsaved"))

    def _show(self, text: str):
        """결과를 표시. 창이 작으면 아래에 가려져 있으므로 보이는 곳까지 내림"""
        self._note.setText(text)
        area = self.parentWidget()
        while area and not isinstance(area, QScrollArea):
            area = area.parentWidget()
        if area:   # 글의 줄 수가 바뀌어 높이를 다시 정한 뒤에 내림
            QTimer.singleShot(0, self, lambda: area.ensureWidgetVisible(self._note, 0, 32))

    @staticmethod
    def _describe(content: backup.Backup) -> str:
        """들어 있는 것의 개수. 없는 것은 뺌"""
        return ", ".join(tr(f"backup_count_{name}", n=n) for name, n in content.counts().items() if n)
