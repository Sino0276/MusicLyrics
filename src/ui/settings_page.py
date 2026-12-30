"""설정 페이지 — 왼쪽에서 분류를 고르면 오른쪽에 그 분류의 설정만 표시.

분류를 추가하려면 _CATEGORIES에 이름을 넣고 _build_<이름>과 locales의 settings_<이름>을 만든다.
"""
from typing import Callable

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QPushButton, QSizePolicy, QSpinBox, QStackedWidget, QVBoxLayout,
    QWidget,
)

from src.config import AppConfig, save_config, set_startup_registry
from src.i18n import I18n, tr
from src.media.service_filter import SERVICES
from src.ui.hotkey_card import HotkeyCard
from src.ui.overlay import MIN_H, MIN_W
from src.ui.widgets import SectionCard, ToggleSwitch, ignore_wheel, scroll_column, set_state, text_style

_CATEGORIES = ("general", "overlay", "services", "lyrics", "translation", "hotkeys")

# 오버레이 크기 입력칸의 상한. 드래그로 키운 크기가 잘리지 않도록 모니터보다 넉넉하게 둠
_MAX_OVERLAY_SIZE = 9999
_FIELD_WIDTH = 240   # 오른쪽 입력칸의 너비
_NUMBER_WIDTH = 120
_SOURCE_HEIGHT = 30  # 소스 목록 한 줄의 높이

_LANGUAGES = {"ko": "한국어", "en": "English", "ja": "日本語"}

# API 키를 넣어 쓰는 번역 서비스 (lyrics.translators.PROVIDERS의 키)
_KEY_TRANSLATORS = ("deepl", "claude")
_PROVIDER_NAMES = {"deepl": "DeepL", "claude": "Claude", "google": "Google"}


def provider_name(provider: str) -> str:
    """번역 서비스의 표시 이름"""
    return _PROVIDER_NAMES.get(provider, provider)


