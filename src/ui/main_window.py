"""메인 관리 창.

언어 변경 시 I18n.language_changed 시그널을 수신해 _retranslate()를 호출한다.
설정 페이지처럼 위젯이 많은 경우 재빌드 방식, 단순 레이블은 ref 추적 방식으로 처리.
"""
from PySide6.QtCore import QEvent, Qt, QSize, QTimer
from PySide6.QtGui import QGuiApplication, QIcon, QPixmap, QColor
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QHBoxLayout, QVBoxLayout,
    QPushButton, QLabel, QStackedWidget, QScrollArea,
    QFrame, QSizePolicy, QSpinBox, QLineEdit, QCheckBox,
    QComboBox, QListWidget, QListWidgetItem, QFileDialog,
)

from src.config import AppConfig, ThemeConfig, save_config
from src.i18n import tr, I18n
from src.media.base import TrackInfo
from src.media.service_filter import SERVICES
from src.ui.theme import (
    APP_STYLESHEET, BG_DARK, BG_CARD, BG_SIDEBAR,
    ACCENT, ACCENT_BLUE, TEXT_PRIMARY, TEXT_SECONDARY, BORDER,
)
from src.ui.widgets import ToggleSwitch, SectionCard, AlbumArtLabel, ignore_wheel
from src.ui.hotkey_card import HotkeyCard
from src.ui.help_page import HelpPage
from src.ui.library import LibraryPage
from src.ui.lyrics_view import LyricsStyle, LyricsView, motion_of
from src.ui.overlay import MIN_W, MIN_H
from src.ui.theme_page import ThemePage

# 오버레이 크기 입력칸의 상한. 드래그로 키운 크기가 잘리지 않도록 모니터보다 넉넉하게 둠
_MAX_OVERLAY_SIZE = 9999

_LYRICS_FONT_SIZE = 16   # Now Playing 화면의 가사 크기 (pt)

_LANG_CODES = ["ko", "en", "ja"]
_LANG_NAMES = ["한국어", "English", "日本語"]

# API 키를 넣어 쓰는 번역 서비스 (lyrics.translators.PROVIDERS의 키)
_KEY_TRANSLATORS = ("deepl", "claude")
_PROVIDER_NAMES = {"deepl": "DeepL", "claude": "Claude", "google": "Google"}


def provider_name(provider: str) -> str:
    """번역 서비스의 표시 이름"""
    return _PROVIDER_NAMES.get(provider, provider)


_NAV_IDS = ["now_playing", "library", "settings", "themes", "help"]
_NAV_ICONS = ["♫", "☰", "⚙", "◉", "?"]


