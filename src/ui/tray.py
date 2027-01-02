"""시스템 트레이 — 언어 변경 시 메뉴 텍스트 재빌드"""
from collections.abc import Callable
from functools import partial

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QSystemTrayIcon

from src.config import HotkeyConfig, OverlayConfig, ThemeConfig
from src.i18n import tr, I18n
from src.ui import looks
from src.ui.hotkeys import display_name
from src.ui.menu import PopupMenu
from src.ui.overlay_colors import OverlayColors
from src.ui.theme import app_icon
from src.updater import Updater

_THEME_ICON_SIZE = 24
_ICON_SCALE = 3   # 화면 배율이 높아도 선명하도록 크게 그려 둠


def _theme_icon(theme: ThemeConfig) -> QIcon:
    """테마의 세 가지 색(현재 가사, 나머지 글자, 배경)을 나란히 칠한 아이콘"""
    px = QPixmap(_THEME_ICON_SIZE * _ICON_SCALE, _THEME_ICON_SIZE * _ICON_SCALE)
    px.setDevicePixelRatio(_ICON_SCALE)
    px.fill(Qt.transparent)
    colors = OverlayColors(theme)
    background = QColor(colors.background)
    background.setAlpha(255)
    # 배경이 없는 테마는 그림판처럼 격자무늬로 표시
    fill = QBrush(QColor("#9a9a9a"), Qt.Dense4Pattern) if colors.see_through else QBrush(background)
    area = QRectF(1, 1, _THEME_ICON_SIZE - 2, _THEME_ICON_SIZE - 2)
    shape = QPainterPath()
    shape.addRoundedRect(area, 5, 5)
    p = QPainter(px)
    p.setRenderHint(QPainter.Antialiasing)
    p.setClipPath(shape)
    width = area.width() / 3
    for i, brush in enumerate((QBrush(colors.highlight()), QBrush(colors.text(1)), fill)):
        p.fillRect(QRectF(area.x() + i * width, area.y(), width, area.height()), brush)
    p.setClipping(False)
    p.setPen(QPen(QColor("#808080"), 1))   # 메뉴 바탕과 같은 색이어도 보이게 함
    p.drawPath(shape)
    p.end()
    return QIcon(px)