class SettingsPage(QWidget):
    """분류별 설정. 언어를 바꾸면 MainWindow가 새로 만듦"""

    saved = Signal()         # 저장 버튼을 누름
    open_themes = Signal()   # 테마 화면 열기를 누름

    def __init__(self, cfg: AppConfig, controller=None, category: str = _CATEGORIES[0], parent=None):
        super().__init__(parent)
        self._cfg = cfg
        self._ctrl = controller
        self._buttons: dict[str, QPushButton] = {}
        self._stack = QStackedWidget()

        menu = QWidget()
        menu.setObjectName("categoryMenu")
        menu.setAttribute(Qt.WA_StyledBackground)   # 오른쪽 경계선을 그리기 위해 필요
        menu.setFixedWidth(150)
        menu_layout = QVBoxLayout(menu)
        menu_layout.setContentsMargins(10, 16, 10, 16)
        menu_layout.setSpacing(4)
        for name in _CATEGORIES:
            button = QPushButton(tr(f"settings_{name}"))
            button.setObjectName("categoryBtn")
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(lambda _, n=name: self.show_category(n))
            menu_layout.addWidget(button)
            self._buttons[name] = button
            scroll, column = scroll_column()
            for card in getattr(self, f"_build_{name}")():
                column.addWidget(card)
            column.addStretch()
            self._stack.addWidget(scroll)
        menu_layout.addStretch()

        body = QHBoxLayout()
        body.setSpacing(0)
        body.addWidget(menu)
        body.addWidget(self._stack, 1)

        # 저장 버튼 — 분류나 스크롤 위치와 관계없이 항상 보임
        btn_save = QPushButton(tr("save"))
        btn_save.setObjectName("primaryBtn")
        btn_save.setFixedWidth(100)
        btn_save.clicked.connect(self._save)
        footer = QHBoxLayout()
        footer.setContentsMargins(20, 10, 20, 10)
        footer.addStretch()
        footer.addWidget(btn_save)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addLayout(body, 1)
        layout.addLayout(footer)
        ignore_wheel(self)
        self.set_service_warning(False)
        self.show_category(category)

    # ── 분류 ─────────────────────────────────────────────────────────────

    def category(self) -> str:
        """보고 있는 분류"""
        return _CATEGORIES[self._stack.currentIndex()]

    def show_category(self, name: str):
        """분류의 설정을 표시"""
        self._stack.setCurrentIndex(_CATEGORIES.index(name))
        for other, button in self._buttons.items():
            set_state(button, "active", other == name)

    # ── 일반 ─────────────────────────────────────────────────────────────

    def _build_general(self) -> list[SectionCard]:
        """언어, 시작과 종료, 오류 기록"""
        card = SectionCard(tr("section_general"))
        self._cmb_lang = QComboBox()
        self._cmb_lang.setFixedWidth(_FIELD_WIDTH)
        for code, name in _LANGUAGES.items():
            self._cmb_lang.addItem(name, code)
        self._cmb_lang.setCurrentIndex(max(0, self._cmb_lang.findData(self._cfg.language)))
        self._cmb_lang.currentIndexChanged.connect(self._on_lang_changed)
        card.add_row(tr("language_label"), self._cmb_lang)

        self._add_check(card, tr("launch_on_startup"), self._cfg.launch_on_startup, self._on_startup_toggled)
        self._add_check(card, tr("minimize_to_tray"), self._cfg.minimize_to_tray,
                        lambda enabled: setattr(self._cfg, "minimize_to_tray", enabled))
        btn_log = QPushButton(tr("open_log"))
        if self._ctrl:
            btn_log.clicked.connect(self._ctrl.open_log)
        card.add_widget(btn_log)
        return [card]

    @staticmethod
    def _add_check(card: SectionCard, text: str, checked: bool, handler: Callable[[bool], None]) -> QCheckBox:
        """체크박스 한 줄"""
        check = QCheckBox(text)
        check.setChecked(checked)
        check.toggled.connect(handler)
        card.add_widget(check)
        return check

    def _on_lang_changed(self, _index: int):
        """언어 전환 (→ language_changed → MainWindow가 페이지를 다시 만듦)"""
        self._cfg.language = self._cmb_lang.currentData()
        I18n.instance().set_language(self._cfg.language)

    def _on_startup_toggled(self, enabled: bool):
        self._cfg.launch_on_startup = enabled
        set_startup_registry(enabled)

    # ── 오버레이 ─────────────────────────────────────────────────────────

    def _build_overlay(self) -> list[SectionCard]:
        """표시 여부와 위치, 크기와 투명도, 테마 화면으로 가는 버튼"""
        cfg = self._cfg.overlay
        shown = SectionCard(tr("section_overlay_show"))
        self._toggle_overlay_visible = ToggleSwitch(self._ctrl.is_overlay_visible() if self._ctrl else True)
        self._toggle_overlay_visible.toggled.connect(self._on_overlay_visible_toggled)
        shown.add_row(tr("show_overlay"), self._toggle_overlay_visible)
        self._toggle_click_through = ToggleSwitch(cfg.click_through)
        self._toggle_click_through.toggled.connect(self._on_click_through_toggled)
        shown.add_row(tr("click_through_mode"), self._toggle_click_through)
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
            size, tr("overlay_opacity"), 10, 100, 1, int(cfg.opacity * 100), self._on_opacity_changed)

        look = SectionCard(tr("section_overlay_look"))
        self._add_hint(look, tr("settings_look_hint"))
        self._btn_themes = QPushButton(tr("settings_open_themes"))
        self._btn_themes.clicked.connect(self.open_themes)
        look.add_widget(self._btn_themes)
        return [shown, size, look]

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

    @staticmethod
    def _add_hint(card: SectionCard, text: str) -> QLabel:
        """작은 설명"""
        hint = text_style(QLabel(text), "secondary", 11)
        hint.setWordWrap(True)
        card.add_widget(hint)
        return hint

    def _on_overlay_visible_toggled(self, enabled: bool):
        if self._ctrl:
            self._ctrl.set_overlay_visible(enabled)

    def _on_click_through_toggled(self, enabled: bool):
        """컨트롤러의 set_click_through로 전달 (toggle이 아님 — 상태 역전 방지)"""
        if self._ctrl:
            self._ctrl.set_click_through(enabled)
        else:
            self._cfg.overlay.click_through = enabled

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

    def _on_overlay_size_changed(self, _value: int):
        cfg = self._cfg.overlay
        cfg.width, cfg.height = self._spn_overlay_w.value(), self._spn_overlay_h.value()
        if self._ctrl:
            self._ctrl.set_overlay_size(cfg.width, cfg.height)

    def _on_font_size_changed(self, size: int):
        if self._ctrl:
            self._ctrl.set_font_size(size)
        else:
            self._cfg.overlay.font_size = size

    def _on_opacity_changed(self, value: int):
        self._cfg.overlay.opacity = value / 100
        if self._ctrl:
            self._ctrl.set_overlay_opacity(value / 100)

    def sync_overlay(self):
        """단축키나 드래그로 바뀐 오버레이 상태를 표시. 신호를 막아 다시 컨트롤러로 돌아가지 않게 함"""
        cfg = self._cfg.overlay
        self._toggle_click_through.set_checked(cfg.click_through)
        if self._ctrl:
            self._toggle_overlay_visible.set_checked(self._ctrl.is_overlay_visible())
            self._cmb_monitor.setCurrentIndex(self._ctrl.overlay_screen())
        for spin, value in ((self._spn_font_size, cfg.font_size), (self._spn_overlay_w, cfg.width),
                            (self._spn_overlay_h, cfg.height), (self._spn_opacity, int(cfg.opacity * 100))):
            spin.blockSignals(True)
            spin.setValue(value)
            spin.blockSignals(False)

    # ── 재생 서비스 ──────────────────────────────────────────────────────

    def _build_services(self) -> list[SectionCard]:
        """가사를 표시할 서비스와 구분 실패 경고"""
        card = SectionCard(tr("section_services"))
        self._chk_services = {
            service: self._add_check(card, tr(f"service_{service}"), service in self._cfg.allowed_services,
                                     self._on_services_changed)
            for service in SERVICES}
        self._add_hint(card, tr("services_hint"))
        self._lbl_service_warning = text_style(QLabel(tr("service_unknown_notice")), "warning", 11)
        self._lbl_service_warning.setWordWrap(True)
        card.add_widget(self._lbl_service_warning)
        return [card]

    def _on_services_changed(self, _checked: bool):
        """허용 서비스를 바로 반영"""
        services = [service for service, check in self._chk_services.items() if check.isChecked()]
        if self._ctrl:
            self._ctrl.set_allowed_services(services)
        else:
            self._cfg.allowed_services = services

    def set_service_warning(self, visible: bool):
        """유튜브 뮤직 구분 실패 경고. 다른 분류를 보고 있어도 알 수 있게 메뉴에도 표시"""
        self._lbl_service_warning.setVisible(visible)
        self._buttons["services"].setText(tr("settings_services") + ("  ⚠" if visible else ""))

    # ── 가사 검색 ────────────────────────────────────────────────────────

    def _build_lyrics(self) -> list[SectionCard]:
        """소스 순서, 로컬 폴더, 싱크"""
        cfg = self._cfg.lyrics
        sources = SectionCard(tr("section_sources"))
        self._add_hint(sources, tr("source_priority_hint"))
        self._lst_priority = QListWidget()
        self._lst_priority.setDragDropMode(QAbstractItemView.InternalMove)
        for source in cfg.source_priority:
            item = QListWidgetItem(tr(f"source_{source}"))
            item.setData(Qt.UserRole, source)   # 소스 키 보존
            item.setSizeHint(QSize(0, _SOURCE_HEIGHT))
            self._lst_priority.addItem(item)
        # 스크롤하지 않고 순서를 모두 볼 수 있게 함
        self._lst_priority.setFixedHeight(_SOURCE_HEIGHT * self._lst_priority.count() + 4)
        self._lst_priority.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)   # 카드가 남는 높이를 차지하지 않게
        self._lst_priority.model().rowsMoved.connect(self._on_priority_reordered)
        sources.add_widget(self._lst_priority)
        self._add_key(sources, tr("genius_api_key"), tr("genius_api_key_placeholder"), cfg, "genius_api_key")

        local = SectionCard(tr("section_local"))
        toggle = ToggleSwitch(cfg.use_local_folder)
        toggle.toggled.connect(lambda enabled: setattr(cfg, "use_local_folder", enabled))
        local.add_row(tr("use_local_folder"), toggle)
        self._edit_folder = QLineEdit(cfg.local_folder)
        self._edit_folder.setPlaceholderText(tr("folder_path_placeholder"))
        self._edit_folder.textChanged.connect(lambda path: setattr(cfg, "local_folder", path))
        btn_browse = QPushButton(tr("browse"))
        btn_browse.clicked.connect(self._browse_folder)
        folder = QWidget()
        folder_layout = QHBoxLayout(folder)
        folder_layout.setContentsMargins(0, 0, 0, 0)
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
        edit.textChanged.connect(lambda key: setattr(target, name, key.strip()))
        card.add_row(label, edit)
        return edit

    def _on_priority_reordered(self):
        self._cfg.lyrics.source_priority = [
            self._lst_priority.item(i).data(Qt.UserRole) for i in range(self._lst_priority.count())]

    def _browse_folder(self):
        path = QFileDialog.getExistingDirectory(self, tr("use_local_folder"))
        if path:
            self._edit_folder.setText(path)

    def _on_default_offset_changed(self, offset_ms: int):
        if self._ctrl:
            self._ctrl.set_default_offset(offset_ms)
        else:
            self._cfg.lyrics.default_offset_ms = offset_ms

    # ── 번역 ─────────────────────────────────────────────────────────────

    def _build_translation(self) -> list[SectionCard]:
        """먼저 쓸 번역 서비스와 서비스별 API 키 (자동 전환에 쓰이므로 모두 표시)"""
        cfg = self._cfg.translation
        card = SectionCard(tr("translation_service"))
        combo = QComboBox()
        combo.setFixedWidth(_FIELD_WIDTH)
        for provider in _KEY_TRANSLATORS:
            combo.addItem(provider_name(provider), provider)
        combo.setCurrentIndex(max(0, combo.findData(cfg.provider)))

        def _on_provider_changed(_index: int):
            cfg.provider = combo.currentData()
            self._refresh_translation()

        combo.currentIndexChanged.connect(_on_provider_changed)
        card.add_row(tr("translation_first"), combo)
        for provider in _KEY_TRANSLATORS:
            name = provider_name(provider)
            self._add_key(card, f"{name} API Key", tr("translation_key_placeholder", name=name), cfg,
                          f"{provider}_api_key").editingFinished.connect(self._refresh_translation)
        self._add_hint(card, tr("translation_fallback_hint"))
        return [card]

    def _refresh_translation(self):
        """번역 설정 변경을 저장하고 현재 곡에 반영"""
        save_config(self._cfg)
        if self._ctrl:
            self._ctrl.refresh_translation()

    # ── 단축키 ───────────────────────────────────────────────────────────

    def _build_hotkeys(self) -> list[SectionCard]:
        card = HotkeyCard(self._cfg.hotkeys)
        if self._ctrl:
            card.changed.connect(self._ctrl.set_hotkey)
            card.capturing_changed.connect(self._ctrl.pause_hotkeys)
        return [card]

    def _save(self):
        save_config(self._cfg)
        self.saved.emit()