class MainWindow(QMainWindow):
    def __init__(self, config: AppConfig, controller=None, parent=None):
        super().__init__(parent)
        self._cfg = config
        self._ctrl = controller
        self._nav_btns: dict[str, QPushButton] = {}
        self._pages: dict[str, QWidget] = {}

        # 간단한 ref 추적 (재빌드 없이 setText로 처리되는 위젯)
        self._lbl_title: QLabel | None = None
        self._lbl_artist: QLabel | None = None
        self._lbl_status: QLabel | None = None

        # 언어를 바꿔 페이지를 다시 만들어도 표시 중인 가사가 남도록 한 번만 만듦
        self.lyrics_view = LyricsView()
        self.lyrics_view.show_message("♫")
        self.apply_overlay_style()

        self._page_library: LibraryPage | None = None

        # 허용 서비스 체크박스 / 유튜브 뮤직 구분 실패 표시 (재빌드 후에도 상태 유지)
        self._chk_services: dict[str, QCheckBox] = {}
        self._lbl_service_warning: QLabel | None = None
        self._service_warning = False

        # 단축키/드래그 → UI 동기화 대상 위젯 (페이지 재빌드 시 재할당)
        self._toggle_click_through: ToggleSwitch | None = None
        self._toggle_overlay_visible: ToggleSwitch | None = None
        self._spn_font_size: QSpinBox | None = None
        self._spn_overlay_w: QSpinBox | None = None
        self._spn_overlay_h: QSpinBox | None = None
        self._spn_opacity: QSpinBox | None = None
        self._cmb_monitor: QComboBox | None = None

        self.setWindowTitle(tr("app_title"))
        self.setMinimumSize(760, 520)
        self.resize(820, 560)
        self.setStyleSheet(APP_STYLESHEET)

        self._build_ui()
        self._switch_page("settings")

        # 언어 변경 시그널 연결
        I18n.instance().language_changed.connect(self._retranslate)
        # 모니터를 연결하거나 뺐을 때 목록 갱신
        app = QGuiApplication.instance()
        app.screenAdded.connect(self._refresh_monitors)
        app.screenRemoved.connect(self._refresh_monitors)

    # ------------------------------------------------------------------
    # UI 구성
    # ------------------------------------------------------------------

    def _build_ui(self):
        root = QWidget()
        self.setCentralWidget(root)
        root_layout = QHBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        root_layout.addWidget(self._build_sidebar())

        content_frame = QWidget()
        # 이름으로 한정하지 않으면 안쪽 버튼·카드의 테마 배경까지 덮어씀
        content_frame.setObjectName("contentFrame")
        content_frame.setStyleSheet(f"#contentFrame {{ background-color: {BG_DARK}; }}")
        content_layout = QVBoxLayout(content_frame)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)

        content_layout.addWidget(self._build_now_playing_panel())

        self._stack = QStackedWidget()
        self._rebuild_pages()
        content_layout.addWidget(self._stack, 1)

        root_layout.addWidget(content_frame, 1)

    def _build_sidebar(self) -> QWidget:
        sidebar = QWidget()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(56)
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(0, 8, 0, 8)
        layout.setSpacing(0)

        for page_id, icon in zip(_NAV_IDS, _NAV_ICONS):
            btn = QPushButton(icon)
            btn.setObjectName("sidebarBtn")
            btn.setToolTip(tr(f"nav_{page_id}"))
            btn.setFixedSize(56, 52)
            btn.clicked.connect(lambda _, pid=page_id: self._switch_page(pid))
            layout.addWidget(btn)
            self._nav_btns[page_id] = btn

        layout.addStretch()
        return sidebar

    def _build_now_playing_panel(self) -> QWidget:
        """상단 Now Playing 패널 — 트랙 정보 항상 표시"""
        panel = QWidget()
        # 이름으로 한정하지 않으면 안쪽 글자마다 밑줄이 그어짐
        panel.setObjectName("nowPlayingPanel")
        panel.setStyleSheet(
            f"#nowPlayingPanel {{ background-color: {BG_CARD}; border-bottom: 1px solid {BORDER}; }}"
        )
        panel.setFixedHeight(90)
        hl = QHBoxLayout(panel)
        hl.setContentsMargins(20, 12, 20, 12)
        hl.setSpacing(14)

        self._album_art = AlbumArtLabel(size=64)
        hl.addWidget(self._album_art)

        info = QWidget()
        vl = QVBoxLayout(info)
        vl.setContentsMargins(0, 0, 0, 0)
        vl.setSpacing(3)

        self._lbl_title = QLabel(tr("no_track"))
        self._lbl_title.setStyleSheet(
            f"color: {TEXT_PRIMARY}; font-size: 14px; font-weight: bold;"
        )
        self._lbl_artist = QLabel("")
        self._lbl_artist.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 12px;")
        self._lbl_status = QLabel(tr("status_detecting"))
        self._lbl_status.setStyleSheet(f"color: {ACCENT}; font-size: 11px;")

        vl.addWidget(self._lbl_title)
        vl.addWidget(self._lbl_artist)
        vl.addWidget(self._lbl_status)
        hl.addWidget(info, 1)

        # 재생 중인 곡의 번역을 새로 받는 버튼 (곡이 있을 때만 표시)
        self._btn_retranslate = QPushButton(tr("retranslate"))
        self._btn_retranslate.clicked.connect(self._on_retranslate_clicked)
        self._btn_retranslate.hide()
        hl.addWidget(self._btn_retranslate)

        # 재생 중인 곡의 가사가 틀렸을 때 직접 고르는 버튼 (곡이 있을 때만 표시)
        self._btn_pick = QPushButton(tr("picker_open"))
        self._btn_pick.clicked.connect(self._on_pick_clicked)
        self._btn_pick.hide()
        hl.addWidget(self._btn_pick)

        # "no_track" 상태인지 추적 (재번역 시 덮어쓰기 방지)
        self._has_track = False

        return panel

    def _rebuild_pages(self):
        """페이지 스택 전체 재구성 (언어 변경 시 호출)"""
        # 기존 위젯 제거
        while self._stack.count():
            w = self._stack.widget(0)
            self._stack.removeWidget(w)
            w.deleteLater()

        lib_page = LibraryPage(controller=self._ctrl)
        self._page_library = lib_page

        self._pages = {
            "now_playing": self._build_page_now_playing(),
            "library":     lib_page,
            "settings":    self._build_page_settings(),
            "themes":      self._build_page_themes(),
            "help":        self._build_page_help(),
        }
        for page in self._pages.values():
            self._stack.addWidget(page)

    # ------------------------------------------------------------------
    # 페이지 빌더
    # ------------------------------------------------------------------

    def _build_page_now_playing(self) -> QWidget:
        """재생 중인 곡의 전체 가사 (발음·번역 포함)"""
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 12, 24, 12)
        layout.addWidget(self.lyrics_view)
        return page

    def _build_page_settings(self) -> QWidget:
        """설정 페이지 — 언어에 맞는 텍스트로 빌드"""
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet(f"background-color: {BG_DARK};")

        container = QWidget()
        container.setStyleSheet(f"background-color: {BG_DARK};")
        columns = QHBoxLayout(container)
        columns.setContentsMargins(20, 20, 20, 20)
        columns.setSpacing(14)
        left, right = self._add_card_column(columns), self._add_card_column(columns)

        # ── 왼쪽 칼럼 ──────────────────────────────────────────────────

        # General & System
        card_gen = SectionCard(tr("section_general"))
        self._chk_startup = QCheckBox(tr("launch_on_startup"))
        self._chk_startup.setChecked(self._cfg.launch_on_startup)
        self._chk_startup.toggled.connect(self._on_startup_toggled)
        card_gen.add_widget(self._chk_startup)

        self._chk_tray = QCheckBox(tr("minimize_to_tray"))
        self._chk_tray.setChecked(self._cfg.minimize_to_tray)
        self._chk_tray.toggled.connect(lambda v: setattr(self._cfg, "minimize_to_tray", v))
        card_gen.add_widget(self._chk_tray)

        btn_log = QPushButton(tr("open_log"))
        if self._ctrl:
            btn_log.clicked.connect(self._ctrl.open_log)
        card_gen.add_widget(btn_log)

        lang_row = QWidget()
        lang_hl = QHBoxLayout(lang_row)
        lang_hl.setContentsMargins(0, 0, 0, 0)
        lang_hl.addWidget(QLabel(tr("language_label")))
        lang_hl.addStretch()
        self._cmb_lang = QComboBox()
        self._cmb_lang.addItems(_LANG_NAMES)
        lang_idx = _LANG_CODES.index(self._cfg.language) if self._cfg.language in _LANG_CODES else 0
        self._cmb_lang.setCurrentIndex(lang_idx)
        self._cmb_lang.currentIndexChanged.connect(self._on_lang_changed)
        lang_hl.addWidget(self._cmb_lang)
        card_gen.add_widget(lang_row)
        left.addWidget(card_gen)

        # Player & API Integration
        card_player = SectionCard(tr("section_player"))
        self._add_service_rows(card_player)

        genius_row = QWidget()
        genius_hl = QHBoxLayout(genius_row)
        genius_hl.setContentsMargins(0, 0, 0, 0)
        genius_hl.addWidget(QLabel(tr("genius_api_key")))
        self._edit_genius = QLineEdit(self._cfg.lyrics.genius_api_key)
        self._edit_genius.setPlaceholderText(tr("genius_api_key_placeholder"))
        self._edit_genius.setEchoMode(QLineEdit.Password)
        self._edit_genius.textChanged.connect(
            lambda v: setattr(self._cfg.lyrics, "genius_api_key", v)
        )
        genius_hl.addWidget(self._edit_genius)
        card_player.add_widget(genius_row)
        self._add_translation_rows(card_player)
        left.addWidget(card_player)

        # Advanced Overlay Options
        card_overlay = SectionCard(tr("section_overlay"))

        self._toggle_click_through = ToggleSwitch(self._cfg.overlay.click_through)
        self._toggle_click_through.toggled.connect(self._on_click_through_toggled)
        card_overlay.add_row(tr("click_through_mode"), self._toggle_click_through)

        init_visible = self._ctrl.is_overlay_visible() if self._ctrl else True
        self._toggle_overlay_visible = ToggleSwitch(init_visible)
        self._toggle_overlay_visible.toggled.connect(self._on_overlay_visible_toggled)
        card_overlay.add_row(tr("show_overlay"), self._toggle_overlay_visible)

        monitor_row = QWidget()
        mon_hl = QHBoxLayout(monitor_row)
        mon_hl.setContentsMargins(0, 0, 0, 0)
        mon_hl.addWidget(QLabel(tr("target_monitor")))
        mon_hl.addStretch()
        self._cmb_monitor = QComboBox()
        self._cmb_monitor.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self._cmb_monitor.activated.connect(self._on_monitor_selected)
        mon_hl.addWidget(self._cmb_monitor)
        self._refresh_monitors()
        card_overlay.add_widget(monitor_row)

        # 너비
        self._spn_overlay_w = QSpinBox()
        self._spn_overlay_w.setRange(MIN_W, _MAX_OVERLAY_SIZE)
        self._spn_overlay_w.setSingleStep(20)
        self._spn_overlay_w.setValue(self._cfg.overlay.width)
        self._spn_overlay_w.valueChanged.connect(self._on_overlay_size_changed)
        card_overlay.add_row(tr("overlay_width"), self._spn_overlay_w)

        # 높이
        self._spn_overlay_h = QSpinBox()
        self._spn_overlay_h.setRange(MIN_H, _MAX_OVERLAY_SIZE)
        self._spn_overlay_h.setSingleStep(10)
        self._spn_overlay_h.setValue(self._cfg.overlay.height)
        self._spn_overlay_h.valueChanged.connect(self._on_overlay_size_changed)
        card_overlay.add_row(tr("overlay_height"), self._spn_overlay_h)

        # 폰트 크기
        self._spn_font_size = QSpinBox()
        self._spn_font_size.setRange(10, 48)
        self._spn_font_size.setValue(self._cfg.overlay.font_size)
        self._spn_font_size.valueChanged.connect(self._on_font_size_changed)
        card_overlay.add_row(tr("font_size"), self._spn_font_size)

        # 투명도
        self._spn_opacity = QSpinBox()
        self._spn_opacity.setRange(10, 100)
        self._spn_opacity.setSuffix(" %")
        self._spn_opacity.setValue(int(self._cfg.overlay.opacity * 100))
        self._spn_opacity.valueChanged.connect(self._on_opacity_changed)
        card_overlay.add_row(tr("overlay_opacity"), self._spn_opacity)

        left.addWidget(card_overlay)
        left.addStretch()

        # ── 오른쪽 칼럼 ────────────────────────────────────────────────

        # Lyrics & Directory
        card_lyrics = SectionCard(tr("section_lyrics"))

        local_row = QWidget()
        local_hl = QHBoxLayout(local_row)
        local_hl.setContentsMargins(0, 0, 0, 0)
        local_hl.addWidget(QLabel(tr("use_local_folder")))
        local_hl.addStretch()
        tog_local = ToggleSwitch(self._cfg.lyrics.use_local_folder)
        tog_local.toggled.connect(
            lambda v: setattr(self._cfg.lyrics, "use_local_folder", v)
        )
        local_hl.addWidget(tog_local)
        card_lyrics.add_widget(local_row)

        folder_row = QWidget()
        folder_hl = QHBoxLayout(folder_row)
        folder_hl.setContentsMargins(0, 0, 0, 0)
        self._edit_folder = QLineEdit(self._cfg.lyrics.local_folder)
        self._edit_folder.setPlaceholderText(tr("folder_path_placeholder"))
        self._edit_folder.textChanged.connect(
            lambda v: setattr(self._cfg.lyrics, "local_folder", v)
        )
        btn_browse = QPushButton(tr("browse"))
        btn_browse.clicked.connect(self._browse_folder)
        folder_hl.addWidget(self._edit_folder, 1)
        folder_hl.addWidget(btn_browse)
        card_lyrics.add_widget(folder_row)

        card_lyrics.add_widget(QLabel(tr("source_priority_label")))

        self._lst_priority = QListWidget()
        self._lst_priority.setMaximumHeight(110)
        self._lst_priority.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)   # 남는 높이를 차지하지 않게
        self._lst_priority.setDragDropMode(QListWidget.InternalMove)
        for src in self._cfg.lyrics.source_priority:
            item = QListWidgetItem(tr(f"source_{src}"))
            item.setData(Qt.UserRole, src)   # 소스 키 보존
            self._lst_priority.addItem(item)
        self._lst_priority.model().rowsMoved.connect(self._on_priority_reordered)
        card_lyrics.add_widget(self._lst_priority)

        offset_row = QWidget()
        off_hl = QHBoxLayout(offset_row)
        off_hl.setContentsMargins(0, 0, 0, 0)
        off_hl.addWidget(QLabel(tr("default_sync_offset")))
        off_hl.addStretch()
        self._spn_offset = QSpinBox()
        self._spn_offset.setRange(-5000, 5000)
        self._spn_offset.setSingleStep(50)
        self._spn_offset.setValue(self._cfg.lyrics.default_offset_ms)
        self._spn_offset.valueChanged.connect(self._on_default_offset_changed)
        off_hl.addWidget(self._spn_offset)
        card_lyrics.add_widget(offset_row)
        right.addWidget(card_lyrics)

        # Global Hotkeys
        card_hk = HotkeyCard(self._cfg.hotkeys)
        if self._ctrl:
            card_hk.changed.connect(self._ctrl.set_hotkey)
            card_hk.capturing_changed.connect(self._ctrl.pause_hotkeys)
        right.addWidget(card_hk)
        right.addStretch()

        scroll.setWidget(container)

        # 저장 버튼 — 스크롤 위치와 관계없이 항상 보이도록 스크롤 영역 밖에 배치
        btn_save = QPushButton(tr("save"))
        btn_save.setObjectName("primaryBtn")
        btn_save.setFixedWidth(100)
        btn_save.clicked.connect(self._save_settings)
        btn_row = QWidget()
        btn_hl = QHBoxLayout(btn_row)
        btn_hl.setContentsMargins(20, 10, 20, 10)
        btn_hl.addStretch()
        btn_hl.addWidget(btn_save)

        page = QWidget()
        page_vl = QVBoxLayout(page)
        page_vl.setContentsMargins(0, 0, 0, 0)
        page_vl.setSpacing(0)
        page_vl.addWidget(scroll, 1)
        page_vl.addWidget(btn_row)
        ignore_wheel(page)
        return page

    @staticmethod
    def _add_card_column(columns: QHBoxLayout) -> QVBoxLayout:
        """카드를 위에서부터 쌓는 칼럼 추가. 칼럼끼리 높이를 맞추지 않아 카드 사이가 벌어지지 않음"""
        column = QVBoxLayout()
        column.setSpacing(14)
        columns.addLayout(column, 1)
        return column

    def _add_service_rows(self, card: SectionCard):
        """허용 서비스 체크박스 + 구분 실패 경고"""
        card.add_widget(QLabel(tr("allowed_services_label")))
        self._chk_services = {}
        for service in SERVICES:
            chk = QCheckBox(tr(f"service_{service}"))
            chk.setChecked(service in self._cfg.allowed_services)
            chk.toggled.connect(self._on_services_changed)
            card.add_widget(chk)
            self._chk_services[service] = chk

        self._lbl_service_warning = QLabel(tr("service_unknown_notice"))
        self._lbl_service_warning.setWordWrap(True)
        self._lbl_service_warning.setStyleSheet("color: #f0b429; font-size: 11px;")
        card.add_widget(self._lbl_service_warning)
        self._lbl_service_warning.setVisible(self._service_warning)

    def _add_translation_rows(self, card: SectionCard):
        """먼저 쓸 번역 서비스 선택 + 서비스별 API 키 (자동 전환에 쓰이므로 모두 표시)"""
        cfg = self._cfg.translation
        combo = QComboBox()
        for provider in _KEY_TRANSLATORS:
            combo.addItem(provider_name(provider), provider)
        combo.setCurrentIndex(max(0, combo.findData(cfg.provider)))
        card.add_row(tr("translation_service"), combo)

        for provider in _KEY_TRANSLATORS:
            name = provider_name(provider)
            field = f"{provider}_api_key"
            edit = QLineEdit(getattr(cfg, field))
            edit.setPlaceholderText(tr("translation_key_placeholder", name=name))
            edit.setEchoMode(QLineEdit.Password)
            edit.textChanged.connect(lambda v, f=field: setattr(cfg, f, v.strip()))
            edit.editingFinished.connect(self._refresh_translation)
            row = QWidget()
            hl = QHBoxLayout(row)
            hl.setContentsMargins(0, 0, 0, 0)
            hl.addWidget(QLabel(f"{name} API Key"))
            hl.addWidget(edit)
            card.add_widget(row)

        hint = QLabel(tr("translation_fallback_hint"))
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 11px;")
        card.add_widget(hint)

        def _on_provider_changed(_index: int):
            cfg.provider = combo.currentData()
            self._refresh_translation()

        combo.currentIndexChanged.connect(_on_provider_changed)

    def _refresh_translation(self):
        """번역 설정 변경을 저장하고 현재 곡에 반영"""
        save_config(self._cfg)
        if self._ctrl:
            self._ctrl.refresh_translation()

    def _build_page_themes(self) -> ThemePage:
        """테마 페이지 — 모양을 바꾸면 오버레이에 바로 적용"""
        page = ThemePage(self._cfg.overlay)
        if self._ctrl:
            page.changed.connect(self._ctrl.apply_overlay_style)
        return page

    def _build_page_help(self) -> HelpPage:
        """도움말 페이지"""
        page = HelpPage(self._cfg.hotkeys)
        if self._ctrl:
            page.open_log.connect(self._ctrl.open_log)
        return page

    # ------------------------------------------------------------------
    # 언어 전환 — 재번역
    # ------------------------------------------------------------------

    def _retranslate(self):
        """I18n.language_changed 시 호출 — UI 텍스트 전면 갱신"""
        self.setWindowTitle(tr("app_title"))

        # 사이드바 툴팁
        for page_id, btn in self._nav_btns.items():
            btn.setToolTip(tr(f"nav_{page_id}"))
        self._btn_pick.setText(tr("picker_open"))
        self._btn_retranslate.setText(tr("retranslate"))

        # Now Playing 패널 (트랙 없을 때만 no_track 표시)
        if not self._has_track:
            self._lbl_title.setText(tr("no_track"))
            self._lbl_status.setText(tr("status_detecting"))

        # 페이지 스택 재빌드 (현재 페이지 기억 후 복원)
        current_id = self._current_page_id()
        self._rebuild_pages()
        self._switch_page(current_id)

    def _current_page_id(self) -> str:
        """현재 표시 중인 페이지 ID 반환"""
        current_widget = self._stack.currentWidget()
        for pid, page in self._pages.items():
            if page == current_widget:
                return pid
        return "settings"

    # ------------------------------------------------------------------
    # 네비게이션
    # ------------------------------------------------------------------

    def _switch_page(self, page_id: str):
        for pid, btn in self._nav_btns.items():
            btn.setProperty("active", str(pid == page_id).lower())
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        page = self._pages.get(page_id)
        if page:
            self._stack.setCurrentWidget(page)
        if page_id == "library" and self._page_library:
            self._page_library.refresh()
        elif page_id == "help":
            page.refresh()

    # ------------------------------------------------------------------
    # 이벤트 핸들러
    # ------------------------------------------------------------------

    def _on_pick_clicked(self):
        """재생 중인 곡의 가사 고르기 창 열기"""
        if self._ctrl:
            self._ctrl.open_lyrics_picker()

    def _on_retranslate_clicked(self):
        """재생 중인 곡을 다시 번역"""
        if self._ctrl:
            self._ctrl.retranslate_current()

    def _on_startup_toggled(self, enabled: bool):
        self._cfg.launch_on_startup = enabled
        from src.config import set_startup_registry
        set_startup_registry(enabled)

    def _on_lang_changed(self, idx: int):
        """드롭다운 변경 시 I18n 언어 전환 (→ language_changed → _retranslate)"""
        lang = _LANG_CODES[idx] if idx < len(_LANG_CODES) else "ko"
        self._cfg.language = lang
        I18n.instance().set_language(lang)

    def _on_click_through_toggled(self, enabled: bool):
        """설정 토글 → 컨트롤러의 set_click_through로 (toggle이 아님 — 상태 역전 방지)"""
        if self._ctrl:
            self._ctrl.set_click_through(enabled)
        else:
            self._cfg.overlay.click_through = enabled

    def _on_services_changed(self, _checked: bool):
        """허용 서비스 체크박스 → 즉시 반영"""
        services = [s for s, chk in self._chk_services.items() if chk.isChecked()]
        if self._ctrl:
            self._ctrl.set_allowed_services(services)
        else:
            self._cfg.allowed_services = services

    def _on_overlay_visible_toggled(self, enabled: bool):
        """설정 토글 → 오버레이 표시 on/off 즉시 반영"""
        if self._ctrl:
            self._ctrl.set_overlay_visible(enabled)

    def _on_default_offset_changed(self, offset_ms: int):
        """기본 싱크 오프셋 변경 → 컨트롤러에 전달"""
        if self._ctrl:
            self._ctrl.set_default_offset(offset_ms)
        else:
            self._cfg.lyrics.default_offset_ms = offset_ms

    def _refresh_monitors(self, *_):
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
        """오버레이를 고른 모니터로 이동"""
        if self._ctrl:
            self._ctrl.move_overlay_to_screen(index)

    def _on_overlay_size_changed(self):
        w = self._spn_overlay_w.value()
        h = self._spn_overlay_h.value()
        self._cfg.overlay.width = w
        self._cfg.overlay.height = h
        if self._ctrl:
            self._ctrl.set_overlay_size(w, h)

    def _on_font_size_changed(self, size: int):
        if self._ctrl:
            self._ctrl.set_font_size(size)
        else:
            self._cfg.overlay.font_size = size

    def _on_opacity_changed(self, value: int):
        opacity = value / 100.0
        self._cfg.overlay.opacity = opacity
        if self._ctrl:
            self._ctrl.set_overlay_opacity(opacity)

    def _on_priority_reordered(self):
        new_order = []
        for i in range(self._lst_priority.count()):
            src_key = self._lst_priority.item(i).data(Qt.UserRole)
            new_order.append(src_key)
        self._cfg.lyrics.source_priority = new_order

    def _browse_folder(self):
        path = QFileDialog.getExistingDirectory(self, tr("use_local_folder"))
        if path:
            self._edit_folder.setText(path)

    def _save_settings(self):
        save_config(self._cfg)
        self._lbl_status.setText(tr("status_saved"))

    # ------------------------------------------------------------------
    # 공개 API
    # ------------------------------------------------------------------

    def sync_state(self):
        """단축키/드래그 조작 후 설정 UI를 현재 config 상태로 동기화.

        blockSignals로 피드백 루프(위젯 → 컨트롤러 → 위젯) 차단.
        """
        def _sync(widget, value):
            if widget is None:
                return
            widget.blockSignals(True)
            if hasattr(widget, "set_checked"):
                widget.set_checked(value)
            elif hasattr(widget, "setValue"):
                widget.setValue(value)
            widget.blockSignals(False)

        _sync(self._toggle_click_through, self._cfg.overlay.click_through)
        _sync(self._toggle_overlay_visible,
              self._ctrl.is_overlay_visible() if self._ctrl else True)
        _sync(self._spn_font_size, self._cfg.overlay.font_size)
        _sync(self._spn_overlay_w, self._cfg.overlay.width)
        _sync(self._spn_overlay_h, self._cfg.overlay.height)
        _sync(self._spn_opacity, int(self._cfg.overlay.opacity * 100))
        if self._ctrl:
            self._cmb_monitor.setCurrentIndex(self._ctrl.overlay_screen())

    def changeEvent(self, event):
        """"트레이로 최소화"를 켰으면 최소화할 때 작업 표시줄에도 남기지 않음"""
        super().changeEvent(event)
        if (event.type() == QEvent.WindowStateChange and self.isMinimized()
                and self._cfg.minimize_to_tray):
            QTimer.singleShot(0, self.hide)   # 상태가 바뀌는 도중에 숨기지 않음

    def show_restored(self):
        """최소화된 상태였으면 원래 크기로 되돌려 표시"""
        self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
        self.show()

    def update_now_playing(self, track: TrackInfo):
        self._has_track = True
        self._btn_pick.show()
        self._btn_retranslate.show()
        self._lbl_title.setText(track.title)
        self._lbl_artist.setText(track.artist)
        self._lbl_status.setText(tr("status_fetching"))
        # 그림은 나중에 따로 도착하며, 없는 곡도 있으므로 이전 곡의 그림을 지움
        self._album_art.clear_image()
        self.lyrics_view.show_message("♫")
        if self._page_library:
            self._page_library.set_current_track_id(track.track_id())

    def clear_now_playing(self, status: str):
        """표시할 곡이 없을 때 상단 패널을 비우고 사유 표시"""
        self._has_track = False
        self._btn_pick.hide()
        self._btn_retranslate.hide()
        self._lbl_title.setText(tr("no_track"))
        self._lbl_artist.setText("")
        self._lbl_status.setText(status)
        self._album_art.clear_image()
        self.lyrics_view.show_message("♫")
        if self._page_library:
            self._page_library.set_current_track_id(None)

    def set_service_warning(self, visible: bool):
        """유튜브 뮤직 구분 실패 경고 표시/숨김"""
        self._service_warning = visible
        if self._lbl_service_warning:
            self._lbl_service_warning.setVisible(visible)

    def set_status(self, msg: str):
        self._lbl_status.setText(msg)

    def refresh_library(self, message: str):
        """저장된 가사가 바뀌었을 때 목록을 갱신하고 결과를 안내"""
        self._page_library.show_message(message)
        if self._current_page_id() == "library":
            self._page_library.refresh()

    def set_thumbnail(self, data: bytes):
        self._album_art.set_image(data)

    def apply_overlay_style(self):
        """오버레이의 줄 전환 애니메이션 설정을 Now Playing 화면에도 적용 (색과 글꼴은 이 창의 것)"""
        self.lyrics_view.set_style(LyricsStyle(
            theme=ThemeConfig(), font_size=_LYRICS_FONT_SIZE, motion=motion_of(self._cfg.overlay)))

    def set_controller(self, controller):
        self._ctrl = controller
