"""설정 페이지 — 위쪽 탭에서 분류를 고르면 그 분류의 설정만 표시.

분류를 추가하려면 _CATEGORIES에 이름을 넣고 _build_<이름>과 locales의 settings_<이름>을 만든다.
새 설정값은 undo_bar._PLACES에도 추가해야 되돌릴 때 이름과 위치를 표시할 수 있다.
"""
from typing import Callable

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QPushButton, QSizePolicy, QSpinBox, QStyledItemDelegate, QWidget,
)

from src.config import AppConfig, set_startup_registry
from src.i18n import LANGUAGES, I18n, tr
from src.lyrics.translators.claude import DEFAULT_MODEL, MODELS
from src.media.service_filter import SERVICES
from src.ui import theme
from src.ui.backup_card import BackupCard
from src.ui.update_card import UpdateCard
from src.ui.category_view import CategoryView
from src.ui.hotkey_card import HotkeyCard
from src.ui.icons import paint_icon
from src.ui.lyrics_view import EMPHASES
from src.ui.overlay import MIN_H, MIN_W
from src.ui.widgets import SectionCard, ToggleSwitch, ignore_wheel, leave_undo_to_window, note, text_style

_CATEGORIES = ("general", "overlay", "services", "lyrics", "translation", "hotkeys")

# 오버레이 크기 입력칸의 상한. 드래그로 키운 크기가 잘리지 않도록 모니터보다 넉넉하게 둠
_MAX_OVERLAY_SIZE = 9999
_FIELD_WIDTH = 272   # 오른쪽 입력칸의 너비
_NUMBER_WIDTH = 120
_SOURCE_HEIGHT = 40  # 소스 목록 한 줄의 높이

# API 키를 넣어 쓰는 번역 서비스 (lyrics.translators.PROVIDERS의 키)
_KEY_TRANSLATORS = ("deepl", "claude")
_PROVIDER_NAMES = {"deepl": "DeepL", "claude": "Claude", "google": "Google"}


def provider_name(provider: str) -> str:
    """번역 서비스의 표시 이름"""
    return _PROVIDER_NAMES.get(provider, provider)


class _GripDelegate(QStyledItemDelegate):
    """끌어서 옮길 수 있음을 알리는 손잡이를 줄 오른쪽에 그림"""

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        area = QRectF(option.rect)
        paint_icon(painter, QRectF(area.right() - 32, area.y(), 24, area.height()), "grip",
                   theme.colors().secondary, 14)


