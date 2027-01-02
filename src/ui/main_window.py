"""메인 관리 창.

언어 변경 시 I18n.language_changed 시그널을 수신해 _retranslate()를 호출한다.
설정처럼 위젯이 많은 페이지는 다시 만들고, 왼쪽 메뉴와 재생 중인 곡 화면은 문구만 바꾼다.
"""
from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import QHBoxLayout, QMainWindow, QStackedWidget, QVBoxLayout, QWidget

from src.config import AppConfig, ThemeConfig
from src.i18n import tr, I18n
from src.media.base import PlaybackControls, RepeatMode, TrackInfo
from src.media.service_filter import OTHER, YOUTUBE
from src.ui import theme
from src.ui.help_page import HelpPage
from src.ui.library import LibraryPage
from src.ui.lyrics_view import LyricsStyle, LyricsView, motion_of
from src.ui.now_playing import NowPlayingPage
from src.ui.settings_page import SettingsPage
from src.ui.sidebar import Sidebar
from src.ui.theme_page import ThemePage
from src.ui.undo_bar import Place, UndoBar
from src.ui.widgets import PAGE_MARGIN, in_column

_LYRICS_FONT_SIZE = 16   # 재생 중인 곡 화면의 가사 크기 (pt)

_NAV_IDS = ["now_playing", "library", "settings", "themes", "help"]
_FLASH_MS = 4000   # 상태 줄에 잠시 보여 주는 안내가 남아 있는 시간
_UNDO_PAGES = ("settings", "themes")   # Ctrl+Z로 설정을 되돌리는 화면


