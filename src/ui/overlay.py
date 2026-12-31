"""클릭 투과 + 항상 위 가사 오버레이 창.

- 드래그 이동 (클릭 투과 OFF 시)
- 우하단 모서리 드래그로 크기 조절
- 가사 표시와 현재 줄 따라가기는 LyricsView(lyrics_view.py)
"""
from PySide6.QtCore import Qt, QPoint, QSize, QRect, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QGuiApplication
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from src.config import OverlayConfig
from src.i18n import tr
from src.sync.engine import LyricState
from src.ui import fonts
from src.ui.lyrics_view import LyricsStyle, LyricsView
from src.ui.overlay_colors import OutlineEffect, OverlayColors, css

_GRIP_SIZE = 18
MIN_W = 200
MIN_H = 80
_OFFSET_FLASH_MS = 1800   # 오프셋 조정 직후 강조 표시 시간
_NOTICE_MS = 3500         # 안내 문구 표시 시간
_MIN_GRAB_ALPHA = 40       # 잠금을 푼 동안 배경의 최소 불투명도 (0~255)
_MIN_VISIBLE = 40          # 일부러 화면 끝에 걸쳐 둔 창으로 보려면 가로세로로 보여야 하는 크기
_SCREEN_SETTLE_MS = 500    # 화면 구성이 바뀔 때 Windows가 창을 옮기는 것이 끝나기를 기다리는 시간


def offset_text(offset_ms: int) -> str:
    """오프셋을 초 단위와 방향으로 표현 (+는 가사가 늦게 나옴)"""
    if offset_ms == 0:
        return tr("offset_zero")
    return tr("offset_later" if offset_ms > 0 else "offset_earlier", sec=f"{offset_ms / 1000:+g}")


