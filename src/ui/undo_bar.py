"""설정·테마 화면 아래의 되돌리기 줄과, 설정 항목이 어느 화면에 있는지 찾는 표"""
from dataclasses import dataclass

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget

from src.i18n import tr
from src.ui.widgets import LabeledButton, text_style

_MESSAGE_MS = 4000


@dataclass(frozen=True)
class Place:
    """설정 항목이 있는 곳"""
    page: str                # MainWindow의 페이지
    category: str            # 페이지 안의 분류
    label: str | None = None   # 항목 이름의 locales 키. 없으면 분류 이름만 표시

    def title(self) -> str:
        """화면에 표시할 이름 (예: 오버레이 · 투명도)"""
        prefix = "settings" if self.page == "settings" else "theme_menu"
        category = tr(f"{prefix}_{self.category}")
        return f"{category} · {tr(self.label)}" if self.label else category


# 설정 경로(또는 그 앞부분) → 있는 곳. 설정을 추가하면 여기에도 추가
_PLACES = {
    "language": Place("settings", "general", "language_label"),
    "launch_on_startup": Place("settings", "general", "launch_on_startup"),
    "minimize_to_tray": Place("settings", "general", "minimize_to_tray"),
    "check_updates": Place("settings", "general", "check_updates"),
    "allowed_services": Place("settings", "services"),
    "overlay.click_through": Place("settings", "overlay", "click_through_mode"),
    "overlay.hide_when_paused": Place("settings", "overlay", "hide_when_paused"),
    "overlay.x": Place("settings", "overlay", "target_monitor"),
    "overlay.y": Place("settings", "overlay", "target_monitor"),
    "overlay.width": Place("settings", "overlay", "overlay_width"),
    "overlay.height": Place("settings", "overlay", "overlay_height"),
    "overlay.font_size": Place("settings", "overlay", "font_size"),
    "overlay.line_gap": Place("settings", "overlay", "line_gap"),
    "overlay.row_gap": Place("settings", "overlay", "row_gap"),
    "overlay.emphasis": Place("settings", "overlay", "emphasis"),
    "overlay.opacity": Place("settings", "overlay", "overlay_opacity"),
    "overlay.line_animation": Place("themes", "effects", "theme_animation"),
    "overlay.animation_strength": Place("themes", "effects", "theme_animation_strength"),
    "overlay.edge_fade": Place("themes", "effects", "theme_edge_fade"),
    "overlay.font_family": Place("themes", "font", "theme_font"),
    "overlay.font_weight": Place("themes", "font", "theme_weight"),
    "overlay.saved_themes": Place("themes", "presets"),
    "overlay.theme.highlight": Place("themes", "colors", "theme_highlight_color"),
    "overlay.theme.text": Place("themes", "colors", "theme_text_color"),
    "overlay.theme.background": Place("themes", "colors", "theme_background_color"),
    "overlay.theme.background_opacity": Place("themes", "colors", "theme_background_opacity"),
    "lyrics.source_priority": Place("settings", "lyrics", "section_sources"),
    "lyrics.use_local_folder": Place("settings", "lyrics", "use_local_folder"),
    "lyrics.local_folder": Place("settings", "lyrics", "section_local"),
    "lyrics.default_offset_ms": Place("settings", "lyrics", "default_sync_offset"),
    "translation": Place("settings", "translation"),
    "hotkeys": Place("settings", "hotkeys"),
}


def place_of(paths: list[str]) -> Place:
    """함께 바뀐 항목이 있는 곳. 테마를 고르면 색과 글꼴이 함께 바뀌므로 테마 목록으로 봄"""
    places = {_PLACES.get(path) or _PLACES[path.split(".")[0]] for path in paths}
    if len(places) == 1:
        return places.pop()
    first = min(places, key=list(_PLACES.values()).index)
    if first.page == "themes":
        return Place("themes", "presets")
    return Place(first.page, first.category)


class UndoBar(QWidget):
    """바로 저장된다는 안내와 되돌리기 버튼"""

    undo_clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("undoBar")
        self._label = text_style(QLabel(), "secondary", 12)
        self._button = LabeledButton("undo")
        self._button.setEnabled(False)
        self._button.clicked.connect(self.undo_clicked)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 8, 0, 16)
        layout.addWidget(self._label, 1)
        layout.addWidget(self._button)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(_MESSAGE_MS)
        self._timer.timeout.connect(self._show_hint)
        self.retranslate()

    def retranslate(self):
        """언어를 바꿨을 때 문구 갱신"""
        self._button.setText(tr("undo"))
        self._timer.stop()   # 이전 언어로 표시하던 결과를 지움
        self._show_hint()

    def _show_hint(self):
        self._label.setText(tr("autosave_hint"))

    def show_message(self, text: str):
        """결과를 잠시 표시"""
        self._label.setText(text)
        self._timer.start()

    def set_can_undo(self, enabled: bool):
        self._button.setEnabled(enabled)