class MainWindow(QMainWindow):
    def __init__(self, config: AppConfig, controller=None, parent=None):
        super().__init__(parent)
        self._cfg = config
        self._ctrl = controller
        self._pages: dict[str, QWidget] = {}

        # 언어를 바꿔 다른 페이지를 다시 만들어도 표시 중인 곡과 가사가 남도록 한 번만 만듦
        self.lyrics_view = LyricsView()
        self._now_playing = NowPlayingPage(self.lyrics_view)
        self._track: TrackInfo | None = None   # 표시 중인 곡
        self._status = tr("status_detecting")
        self._blocked_service = ""   # 꺼 둔 서비스라 가사를 표시하지 않는 중이면 그 서비스
        self._flash_timer = QTimer(self)   # 잠시 보여 준 안내를 원래 상태로 되돌림
        self._flash_timer.setSingleShot(True)
        self._flash_timer.setInterval(_FLASH_MS)
        self._flash_timer.timeout.connect(self._end_flash)
        self._status_timer = QTimer(self)   # 가사가 보이면 상태 글을 잠시 뒤 감춤
        self._status_timer.setSingleShot(True)
        self._status_timer.setInterval(_FLASH_MS)
        self._status_timer.timeout.connect(self._hide_status)
        self._page_library: LibraryPage | None = None
        self._page_settings: SettingsPage | None = None
        self._page_themes: ThemePage | None = None
        self._undo_shortcuts: list[QShortcut] = []
        self._service_warning = False   # 유튜브 뮤직 구분 실패 표시 (페이지를 다시 만들어도 유지)
        self._key_problems: dict[str, str] = {}   # 번역 서비스 → 키의 문제

        self.setWindowTitle(tr("app_title"))
        self.setMinimumSize(784, 544)
        self.resize(960, 672)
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

        self._sidebar = Sidebar(_NAV_IDS)
        self._sidebar.page_chosen.connect(self._switch_page)
        root_layout.addWidget(self._sidebar)

        content_frame = QWidget()
        content_frame.setObjectName("contentFrame")
        content_layout = QVBoxLayout(content_frame)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)

        self._stack = QStackedWidget()
        self._stack.addWidget(self._now_playing)
        self._now_playing.btn_pick.clicked.connect(self._on_pick_clicked)
        self._now_playing.btn_retranslate.clicked.connect(self._on_retranslate_clicked)
        if self._ctrl:
            self._now_playing.btn_undo_sync.clicked.connect(self._ctrl.undo_sync)
            self._now_playing.shown.connect(self._ctrl.on_lyrics_page_shown)
            playback = self._now_playing.playback
            playback.toggle_clicked.connect(self._ctrl.toggle_playback)
            playback.previous_clicked.connect(self._ctrl.previous_track)
            playback.next_clicked.connect(self._ctrl.next_track)
            playback.repeat_clicked.connect(self._ctrl.set_repeat)
            self.lyrics_view.line_clicked.connect(self._ctrl.seek_to_line)
            self.lyrics_view.line_double_clicked.connect(self._ctrl.sync_to_line)
        self._show_track()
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
        undo_row = in_column(self._undo_bar)
        undo_row.setContentsMargins(PAGE_MARGIN, 0, PAGE_MARGIN, 0)
        content_layout.addLayout(undo_row)

        root_layout.addWidget(content_frame, 1)

    def _rebuild_pages(self):
        """재생 중인 곡 화면을 뺀 모든 페이지를 다시 만듦 (언어 변경 시 호출)"""
        for page_id, page in self._pages.items():
            if page_id != "now_playing":
                self._stack.removeWidget(page)
                page.deleteLater()

        lib_page = LibraryPage(controller=self._ctrl)
        self._page_library = lib_page
        self._page_settings = self._build_page_settings()
        self._page_themes = self._build_page_themes()

        self._pages = {
            "now_playing": self._now_playing,
            "library":     lib_page,
            "settings":    self._page_settings,
            "themes":      self._page_themes,
            "help":        self._build_page_help(),
        }
        for page_id, page in self._pages.items():
            if page_id != "now_playing":
                self._stack.addWidget(page)

    # ------------------------------------------------------------------
    # 페이지 빌더
    # ------------------------------------------------------------------

    def _build_page_settings(self) -> SettingsPage:
        """설정 페이지. 다시 만들 때는 보고 있던 위치를 유지"""
        if self._ctrl:
            self._ctrl.pause_hotkeys(False)   # 새 단축키를 기다리던 이전 페이지가 사라지면 다시 켤 곳이 없음
        page = SettingsPage(self._cfg, self._ctrl)
        if self._page_settings:
            page.restore_place(self._page_settings)
        page.set_service_warning(self._service_warning)
        page.set_key_problems(self._key_problems)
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
            page.open_welcome.connect(self._ctrl.show_welcome)
        return page

    # ------------------------------------------------------------------
    # 언어 전환 — 재번역
    # ------------------------------------------------------------------

    def _retranslate(self):
        """I18n.language_changed 시 호출 — UI 텍스트 전면 갱신"""
        self.setWindowTitle(tr("app_title"))

        self.apply_overlay_style()   # 언어에 맞는 글꼴로 바꿈
        self._sidebar.retranslate()
        self._now_playing.retranslate()
        self._undo_bar.retranslate()
        if not self._track:
            self._status = self._idle_status()
            self._show_track()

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
        self._sidebar.select(page_id)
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
        self._page_settings.sync()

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
        self.show_place(place)

    def show_place(self, place: Place):
        """설정 항목이 있는 화면으로 이동"""
        page = self._pages[place.page]
        if page.category() != place.category:
            page.show_category(place.category)
        self._switch_page(place.page)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sidebar.fit(self.width())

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
        """새 곡을 표시. 그림은 나중에 따로 도착하며, 없는 곡도 있으므로 이전 곡의 그림을 지움"""
        self._set_track(track, tr("status_fetching"))

    def clear_now_playing(self, blocked_service: str = ""):
        """표시할 곡이 없을 때 곡 정보를 비움. 꺼 둔 서비스에서 재생 중이면 이유를 표시"""
        self._blocked_service = blocked_service
        self._set_track(None, self._idle_status())

    def _idle_status(self) -> str:
        """곡이 없을 때의 안내. 유튜브와 기타는 웹 플레이어를 잘못 본 것일 수 있어 해결 방법도 표시"""
        service = self._blocked_service
        if not service:
            return tr("status_detecting")
        kind = f"_{service}" if service in (YOUTUBE, OTHER) else ""
        return tr(f"status_blocked{kind}", service=tr(f"service_{service}"))

    def show_page(self, page_id: str):
        """다른 화면으로 이동"""
        self._switch_page(page_id)

    def _set_track(self, track: TrackInfo | None, status: str):
        self._track, self._status = track, status
        self._show_track()
        for art in self._album_arts():
            art.clear_image()
        self.lyrics_view.show_message("")
        if self._page_library:
            self._page_library.set_current_track_id(track.track_id() if track else None)

    def _show_track(self):
        """곡 정보와 상태를 큰 화면과 왼쪽 아래에 표시"""
        self._flash_timer.stop()
        title = self._track.title if self._track else tr("no_track")
        artist = self._track.artist if self._track else ""
        self._now_playing.show_track(title, artist, playing=self._track is not None)
        self._show_status(self._status)
        self._status_timer.start()
        # 곡이 없을 때는 이유가 따로 있을 때만 덧붙임. 좁은 자리이므로 짧게
        blocked = "" if self._track else self._blocked_service
        reason = tr("blocked_brief", service=tr(f"service_{blocked}")) if blocked else ""
        self._sidebar.mini_player.show_text(title, artist or reason)

    def _show_status(self, text: str):
        self._status_timer.stop()
        self._now_playing.lbl_status.setText(text)
        self._now_playing.lbl_status.show()

    def _hide_status(self):
        """읽을 가사가 있으면 상태 글을 감춤. 가사가 없을 때는 검색 중이거나 표시하지 않는 이유이므로 남겨 둠"""
        self._now_playing.lbl_status.setVisible(not self.lyrics_view.has_lyrics())

    def _end_flash(self):
        """잠시 보여 준 안내를 원래 상태로 되돌림"""
        self._show_track()
        self._hide_status()

    def _album_arts(self) -> tuple:
        return self._now_playing.art, self._sidebar.mini_player.art

    def set_service_warning(self, visible: bool):
        """유튜브 뮤직 구분 실패 경고 표시/숨김"""
        self._service_warning = visible
        self._page_settings.set_service_warning(visible)

    def set_key_problems(self, problems: dict[str, str]):
        """번역 서비스의 키가 틀리거나 한도를 다 썼다는 경고"""
        self._key_problems = problems
        self._page_settings.set_key_problems(problems)

    def set_status(self, msg: str, after_flash: bool = False):
        """곡의 상태를 표시. after_flash면 잠시 보여 주는 안내(flash_status)가 끝난 뒤에 표시"""
        self._status = msg
        if not (after_flash and self._flash_timer.isActive()):
            self._show_track()

    def flash_status(self, msg: str):
        """상태 줄에 안내를 잠시 보여 준 뒤 원래 상태로 되돌림"""
        self._show_status(msg)
        self._flash_timer.start()

    def shows_lyrics(self) -> bool:
        """재생 중 화면이 보이는지. 최소화했거나 다른 화면이면 False"""
        return self._now_playing.isVisible() and not self.isMinimized()

    def shows_library(self) -> bool:
        """가사 보관함 화면이 보이는지. 최소화했거나 다른 화면이면 False"""
        return self._page_library.isVisible() and not self.isMinimized()

    def set_playing(self, playing: bool):
        """재생 버튼에 재생 중인지 표시"""
        self._now_playing.playback.set_playing(playing)

    def set_controls(self, controls: PlaybackControls):
        """플레이어가 받아 주는 조작만 누를 수 있게 함"""
        self._now_playing.playback.set_controls(controls)

    def set_repeat(self, mode: RepeatMode):
        """지금의 반복 상태"""
        self._now_playing.playback.set_repeat(mode)

    def set_can_undo_sync(self, enabled: bool):
        """줄을 눌러 맞춘 싱크를 되돌릴 수 있는지"""
        self._now_playing.btn_undo_sync.setVisible(enabled)

    def refresh_library(self, message: str):
        """저장된 가사가 바뀌었을 때 목록을 갱신하고 결과를 안내"""
        self._page_library.show_message(message)
        if self._current_page_id() == "library":
            self._page_library.refresh()

    def set_thumbnail(self, data: bytes):
        for art in self._album_arts():
            art.set_image(data)

    def apply_overlay_style(self):
        """오버레이 테마의 색을 이 창에도 적용. 재생 중인 곡 화면은 움직임과 흐린 끝도 따름 (글꼴은 이 창의 것)"""
        theme.use_theme(self._cfg.overlay.theme)
        style = theme.stylesheet()
        if style != self.styleSheet():   # 창 전체를 다시 칠하므로 색이 바뀌었을 때만
            self.setStyleSheet(style)
            theme.paint_title_bar(self)
        colors = theme.colors()
        self.lyrics_view.set_style(LyricsStyle(
            theme=ThemeConfig(colors.accent, colors.text, colors.background, 100),
            font_size=_LYRICS_FONT_SIZE, motion=motion_of(self._cfg.overlay),
            fade=self._cfg.overlay.edge_fade, deep_fade=True, emphasis=self._cfg.overlay.emphasis))
        if self._page_themes:
            self._page_themes.refresh()

    def set_controller(self, controller):
        self._ctrl = controller
