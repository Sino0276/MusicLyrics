"""메인 관리 창.

언어 변경 시 I18n.language_changed 시그널을 수신해 _retranslate()를 호출한다.
설정 페이지처럼 위젯이 많은 경우 재빌드 방식, 단순 레이블은 ref 추적 방식으로 처리.
"""
from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QHBoxLayout, QVBoxLayout, QPushButton, QLabel, QStackedWidget,
)

from src.config import AppConfig, ThemeConfig
from src.i18n import tr, I18n
from src.media.base import TrackInfo
from src.ui import theme
from src.ui.widgets import AlbumArtLabel, set_state, text_style
from src.ui.help_page import HelpPage
from src.ui.library import LibraryPage
from src.ui.lyrics_view import LyricsStyle, LyricsView, motion_of
from src.ui.settings_page import SettingsPage
from src.ui.theme_page import ThemePage
from src.ui.undo_bar import Place, UndoBar

_LYRICS_FONT_SIZE = 16   # Now Playing 화면의 가사 크기 (pt)

_NAV_IDS = ["now_playing", "library", "settings", "themes", "help"]
_UNDO_PAGES = ("settings", "themes")   # Ctrl+Z로 설정을 되돌리는 화면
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
        self._page_library: LibraryPage | None = None
        self._page_settings: SettingsPage | None = None
        self._page_themes: ThemePage | None = None
        self._undo_shortcuts: list[QShortcut] = []
        self._service_warning = False   # 유튜브 뮤직 구분 실패 표시 (페이지를 다시 만들어도 유지)

        self.setWindowTitle(tr("app_title"))
        self.setMinimumSize(760, 520)
        self.resize(820, 620)
        self.apply_overlay_style()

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
        content_frame.setObjectName("contentFrame")
        content_layout = QVBoxLayout(content_frame)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)

        content_layout.addWidget(self._build_now_playing_panel())

        self._stack = QStackedWidget()
        self._rebuild_pages()
        content_layout.addWidget(self._stack, 1)

        # 설정과 테마 화면 아래의 되돌리기 줄. 누른 뒤 화면을 다시 만들어도 남도록 페이지 밖에 둠
        self._undo_bar = UndoBar()
        if self._ctrl:
            self._undo_bar.undo_clicked.connect(self._ctrl.undo_setting)
            for key, action in ((QKeySequence.Undo, self._ctrl.undo_setting),
                                (QKeySequence.Redo, self._ctrl.redo_setting)):
                shortcut = QShortcut(self)
                shortcut.setKeys(QKeySequence.keyBindings(key))
                shortcut.activated.connect(action)
                self._undo_shortcuts.append(shortcut)
        content_layout.addWidget(self._undo_bar)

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
        panel.setObjectName("nowPlayingPanel")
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

        self._lbl_title = text_style(QLabel(tr("no_track")), "text", 14, strong=True)
        self._lbl_artist = text_style(QLabel(""), "secondary", 12)
        self._lbl_status = text_style(QLabel(tr("status_detecting")), "accent", 11)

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
        self._page_settings = self._build_page_settings()
        self._page_themes = self._build_page_themes()

        self._pages = {
            "now_playing": self._build_page_now_playing(),
            "library":     lib_page,
            "settings":    self._page_settings,
            "themes":      self._page_themes,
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

    def _build_page_settings(self) -> SettingsPage:
        """설정 페이지. 다시 만들 때는 보고 있던 위치를 유지"""
        page = SettingsPage(self._cfg, self._ctrl)
        if self._page_settings:
            page.restore_place(self._page_settings)
        page.set_service_warning(self._service_warning)
        page.open_themes.connect(lambda: self._switch_page("themes"))
        if self._ctrl:
            page.changed.connect(self._ctrl.settings_changed)
        return page

    def _build_page_themes(self) -> ThemePage:
        """테마 페이지 — 모양을 바꾸면 오버레이에 바로 적용"""
        page = ThemePage(self._cfg.overlay)
        if self._page_themes:
            page.restore_place(self._page_themes)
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
        self._undo_bar.retranslate()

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
            set_state(btn, "active", pid == page_id)
        page = self._pages.get(page_id)
        if page:
            self._stack.setCurrentWidget(page)
        # 다른 화면에서는 보이지 않는 설정이 바뀌지 않게 하고, 검색칸의 Ctrl+Z를 그대로 쓸 수 있게 함
        undoable = page_id in _UNDO_PAGES
        self._undo_bar.setVisible(undoable)
        for shortcut in self._undo_shortcuts:
            shortcut.setEnabled(undoable)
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

    def _refresh_monitors(self, *_):
        """모니터를 연결하거나 뺐을 때 설정의 목록 갱신"""
        self._page_settings.refresh_monitors()

    # ------------------------------------------------------------------
    # 공개 API
    # ------------------------------------------------------------------

    def sync_state(self):
        """단축키/드래그 조작 후 설정 화면을 현재 상태로 동기화"""
        self._page_settings.sync_overlay()

    def set_can_undo(self, enabled: bool):
        """되돌릴 설정이 있는지 버튼에 반영"""
        self._undo_bar.set_can_undo(enabled)

    def show_undo_message(self, text: str):
        """설정 화면 아래에 결과를 잠시 표시"""
        self._undo_bar.show_message(text)

    def show_restored_setting(self, place: Place):
        """되돌린 값을 다시 읽어 표시하고, 그 항목이 있는 화면으로 이동"""
        self._stack.setFocus()   # 사라지는 입력칸 대신 다음 입력칸으로 커서가 넘어가지 않게 함
        for page_id, build in (("settings", self._build_page_settings), ("themes", self._build_page_themes)):
            old = self._pages[page_id]
            page = build()
            self._stack.addWidget(page)
            self._pages[page_id] = page
            setattr(self, f"_page_{page_id}", page)
            self._stack.removeWidget(old)
            old.deleteLater()
        page = self._pages[place.page]
        if page.category() != place.category:
            page.show_category(place.category)
        self._switch_page(place.page)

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
        self._page_settings.set_service_warning(visible)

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
        """오버레이 테마의 색을 이 창에도 적용. Now Playing 화면은 움직임과 흐린 끝도 따름 (글꼴은 이 창의 것)"""
        theme.use_theme(self._cfg.overlay.theme)
        style = theme.stylesheet()
        if style != self.styleSheet():   # 창 전체를 다시 칠하므로 색이 바뀌었을 때만
            self.setStyleSheet(style)
        colors = theme.colors()
        self.lyrics_view.set_style(LyricsStyle(
            theme=ThemeConfig(colors.accent, colors.text, colors.background, 100),
            font_size=_LYRICS_FONT_SIZE, motion=motion_of(self._cfg.overlay),
            fade=self._cfg.overlay.edge_fade))
        if self._page_themes:
            self._page_themes.refresh()

    def set_controller(self, controller):
        self._ctrl = controller