class SettingsPage(CategoryView):
    """분류별 설정. 바꾸는 즉시 반영하고 저장하므로, 설정값을 바꾼 뒤에는 항상 changed를 보낼 것"""

    changed = Signal()       # 설정값이 바뀜 (이미 반영됨)
    open_themes = Signal()   # 테마 화면 열기를 누름

    def __init__(self, cfg: AppConfig, controller=None, parent=None):
        super().__init__(tr("nav_settings"), parent)
        self._cfg = cfg
        self._ctrl = controller
        for name in _CATEGORIES:
            self.add_category(name, tr(f"settings_{name}"), getattr(self, f"_build_{name}")())
        ignore_wheel(self)
        leave_undo_to_window(self)
        self.set_service_warning(False)
        self.set_key_problems({})
        self.show_category(_CATEGORIES[0])

    def _set(self, target, name: str, value):
        """설정 하나를 바꾸고 알림"""
        setattr(target, name, value)
        self.changed.emit()

    # ── 일반 ─────────────────────────────────────────────────────────────

    def _build_general(self) -> list[SectionCard]:
        """언어, 시작과 종료, 오류 기록, 업데이트, 백업"""
        card = SectionCard()
        self._cmb_lang = QComboBox()
        self._cmb_lang.setFixedWidth(_FIELD_WIDTH)
        for code, name in LANGUAGES.items():
            self._cmb_lang.addItem(name, code)
        self._cmb_lang.setCurrentIndex(max(0, self._cmb_lang.findData(self._cfg.language)))
        self._cmb_lang.currentIndexChanged.connect(self._on_lang_changed)
        card.add_row(tr("language_label"), self._cmb_lang)

        self._tgl_startup = self._add_toggle(
            card, tr("launch_on_startup"), self._cfg.launch_on_startup, self._on_startup_toggled)
        self._tgl_minimize = self._add_toggle(
            card, tr("minimize_to_tray"), self._cfg.minimize_to_tray,
            lambda enabled: self._set(self._cfg, "minimize_to_tray", enabled))
        btn_log = QPushButton(tr("open"))
        if self._ctrl:
            btn_log.clicked.connect(self._ctrl.open_log)
        card.add_row(tr("error_log"), btn_log)
        cards = [card]
        if self._ctrl:
            self._update = UpdateCard(self._cfg, self._ctrl.updater, self._ctrl.update_app,
                                      self._ctrl.open_release_page,
                                      lambda enabled: self._set(self._cfg, "check_updates", enabled))
            cards.append(self._update)
        self._backup = BackupCard(self._cfg, self._ctrl.import_backup if self._ctrl else lambda _content: False)
        return [*cards, self._backup]

    @staticmethod
    def _add_toggle(card: SectionCard, label: str, checked: bool, handler: Callable[[bool], None],
                    hint: str = "") -> ToggleSwitch:
        """켜고 끄는 한 줄"""
        toggle = ToggleSwitch(checked)
        toggle.toggled.connect(handler)
        card.add_row(label, toggle, hint)
        return toggle

    def _on_lang_changed(self, _index: int):
        """언어 전환 (→ language_changed → MainWindow가 페이지를 다시 만듦)"""
        self._cfg.language = self._cmb_lang.currentData()
        I18n.instance().set_language(self._cfg.language)
        self.changed.emit()

    def _on_startup_toggled(self, enabled: bool):
        set_startup_registry(enabled)
        self._set(self._cfg, "launch_on_startup", enabled)

    # ── 오버레이 ─────────────────────────────────────────────────────────

    def _build_overlay(self) -> list[SectionCard]:
        """표시 여부와 위치, 크기와 투명도, 테마 화면으로 가는 버튼"""
        cfg = self._cfg.overlay
        shown = SectionCard(tr("section_overlay_show"))
        self._toggle_overlay_visible = self._add_toggle(
            shown, tr("show_overlay"), self._ctrl.is_overlay_visible() if self._ctrl else True,
            self._on_overlay_visible_toggled)
        self._toggle_click_through = self._add_toggle(
            shown, tr("click_through_mode"), cfg.click_through, self._on_click_through_toggled,
            tr("click_through_hint"))
        self._add_toggle(shown, tr("hide_when_paused"), cfg.hide_when_paused, self._on_hide_when_paused_toggled)
        self._cmb_monitor = QComboBox()
        self._cmb_monitor.setFixedWidth(_FIELD_WIDTH)
        self._cmb_monitor.activated.connect(self._on_monitor_selected)
        shown.add_row(tr("target_monitor"), self._cmb_monitor)
        self.refresh_monitors()

        size = SectionCard(tr("section_overlay_size"))
        self._spn_overlay_w = self._add_number(
            size, tr("overlay_width"), MIN_W, _MAX_OVERLAY_SIZE, 20, cfg.width, self._on_overlay_size_changed)
        self._spn_overlay_h = self._add_number(
            size, tr("overlay_height"), MIN_H, _MAX_OVERLAY_SIZE, 10, cfg.height, self._on_overlay_size_changed)
        self._spn_font_size = self._add_number(
            size, tr("font_size"), 10, 48, 1, cfg.font_size, self._on_font_size_changed)
        self._spn_opacity = self._add_number(
            size, tr("overlay_opacity"), 10, 100, 1, round(cfg.opacity * 100), self._on_opacity_changed)

        lyrics = SectionCard(tr("section_lyrics_look"))
        self._add_number(lyrics, tr("line_gap"), 8, 80, 4, cfg.line_gap, lambda value: self._set_look("line_gap", value))
        self._add_number(lyrics, tr("row_gap"), 0, 40, 2, cfg.row_gap, lambda value: self._set_look("row_gap", value))
        self._cmb_emphasis = QComboBox()
        self._cmb_emphasis.setFixedWidth(_FIELD_WIDTH)
        for name in EMPHASES:
            self._cmb_emphasis.addItem(tr(f"emphasis_{name}"), name)
        self._cmb_emphasis.setCurrentIndex(max(0, self._cmb_emphasis.findData(cfg.emphasis)))
        self._cmb_emphasis.currentIndexChanged.connect(
            lambda _: self._set_look("emphasis", self._cmb_emphasis.currentData()))
        lyrics.add_row(tr("emphasis"), self._cmb_emphasis, tr("emphasis_hint"))

        look = SectionCard()
        self._btn_themes = QPushButton(tr("settings_open_themes"))
        self._btn_themes.clicked.connect(self.open_themes)
        look.add_row(tr("section_overlay_look"), self._btn_themes, tr("settings_look_hint"))
        return [shown, size, lyrics, look]

    @staticmethod
    def _add_number(card: SectionCard, label: str, low: int, high: int, step: int, value: int,
                    handler: Callable[[int], None]) -> QSpinBox:
        """숫자 입력칸 한 줄"""
        spin = QSpinBox()
        spin.setFixedWidth(_NUMBER_WIDTH)
        spin.setRange(low, high)
        spin.setSingleStep(step)
        spin.setValue(value)
        spin.valueChanged.connect(handler)
        card.add_row(label, spin)
        return spin

    def _set_look(self, name: str, value):
        """가사의 모양을 바꿔 오버레이와 재생 중 화면에 바로 표시"""
        setattr(self._cfg.overlay, name, value)
        if self._ctrl:
            self._ctrl.apply_overlay_style()

    def _on_overlay_visible_toggled(self, enabled: bool):
        if self._ctrl:
            self._ctrl.set_overlay_visible(enabled)

    def _on_hide_when_paused_toggled(self, enabled: bool):
        """멈춰 둔 상태에서 바꿔도 바로 반영되도록 컨트롤러로 전달"""
        if self._ctrl:
            self._ctrl.set_hide_when_paused(enabled)
        self._set(self._cfg.overlay, "hide_when_paused", enabled)

    def _on_click_through_toggled(self, enabled: bool):
        """컨트롤러의 set_click_through로 전달 (toggle이 아님 — 상태 역전 방지)"""
        if self._ctrl:
            self._ctrl.set_click_through(enabled)
        else:
            self._cfg.overlay.click_through = enabled
        self.changed.emit()

    def refresh_monitors(self):
        """모니터 목록을 다시 채우고 오버레이가 있는 모니터를 선택"""
        combo = self._cmb_monitor
        combo.clear()
        for number, screen in enumerate(QGuiApplication.screens(), 1):
            size = screen.size() * screen.devicePixelRatio()
            name = tr("monitor_item", n=number, w=size.width(), h=size.height())
            if screen is QGuiApplication.primaryScreen():
                name += f" · {tr('monitor_primary')}"
            combo.addItem(name)
        if self._ctrl:
            combo.setCurrentIndex(self._ctrl.overlay_screen())

    def _on_monitor_selected(self, index: int):
        if self._ctrl:
            self._ctrl.move_overlay_to_screen(index)
            self.changed.emit()

    def _on_overlay_size_changed(self, _value: int):
        cfg = self._cfg.overlay
        cfg.width, cfg.height = self._spn_overlay_w.value(), self._spn_overlay_h.value()
        if self._ctrl:
            self._ctrl.set_overlay_size(cfg.width, cfg.height)
        self.changed.emit()

    def _on_font_size_changed(self, size: int):
        if self._ctrl:
            self._ctrl.set_font_size(size)
        else:
            self._cfg.overlay.font_size = size
        self.changed.emit()

    def _on_opacity_changed(self, value: int):
        self._cfg.overlay.opacity = value / 100
        if self._ctrl:
            self._ctrl.set_overlay_opacity(value / 100)
        self.changed.emit()

    def sync(self):
        """이 화면 밖에서(단축키, 드래그, 처음 실행 안내) 바뀐 값을 표시. 신호를 막아 다시 컨트롤러로 돌아가지 않게 함"""
        self._tgl_startup.set_checked(self._cfg.launch_on_startup)
        for service, toggle in self._chk_services.items():
            toggle.set_checked(service in self._cfg.allowed_services)
        cfg = self._cfg.overlay
        self._toggle_click_through.set_checked(cfg.click_through)
        if self._ctrl:
            self._toggle_overlay_visible.set_checked(self._ctrl.is_overlay_visible())
            self._cmb_monitor.setCurrentIndex(self._ctrl.overlay_screen())
        for spin, value in ((self._spn_font_size, cfg.font_size), (self._spn_overlay_w, cfg.width),
                            (self._spn_overlay_h, cfg.height), (self._spn_opacity, round(cfg.opacity * 100))):
            spin.blockSignals(True)
            spin.setValue(value)
            spin.blockSignals(False)

    # ── 재생 서비스 ──────────────────────────────────────────────────────

    def _build_services(self) -> list[SectionCard]:
        """가사를 표시할 서비스와 구분 실패 경고"""
        card = SectionCard(tr("section_services"))
        hints = {"youtube_music": "service_youtube_music_hint", "apple_music": "service_web_hint", "flo": "service_web_hint"}
        self._chk_services = {
            service: self._add_toggle(card, tr(f"service_{service}"), service in self._cfg.allowed_services,
                                      self._on_services_changed,
                                      tr(hints[service]) if service in hints else "")
            for service in SERVICES}
        card.add_note(note(tr("services_hint")))
        self._lbl_service_warning = text_style(note(tr("service_unknown_notice")), "warning", 12)
        card.add_note(self._lbl_service_warning)
        return [card]

    def _on_services_changed(self, _checked: bool):
        """허용 서비스를 바로 반영"""
        services = [service for service, check in self._chk_services.items() if check.isChecked()]
        if self._ctrl:
            self._ctrl.set_allowed_services(services)
        else:
            self._cfg.allowed_services = services
        self.changed.emit()

    def set_service_warning(self, visible: bool):
        """유튜브 뮤직 구분 실패 경고. 다른 분류를 보고 있어도 알 수 있게 메뉴에도 표시"""
        self._show_warning("services", self._lbl_service_warning, visible)

    def _show_warning(self, category: str, label: QLabel, visible: bool):
        """분류 안의 경고 문구와, 그 분류 이름 옆의 표시"""
        label.setVisible(visible)
        self._buttons[category].setText(tr(f"settings_{category}") + ("  ⚠" if visible else ""))

    # ── 가사 검색 ────────────────────────────────────────────────────────

    def _build_lyrics(self) -> list[SectionCard]:
        """소스 순서, 로컬 폴더, 싱크"""
        cfg = self._cfg.lyrics
        sources = SectionCard(tr("section_sources"))
        self._lst_priority = QListWidget()
        self._lst_priority.setDragDropMode(QAbstractItemView.InternalMove)
        self._lst_priority.setItemDelegate(_GripDelegate(self._lst_priority))
        for source in cfg.source_priority:
            item = QListWidgetItem(tr(f"source_{source}"))
            item.setData(Qt.UserRole, source)   # 소스 키 보존
            item.setSizeHint(QSize(0, _SOURCE_HEIGHT))
            self._lst_priority.addItem(item)
        # 스크롤하지 않고 순서를 모두 볼 수 있게 함
        self._lst_priority.setFixedHeight(_SOURCE_HEIGHT * self._lst_priority.count())
        self._lst_priority.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)   # 카드가 남는 높이를 차지하지 않게
        self._lst_priority.model().rowsMoved.connect(self._on_priority_reordered)
        sources.add_widget(self._lst_priority)
        sources.add_note(note(tr("source_priority_hint")))

        local = SectionCard(tr("section_local"))
        self._add_toggle(local, tr("use_local_folder"), cfg.use_local_folder,
                         lambda enabled: self._set(cfg, "use_local_folder", enabled))
        self._edit_folder = QLineEdit(cfg.local_folder)
        self._edit_folder.setPlaceholderText(tr("folder_path_placeholder"))
        self._edit_folder.setAccessibleName(tr("folder_path_placeholder"))
        self._edit_folder.textChanged.connect(lambda path: self._set(cfg, "local_folder", path))
        btn_browse = QPushButton(tr("browse"))
        btn_browse.clicked.connect(self._browse_folder)
        folder = QWidget()
        folder_layout = QHBoxLayout(folder)
        folder_layout.setContentsMargins(0, 0, 0, 0)
        folder_layout.setSpacing(8)
        folder_layout.addWidget(self._edit_folder, 1)
        folder_layout.addWidget(btn_browse)
        local.add_widget(folder)

        sync = SectionCard(tr("section_sync"))
        self._spn_offset = self._add_number(
            sync, tr("default_sync_offset"), -5000, 5000, 50, cfg.default_offset_ms,
            self._on_default_offset_changed)
        return [sources, local, sync]

    def _add_key(self, card: SectionCard, label: str, placeholder: str, target, name: str) -> QLineEdit:
        """가려서 표시하는 API 키 입력칸 한 줄"""
        edit = QLineEdit(getattr(target, name))
        edit.setPlaceholderText(placeholder)
        edit.setEchoMode(QLineEdit.Password)
        edit.setFixedWidth(_FIELD_WIDTH)
        edit.textChanged.connect(lambda key: self._set(target, name, key.strip()))
        card.add_row(label, edit)
        return edit

    def _on_priority_reordered(self):
        self._set(self._cfg.lyrics, "source_priority", [
            self._lst_priority.item(i).data(Qt.UserRole) for i in range(self._lst_priority.count())])

    def _browse_folder(self):
        path = QFileDialog.getExistingDirectory(self, tr("use_local_folder"))
        if path:
            self._edit_folder.setText(path)

    def _on_default_offset_changed(self, offset_ms: int):
        if self._ctrl:
            self._ctrl.set_default_offset(offset_ms)
        else:
            self._cfg.lyrics.default_offset_ms = offset_ms
        self.changed.emit()

    # ── 번역 ─────────────────────────────────────────────────────────────

    def _build_translation(self) -> list[SectionCard]:
        """먼저 쓸 번역 서비스와 서비스별 API 키 (자동 전환에 쓰이므로 모두 표시)"""
        cfg = self._cfg.translation
        card = SectionCard()
        combo = QComboBox()
        combo.setFixedWidth(_FIELD_WIDTH)
        for provider in _KEY_TRANSLATORS:
            combo.addItem(provider_name(provider), provider)
        combo.setCurrentIndex(max(0, combo.findData(cfg.provider)))

        def _on_provider_changed(_index: int):
            self._set(cfg, "provider", combo.currentData())
            self._refresh_translation()

        combo.currentIndexChanged.connect(_on_provider_changed)
        card.add_row(tr("translation_first"), combo)
        for provider in _KEY_TRANSLATORS:
            name = provider_name(provider)
            self._add_key(card, f"{name} API Key", tr("translation_key_placeholder", name=name), cfg,
                          f"{provider}_api_key").editingFinished.connect(self._refresh_translation)
        models = QComboBox()
        models.setFixedWidth(_FIELD_WIDTH)
        for model in MODELS:
            models.addItem(tr(f"claude_model_{model}"), model)
        models.setCurrentIndex(models.findData(cfg.claude_model if cfg.claude_model in MODELS else DEFAULT_MODEL))
        models.currentIndexChanged.connect(lambda _: self._set(cfg, "claude_model", models.currentData()))
        card.add_row(tr("claude_model"), models, tr("claude_model_hint"))
        card.add_note(note(tr("translation_fallback_hint")))
        self._lbl_key_problems = text_style(note(""), "warning", 12)
        card.add_note(self._lbl_key_problems)
        return [card]

    def set_key_problems(self, problems: dict[str, str]):
        """키가 틀리거나 한도를 다 쓴 서비스(→ 오류 종류)의 경고"""
        self._lbl_key_problems.setText("\n".join(
            tr(f"translation_error_{kind}", name=provider_name(provider))
            for provider, kind in problems.items()))
        self._show_warning("translation", self._lbl_key_problems, bool(problems))

    def _refresh_translation(self):
        """번역 설정 변경을 현재 곡에 반영"""
        if self._ctrl:
            self._ctrl.refresh_translation()

    # ── 단축키 ───────────────────────────────────────────────────────────

    def _build_hotkeys(self) -> list[SectionCard]:
        card = HotkeyCard(self._cfg.hotkeys, self._ctrl.unavailable_hotkeys if self._ctrl else tuple)
        if self._ctrl:
            card.changed.connect(self._ctrl.set_hotkey)
            card.capturing_changed.connect(self._ctrl.pause_hotkeys)
        return [card]