class LyricsOverlay(QWidget):
    """반투명 프레임리스 가사 오버레이"""

    # 창에서 직접 조작(드래그/리사이즈/더블클릭)했거나 화면 구성이 바뀌어 옮긴 뒤 발생 → 설정 창이 sync_state() 호출
    geometry_changed = Signal()

    def __init__(self, cfg: OverlayConfig, parent=None):
        super().__init__(parent)
        self._cfg = cfg
        self._colors = OverlayColors(cfg.theme)
        self._click_through = cfg.click_through
        self._idle: bool = False   # True면 창은 유지하되 아무것도 그리지 않음
        self._track_name = ""
        self._paused = False
        self._sample: tuple[str, str] | None = None   # 옮겨 보는 동안 가사 대신 보여 줄 문구와 설명

        # 드래그/리사이즈 상태
        self._drag_pos: QPoint | None = None
        self._resize_start_global: QPoint | None = None
        self._resize_start_size: QSize | None = None
        self._pressed_geometry = QRect()

        self._was_whole = False   # 정한 자리에서 창이 잘리지 않고 다 보인 적이 있는지
        self._screen_timer = QTimer(self)
        self._screen_timer.setSingleShot(True)
        self._screen_timer.setInterval(_SCREEN_SETTLE_MS)
        self._screen_timer.timeout.connect(self._on_screens_changed)
        self._watch_screens()

        self.setMouseTracking(True)
        self._setup_window()
        self._build_ui()
        self._apply_position()

    # ── 윈도우 설정 ──────────────────────────────────────────────────────

    def _setup_window(self):
        flags = Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setWindowOpacity(self._cfg.opacity)
        self.setMinimumSize(MIN_W, MIN_H)
        self.resize(self._cfg.width, self._cfg.height)
        if self._click_through:
            self._enable_click_through(True)

    def _enable_click_through(self, enabled: bool):
        """클릭 투과 플래그 전환"""
        visible = self.isVisible()
        flags = self.windowFlags()
        if enabled:
            flags |= Qt.WindowTransparentForInput
        else:
            flags &= ~Qt.WindowTransparentForInput
        self.setWindowFlags(flags)
        # 플래그를 바꾸면 창이 숨겨지므로, 원래 보이던 경우에만 다시 표시
        if visible:
            self.show()

    # ── UI 구성 ──────────────────────────────────────────────────────────

    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 10, 16, 10)
        outer.setSpacing(4)

        # 트랙 이름 (상단 고정)
        self._lbl_track = QLabel("")
        self._lbl_track.setAlignment(Qt.AlignCenter)
        outer.addWidget(self._lbl_track)

        # 싱크 오프셋 표시 (적용 중일 때만 노출)
        self._lbl_offset = QLabel("")
        self._lbl_offset.setAlignment(Qt.AlignCenter)
        self._lbl_offset.setWordWrap(True)   # 긴 안내 문구가 창을 넓히지 않게 함
        self._lbl_offset.hide()
        outer.addWidget(self._lbl_offset)
        self._offset_ms = 0
        # 조정 직후 강조 표시를 되돌리는 타이머
        self._offset_timer = QTimer(self)
        self._offset_timer.setSingleShot(True)
        self._offset_timer.timeout.connect(self._show_offset_steady)

        # 가사 (넘겨 보기와 "현재로" 버튼 포함)
        self.lyrics_view = LyricsView()
        self.lyrics_view.show_message("♫")
        outer.addWidget(self.lyrics_view, 1)
        self.apply_style()

    def apply_style(self):
        """설정의 색·글꼴·움직임을 다시 읽어 표시 중인 모든 글자와 배경에 적용"""
        colors = self._colors = OverlayColors(self._cfg.theme)
        self.lyrics_view.set_style(LyricsStyle.from_config(self._cfg))
        self._apply_label_style()
        for label in (self._lbl_track, self._lbl_offset):
            self._apply_label_font(label)
            label.setGraphicsEffect(OutlineEffect(colors.outline(), label) if colors.see_through else None)
        self.update()

    def _apply_label_font(self, label: QLabel):
        """직접 고른 글꼴이 없으면 표시 중인 글에 맞는 기본 글꼴"""
        family = self._cfg.font_family
        label.setFont(fonts.chosen(QFont(), family) if family else fonts.for_text(QFont(), label.text()))

    def _apply_label_style(self):
        """곡 이름과 오프셋 자리의 색"""
        self._lbl_track.setStyleSheet(f"color: {css(self._colors.text(0.55))}; font-size: 12px;")
        self._style_offset(strong=self._offset_timer.isActive())

    # ── 가사 ─────────────────────────────────────────────────────────────

    def load_lyrics(self, lines: list):
        """LRC 싱크 가사 전체 로드"""
        self.lyrics_view.load([getattr(l, "text", str(l)) for l in lines])

    def load_plain_lyrics(self, lines: list[str]):
        """plain 가사 로드 (싱크 없음)"""
        self.lyrics_view.load(lines)

    def set_translations(self, translations: list[tuple]):
        """발음/번역 목록 적용 — translator.translation_ready 콜백에서 호출"""
        self.lyrics_view.set_translations(translations)

    def update_state(self, state: LyricState):
        """현재 줄 갱신"""
        self.lyrics_view.update_state(state)

    # ── 공개 업데이트 ────────────────────────────────────────────────────

    def set_idle(self):
        """표시할 곡이 없음 — 사용자의 표시/숨김 설정은 건드리지 않고 화면만 비움"""
        self.lyrics_view.clear()
        self._track_name = ""
        self._show_track_name()
        self._idle = True
        self._clear_offset()
        self._show_sample()
        self.update()

    def set_sample(self, sample: tuple[str, str] | None):
        """재생 중인 곡이 없어도 옮길 수 있게 (문구, 설명)을 보여 줌. None이면 원래대로 비움"""
        self._sample = sample
        if sample:
            self._show_sample()
        elif not self._track_name:
            self.set_idle()

    def _show_sample(self):
        if self._sample and not self._track_name:
            self._idle = False
            self.lyrics_view.show_message(self._sample[0], hint=self._sample[1])
            self.update()

    def set_track(self, title: str, artist: str):
        self._idle = False
        self._clear_offset()
        self.update()
        self._track_name = f"{title}  ·  {artist}" if artist else title
        self._show_track_name()

    def set_paused(self, paused: bool):
        """일시정지 여부 반영"""
        self._paused = paused
        self._show_track_name()

    def _show_track_name(self):
        """곡 이름 표시. 일시정지 중이면 표시를 덧붙임"""
        mark = tr("paused") if self._paused and self._track_name else ""
        self._lbl_track.setText("  ·  ".join(filter(None, (self._track_name, mark))))
        self._apply_label_font(self._lbl_track)

    # ── 싱크 오프셋 표시 ─────────────────────────────────────────────────

    def set_offset(self, offset_ms: int, flash: bool = False):
        """적용 중인 오프셋 표시. flash=True면 잠시 강조 (방금 조정한 경우)"""
        self._offset_ms = offset_ms
        if flash:
            self.flash_message(offset_text(offset_ms), _OFFSET_FLASH_MS)
        elif not self._offset_timer.isActive():   # 표시 중인 안내는 끝난 뒤에 되돌림
            self._show_offset_steady()

    def flash_message(self, text: str, duration_ms: int = _NOTICE_MS):
        """오프셋 자리에 강조 문구를 잠시 표시"""
        if self._idle:
            return
        self._lbl_offset.setText(text)
        self._style_offset(strong=True)
        self._lbl_offset.show()
        self._offset_timer.start(duration_ms)

    def _show_offset_steady(self):
        """평상시 표시 — 오프셋이 0이면 숨김"""
        self._offset_timer.stop()
        self._lbl_offset.setText(offset_text(self._offset_ms))
        self._style_offset(strong=False)
        self._lbl_offset.setVisible(self._offset_ms != 0)

    def _style_offset(self, strong: bool):
        """오프셋 자리의 글자 모양. strong은 방금 조정했거나 안내할 때"""
        color = css(self._colors.highlight(1.0 if strong else 0.65))
        self._lbl_offset.setStyleSheet(
            f"color: {color}; " + ("font-size: 14px; font-weight: bold;" if strong else "font-size: 12px;"))

    def _clear_offset(self):
        """곡이 바뀌거나 비워질 때 이전 곡의 오프셋 표시 제거"""
        self._offset_ms = 0
        self._show_offset_steady()

    def set_searching(self):
        """가사 검색 중 상태 표시"""
        self._clear_offset()
        self.lyrics_view.show_message(tr("status_fetching"), "muted")

    def set_no_lyrics(self, hint: str = ""):
        """가사 없음 상태 표시. hint는 아래에 작게 덧붙일 안내"""
        self.lyrics_view.show_message(tr("lyrics_not_found"), "error", hint)

    def set_unavailable(self, message: str, hint: str):
        """서버에 연결하지 못해 다시 찾기를 기다리는 상태 표시"""
        self.lyrics_view.show_message(message, "muted", hint)

    def reload_config(self):
        """설정을 되돌렸을 때 위치, 크기, 투명도, 클릭 투과를 다시 적용 (모양은 apply_style)"""
        self.set_size(self._cfg.width, self._cfg.height)
        self._apply_position()
        self.set_opacity(self._cfg.opacity)
        self.set_click_through(self._cfg.click_through)

    def set_font_size(self, size: int):
        self._cfg.font_size = size
        self.lyrics_view.set_style(LyricsStyle.from_config(self._cfg))

    def set_size(self, width: int, height: int):
        self._cfg.width = max(MIN_W, width)
        self._cfg.height = max(MIN_H, height)
        self.resize(self._cfg.width, self._cfg.height)

    def screen_index(self) -> int:
        """오버레이의 가운데가 있는 모니터 번호 (QGuiApplication.screens() 순서)"""
        screens = QGuiApplication.screens()
        screen = QGuiApplication.screenAt(self.geometry().center()) or self.screen()
        return screens.index(screen) if screen in screens else 0

    def move_to_screen(self, index: int):
        """다른 모니터의 같은 자리(남는 공간에 대한 비율)로 이동"""
        screens = QGuiApplication.screens()
        if not 0 <= index < len(screens) or index == self.screen_index():
            return
        source = screens[self.screen_index()].availableGeometry()
        target = screens[index].availableGeometry()

        def _place(offset: int, source_room: int, target_room: int) -> int:
            """왼쪽(위) 끝에서의 거리를 새 모니터에 맞춤. 창이 화면보다 크면 끝에 맞춤"""
            ratio = max(0.0, min(1.0, offset / source_room)) if source_room > 0 else 0.0
            return round(ratio * max(0, target_room))

        self.move(
            target.x() + _place(self.x() - source.x(), source.width() - self.width(),
                                target.width() - self.width()),
            target.y() + _place(self.y() - source.y(), source.height() - self.height(),
                                target.height() - self.height()))
        self.save_geometry_to_config()

    def set_opacity(self, opacity: float):
        self._cfg.opacity = max(0.1, min(1.0, opacity))
        self.setWindowOpacity(self._cfg.opacity)

    def set_click_through(self, enabled: bool):
        if self._click_through == enabled:
            return
        self._click_through = enabled
        self._cfg.click_through = enabled
        self._enable_click_through(enabled)

    def toggle_click_through(self):
        self.set_click_through(not self._click_through)

    def save_geometry_to_config(self):
        pos = self.pos()
        self._cfg.x, self._cfg.y = pos.x(), pos.y()
        self._cfg.width, self._cfg.height = self.width(), self.height()
        self._was_whole = self._fits(self.geometry())

    # ── 이벤트 ───────────────────────────────────────────────────────────

    def paintEvent(self, event):
        if self._idle:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(self.rect(), 12, 12)
        background = self._colors.background
        if not self._click_through and background.alpha() < _MIN_GRAB_ALPHA:
            # Windows는 완전히 투명한 부분의 클릭을 뒤 창으로 넘기므로, 옮길 수 있게 옅게 칠함
            background = QColor(background)
            background.setAlpha(_MIN_GRAB_ALPHA)
        p.fillPath(path, background)

        # 클릭 투과 OFF 시 리사이즈 그립 표시
        if not self._click_through:
            pen = QPen(self._colors.text(0.22), 1.5)
            p.setPen(pen)
            x0, y0 = self.width() - 4, self.height() - 4
            for offset in (10, 6, 2):
                p.drawLine(x0 - offset, y0, x0, y0 - offset)
        p.end()

    def _in_resize_zone(self, pos: QPoint) -> bool:
        return (pos.x() >= self.width() - _GRIP_SIZE
                and pos.y() >= self.height() - _GRIP_SIZE)

    def mousePressEvent(self, event):
        if self._click_through or event.button() != Qt.LeftButton:
            return
        self._pressed_geometry = self.geometry()
        local = event.position().toPoint()
        if self._in_resize_zone(local):
            self._resize_start_global = event.globalPosition().toPoint()
            self._resize_start_size = self.size()
            self._drag_pos = None
        else:
            self._drag_pos = (
                event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            )
            self._resize_start_global = None

    def mouseMoveEvent(self, event):
        if self._click_through:
            return
        if not event.buttons():
            self.setCursor(
                Qt.SizeFDiagCursor
                if self._in_resize_zone(event.position().toPoint())
                else Qt.ArrowCursor
            )
            return
        if event.buttons() != Qt.LeftButton:
            return
        if self._resize_start_global is not None and self._resize_start_size is not None:
            delta = event.globalPosition().toPoint() - self._resize_start_global
            self.resize(
                max(MIN_W, self._resize_start_size.width() + delta.x()),
                max(MIN_H, self._resize_start_size.height() + delta.y()),
            )
        elif self._drag_pos is not None:
            self.move(event.globalPosition().toPoint() - self._drag_pos)

    def mouseReleaseEvent(self, event):
        self._drag_pos = None
        self._resize_start_global = None
        self._resize_start_size = None
        # 누르기만 했으면 저장하지 않음. 화면이 작아져 잠시 옮겨 둔 자리가 정한 자리를 덮어쓰지 않게 함
        if self.geometry() != self._pressed_geometry:
            self.save_geometry_to_config()
            self.geometry_changed.emit()

    def mouseDoubleClickEvent(self, event):
        self.toggle_click_through()
        self.geometry_changed.emit()   # 설정 창의 토글도 함께 바뀌도록 알림

    # ── 화면 구성 변경 ───────────────────────────────────────────────────

    def _watch_screens(self):
        """모니터를 연결하거나 빼거나 해상도를 바꾸면 자리를 다시 확인"""
        app = QGuiApplication.instance()
        app.screenAdded.connect(self._watch_screen)
        for changed in (app.screenAdded, app.screenRemoved, app.primaryScreenChanged):
            changed.connect(self._screen_timer.start)
        for screen in QGuiApplication.screens():
            self._watch_screen(screen)

    def _watch_screen(self, screen):
        screen.availableGeometryChanged.connect(self._screen_timer.start)

    def _on_screens_changed(self):
        """보이는 자리로 옮기거나, 정한 자리를 다시 쓸 수 있으면 돌아감. 끌어 옮기는 중이면 건드리지 않음"""
        if self._drag_pos is not None or self._resize_start_global is not None:
            return
        before = self.geometry()
        self.resize(self._cfg.width, self._cfg.height)
        self._apply_position()
        if self.geometry() != before:
            self.geometry_changed.emit()

    def _apply_position(self):
        """정한 자리(설정의 x, y)로 이동. 보이지 않는 자리면 창만 옮기고 설정은 그대로 두어 나중에 돌아올 수 있게 함"""
        wanted = QRect(self._cfg.x, self._cfg.y, self._cfg.width, self._cfg.height)
        self._was_whole = self._was_whole or self._fits(wanted)
        self.move(self._visible_place(wanted))

    @staticmethod
    def _fits(area: QRect) -> bool:
        """한 화면 안에 잘리지 않고 들어가는지"""
        return any(screen.availableGeometry().contains(area) for screen in QGuiApplication.screens())

    def _visible_place(self, area: QRect) -> QPoint:
        """창을 볼 수 있는 자리의 왼쪽 위. 일부러 화면 끝에 걸쳐 둔 창은 그대로 둠"""
        def _shown(screen) -> QRect:
            return screen.availableGeometry().intersected(area)

        # 가장 많이 걸친 화면. 어디에도 걸치지 않으면 기본 화면
        screen = max(QGuiApplication.screens(), key=lambda s: _shown(s).width() * _shown(s).height())
        shown = _shown(screen)
        if shown.isEmpty():
            screen = QGuiApplication.primaryScreen()
        elif shown == area or (not self._was_whole and min(shown.width(), shown.height()) >= _MIN_VISIBLE):
            return area.topLeft()
        room = screen.availableGeometry()
        return QPoint(max(room.left(), min(area.x(), room.right() - area.width() + 1)),
                      max(room.top(), min(area.y(), room.bottom() - area.height() + 1)))