class SystemTray(QSystemTrayIcon):
    def __init__(self, controller, hotkeys: HotkeyConfig, overlay: OverlayConfig, updater: Updater, parent=None):
        super().__init__(app_icon(), parent)
        self._overlay_cfg = overlay
        self._ctrl = controller
        self._hotkeys = hotkeys
        self._updater = updater
        self._on_message_clicked: Callable[[], None] | None = None   # 마지막 알림을 누르면 할 일
        self.setToolTip(tr("app_name"))
        self.rebuild_menu()
        self.activated.connect(self._on_activated)
        self.messageClicked.connect(self._click_message)

        # 언어 변경 시 메뉴 재빌드
        I18n.instance().language_changed.connect(self.rebuild_menu)

    def rebuild_menu(self):
        """트레이 컨텍스트 메뉴 생성 (언어나 단축키 변경 시 재호출)"""
        ctrl, keys = self._ctrl, self._hotkeys
        menu = PopupMenu()
        self._act_blocked = menu.add("help", "", ctrl.show_blocked_reason)   # 꺼 둔 서비스에서 재생 중일 때만 표시
        self._act_overlay = menu.add_toggle(
            "overlay", tr("show_overlay"), self._toggle_overlay, display_name(keys.toggle_overlay))
        self._act_lock = menu.add_toggle(
            "lock", tr("click_through_mode"), ctrl.toggle_click_through, display_name(keys.lock_position))
        self._theme_menu = menu.add_menu("themes", tr("tray_theme"))
        menu.addSeparator()
        self._act_repeat = menu.add_toggle(   # 관리 창을 닫아 두어도 끌 수 있게 함
            "repeat_one", tr("repeat_one"), ctrl.toggle_repeat_one)
        # 재생 중인 곡이 있을 때만 사용할 수 있는 항목
        self._track_actions = [
            menu.add("choose", tr("picker_open"), ctrl.choose_current_lyrics, display_name(keys.choose_lyrics)),
            menu.add("refresh", tr("tray_refetch"), ctrl.refetch_current),
            menu.add("translate", tr("retranslate"), ctrl.retranslate_current),
            menu.add("offset", tr("hk_offset_reset"), ctrl.reset_offset, display_name(keys.offset_reset)),
        ]
        menu.addSeparator()
        self._act_update = menu.add("update", "", ctrl.update_app)   # 새 버전이 있을 때만 표시
        menu.add("settings", tr("tray_open_settings"), ctrl.show_main_window)
        menu.add("quit", tr("tray_quit"), ctrl.quit)
        self._fill_themes()
        self._show_update_action()
        self._show_blocked_reason()
        menu.aboutToShow.connect(self._refresh)
        self.setContextMenu(menu)
        self._menu = menu   # setContextMenu는 메뉴를 소유하지 않음

    def _refresh(self):
        """메뉴를 열 때 지금 상태를 반영"""
        self._act_overlay.setChecked(self._ctrl.is_overlay_visible())
        self._act_lock.setChecked(self._overlay_cfg.click_through)
        self._act_repeat.setChecked(self._ctrl.is_repeating_one())
        self._fill_themes()
        self._update_track_actions()
        self._show_update_action()
        self._show_blocked_reason()

    def _show_blocked_reason(self):
        """재생 중인데 가사를 표시하지 않으면 이유를 맨 위에 표시. 누르면 해결 방법이 있는 관리 창을 엶"""
        service = self._ctrl.blocked_service()
        self._act_blocked.setVisible(bool(service))
        if service:
            self._act_blocked.setText(tr("blocked_brief", service=tr(f"service_{service}")))

    def _show_update_action(self):
        """새 버전이 있으면 업데이트 항목을 표시"""
        release, busy = self._updater.release, self._updater.is_busy()
        self._act_update.setVisible(release is not None)
        if release:
            key = "tray_updating" if busy else "tray_update"
            self._act_update.setText(tr(key, version=release.version))
        self._act_update.setEnabled(not busy)

    def _toggle_overlay(self):
        """스위치에 보이는 상태를 반전. 일시정지로 잠시 숨은 동안에도 켜 둔 것으로 표시하므로 누르면 끔"""
        self._ctrl.set_overlay_visible(not self._ctrl.is_overlay_visible())

    def _fill_themes(self):
        """테마 목록을 다시 만듦. 내 테마나 지금 쓰는 모양이 바뀌었을 수 있으므로 메뉴를 열 때마다 호출"""
        self._theme_menu.clear()
        items = looks.choices(self._overlay_cfg)
        for i, (item, chosen) in enumerate(zip(items, looks.selected(self._overlay_cfg, items))):
            if item.is_saved and not items[i - 1].is_saved:
                self._theme_menu.addSeparator()
            action = self._theme_menu.add(
                _theme_icon(item.look.theme), item.title.replace("&", "&&"),   # &는 메뉴에서 밑줄 표시로 쓰임
                partial(self._ctrl.use_look, item))
            action.setCheckable(True)
            action.setChecked(chosen)

    def _update_track_actions(self):
        """메뉴를 열 때 재생 중인 곡이 있는지 반영"""
        for action in self._track_actions:
            action.setEnabled(self._ctrl.has_track())
        # 곡이 없거나 플레이어가 지원하지 않으면 켤 수 없음
        self._act_repeat.setEnabled(self._ctrl.can_toggle_repeat_one())

    def notify(self, message: str, on_click: Callable[[], None] | None = None, is_problem: bool = True):
        """트레이 알림 표시. 누르면 on_click을 실행"""
        self._on_message_clicked = on_click
        self.showMessage(tr("app_name"), message,
                         QSystemTrayIcon.Warning if is_problem else QSystemTrayIcon.Information)

    def _click_message(self):
        if self._on_message_clicked:
            self._on_message_clicked()

    def _on_activated(self, reason):
        if reason == QSystemTrayIcon.DoubleClick:
            self._ctrl.show_main_window()
