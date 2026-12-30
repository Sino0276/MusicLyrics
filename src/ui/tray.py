"""시스템 트레이 — 언어 변경 시 메뉴 텍스트 재빌드"""
from functools import partial

from PySide6.QtWidgets import QSystemTrayIcon, QMenu
from PySide6.QtGui import QIcon, QPixmap, QColor, QPainter

from src.config import HotkeyConfig, OverlayConfig
from src.i18n import tr, I18n
from src.ui import looks
from src.ui.hotkeys import display_name


def _make_icon(color: str = "#00e676") -> QIcon:
    """단색 원형 트레이 아이콘 생성"""
    px = QPixmap(32, 32)
    px.fill(QColor(0, 0, 0, 0))
    p = QPainter(px)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor(color))
    p.setPen(QColor(0, 0, 0, 0))
    p.drawEllipse(4, 4, 24, 24)
    p.end()
    return QIcon(px)


class SystemTray(QSystemTrayIcon):
    def __init__(self, controller, hotkeys: HotkeyConfig, overlay: OverlayConfig, parent=None):
        super().__init__(_make_icon(), parent)
        self._overlay_cfg = overlay
        self._ctrl = controller
        self._hotkeys = hotkeys
        self.setToolTip(tr("app_name"))
        self.rebuild_menu()
        self.activated.connect(self._on_activated)

        # 언어 변경 시 메뉴 재빌드
        I18n.instance().language_changed.connect(self.rebuild_menu)

    def rebuild_menu(self):
        """트레이 컨텍스트 메뉴 생성 (언어나 단축키 변경 시 재호출)"""
        menu = QMenu()

        act_show = menu.addAction(tr("tray_toggle_overlay"))
        act_show.triggered.connect(self._ctrl.toggle_overlay)

        act_ct = menu.addAction(tr("tray_click_through"))
        act_ct.triggered.connect(self._ctrl.toggle_click_through)

        self._theme_menu = menu.addMenu(tr("tray_theme"))
        self._fill_themes()
        menu.aboutToShow.connect(self._fill_themes)

        menu.addSeparator()

        # 재생 중인 곡이 있을 때만 사용할 수 있는 항목. 탭 뒤의 글자는 오른쪽에 단축키로 표시됨
        act_choose = menu.addAction(
            f"{tr('picker_open')}\t{display_name(self._hotkeys.choose_lyrics)}")
        act_choose.triggered.connect(lambda: self._ctrl.choose_current_lyrics())
        act_refetch = menu.addAction(tr("tray_refetch"))
        act_refetch.triggered.connect(lambda: self._ctrl.refetch_current())
        act_retranslate = menu.addAction(tr("retranslate"))
        act_retranslate.triggered.connect(lambda: self._ctrl.retranslate_current())
        self._track_actions = [act_choose, act_refetch, act_retranslate]
        menu.aboutToShow.connect(self._update_track_actions)

        menu.addSeparator()

        act_settings = menu.addAction(tr("tray_open_settings"))
        act_settings.triggered.connect(self._ctrl.show_main_window)

        menu.addSeparator()

        act_quit = menu.addAction(tr("tray_quit"))
        act_quit.triggered.connect(self._ctrl.quit)

        self.setContextMenu(menu)

    def _fill_themes(self):
        """테마 목록을 다시 만듦. 내 테마나 지금 쓰는 모양이 바뀌었을 수 있으므로 메뉴를 열 때마다 호출"""
        self._theme_menu.clear()
        items = looks.choices(self._overlay_cfg)
        for i, (item, chosen) in enumerate(zip(items, looks.selected(self._overlay_cfg, items))):
            if item.is_saved and not items[i - 1].is_saved:
                self._theme_menu.addSeparator()
            action = self._theme_menu.addAction(item.title.replace("&", "&&"))   # &는 메뉴에서 밑줄 표시로 쓰임
            action.setCheckable(True)
            action.setChecked(chosen)
            action.triggered.connect(partial(self._ctrl.use_look, item))

    def _update_track_actions(self):
        """메뉴를 열 때 재생 중인 곡이 있는지 반영"""
        for action in self._track_actions:
            action.setEnabled(self._ctrl.has_track())

    def notify(self, message: str):
        """트레이 알림 표시"""
        self.showMessage(tr("app_name"), message, QSystemTrayIcon.Warning)

    def _on_activated(self, reason):
        if reason == QSystemTrayIcon.DoubleClick:
            self._ctrl.show_main_window()
