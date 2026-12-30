"""클릭 투과 + 항상 위 가사 오버레이 창.

- 드래그 이동 (클릭 투과 OFF 시)
- 우하단 모서리 드래그로 크기 조절
- 스크롤 뷰: 전체 가사 + 현재 라인 자동 추적
- 마우스 휠 → 스크롤 모드, "◎ 현재로" 버튼 → 트래킹 복귀
- 언어 다를 때: 원본 아래에 발음(히라가나/병음) + 번역 표시
"""
from PySide6.QtCore import Qt, QPoint, QSize, QRect, QTimer, Signal, QEvent
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QGuiApplication
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QLabel, QScrollArea, QPushButton, QSizePolicy,
)

from src.config import OverlayConfig
from src.i18n import tr
from src.sync.engine import LyricState
from src.ui.overlay_colors import OutlineEffect, OverlayColors, css

_GRIP_SIZE = 18
MIN_W = 200
MIN_H = 80
_OFFSET_FLASH_MS = 1800   # 오프셋 조정 직후 강조 표시 시간
_NOTICE_MS = 3500         # 안내 문구 표시 시간
_MIN_GRAB_ALPHA = 40       # 잠금을 푼 동안 배경의 최소 불투명도 (0~255)


class LyricsOverlay(QWidget):
    """반투명 프레임리스 가사 오버레이"""

    # 창에서 직접 조작(드래그/리사이즈/더블클릭)한 뒤 발생 → 설정 창이 sync_state() 호출
    geometry_changed = Signal()

    def __init__(self, cfg: OverlayConfig, parent=None):
        super().__init__(parent)
        self._cfg = cfg
        self._colors = OverlayColors(cfg.theme)
        self._placeholder: tuple | None = None   # 가사 대신 표시 중인 안내 (글, 종류, 덧붙인 안내)
        self._click_through = cfg.click_through
        self._current_idx: int = -1
        self._progress: float | None = None   # 싱크 없는 가사의 어림 위치 (0~1)
        self._tracking: bool = True
        self._idle: bool = False   # True면 창은 유지하되 아무것도 그리지 않음
        self._track_name = ""
        self._paused = False

        # 라인별 위젯 (같은 인덱스로 대응)
        self._containers: list[QWidget] = []
        self._line_labels: list[QLabel] = []
        self._pron_labels: list[QLabel] = []   # 발음
        self._trans_labels: list[QLabel] = []  # 번역

        # 드래그/리사이즈 상태
        self._drag_pos: QPoint | None = None
        self._resize_start_global: QPoint | None = None
        self._resize_start_size: QSize | None = None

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

        # 가사 스크롤 영역
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setStyleSheet(
            "QScrollArea { background: transparent; border: none; }"
        )
        self._scroll.viewport().setStyleSheet("background: transparent;")
        self._scroll.viewport().installEventFilter(self)

        self._lyrics_container = QWidget()
        self._lyrics_container.setStyleSheet("background: transparent;")
        self._lyrics_layout = QVBoxLayout(self._lyrics_container)
        self._lyrics_layout.setContentsMargins(0, 8, 0, 8)
        self._lyrics_layout.setSpacing(0)
        self._scroll.setWidget(self._lyrics_container)
        # 가사 로드/번역 표시/글자 크기 변경으로 높이가 바뀌면 현재 줄에 다시 맞춤
        self._scroll.verticalScrollBar().rangeChanged.connect(self._follow_current)
        outer.addWidget(self._scroll)

        # 트래킹 복귀 버튼 (절대 위치, 스크롤 모드에서만 표시)
        self._btn_back = QPushButton(self)
        self._btn_back.setFixedHeight(26)
        self._btn_back.setCursor(Qt.PointingHandCursor)
        self._btn_back.clicked.connect(self._restore_tracking)
        self._btn_back.hide()

        self._show_placeholder("♫")
        self.apply_theme()

    def apply_theme(self):
        """설정의 테마 색을 다시 읽어 표시 중인 모든 글자와 배경에 적용"""
        self._colors = OverlayColors(self._cfg.theme)
        colors = self._colors
        self._lbl_track.setStyleSheet(f"color: {css(colors.text(0.55))}; font-size: 11px;")
        self._style_offset(strong=self._offset_timer.isActive())
        self._btn_back.setStyleSheet(
            f"QPushButton {{"
            f"  background: {css(colors.highlight(0.15))}; color: {css(colors.highlight())};"
            f"  border: 1px solid {css(colors.highlight(0.4))}; border-radius: 12px;"
            f"  font-size: 11px; padding: 0 14px;"
            f"}}"
            f"QPushButton:hover {{ background: {css(colors.highlight(0.30))}; }}"
        )
        for widget in (self._lbl_track, self._lbl_offset, self._scroll):
            widget.setGraphicsEffect(OutlineEffect(colors.outline(), widget) if colors.see_through else None)
        self._reapply_all_styles()
        self.update()

    def _reposition_btn(self):
        """창 크기 변경 시 복귀 버튼 위치 재계산 (하단 중앙)"""
        w = 100
        self._btn_back.setFixedWidth(w)
        self._btn_back.move((self.width() - w) // 2, self.height() - 42)

    # ── 라벨 관리 ────────────────────────────────────────────────────────

    def _clear_labels(self):
        """_lyrics_layout의 모든 컨테이너 제거"""
        self._containers = []
        self._line_labels = []
        self._pron_labels = []
        self._trans_labels = []
        self._placeholder = None
        while self._lyrics_layout.count():
            item = self._lyrics_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

    def _show_placeholder(self, text: str, style: str = "accent", hint: str = ""):
        """중앙 안내 텍스트 (style: 'accent' | 'muted' | 'error'). hint는 바로 아래에 작게 표시"""
        self._clear_labels()
        self._placeholder = (text, style, hint)
        if style == "muted":
            color = css(self._colors.text(0.45))
        elif style == "error":
            color = "rgba(255,90,90,0.75)"
        else:
            color = css(self._colors.highlight())
        lbl = QLabel(text)
        lbl.setAlignment(Qt.AlignCenter)
        lbl.setStyleSheet(
            f"color: {color}; font-size: {self._cfg.font_size}pt;"
            f" font-weight: bold; padding: 8px 0;"
        )
        self._lyrics_layout.addWidget(lbl)
        if hint:
            # 위아래 절반씩 나눠 가진 두 라벨을 가운데에서 맞닿게 함
            lbl.setAlignment(Qt.AlignHCenter | Qt.AlignBottom)
            lbl_hint = QLabel(hint)
            lbl_hint.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
            lbl_hint.setWordWrap(True)
            lbl_hint.setStyleSheet(f"color: {css(self._colors.text(0.55))}; font-size: 12px;")
            self._lyrics_layout.addWidget(lbl_hint)

    # ── 스타일 ───────────────────────────────────────────────────────────

    def _style_current(self) -> str:
        s = self._cfg.font_size
        return f"color: {css(self._colors.highlight())}; font-size: {s}pt; font-weight: bold; padding: 4px 0 1px 0;"

    def _style_adjacent(self) -> str:
        s = max(10, self._cfg.font_size - 2)
        return f"color: {css(self._colors.text(0.50))}; font-size: {s}pt; padding: 3px 0 1px 0;"

    def _style_normal(self) -> str:
        s = max(10, self._cfg.font_size - 3)
        return f"color: {css(self._colors.text(0.27))}; font-size: {s}pt; padding: 2px 0 1px 0;"

    def _style_pron(self) -> str:
        s = max(9, self._cfg.font_size - 4)
        return f"color: {css(self._colors.text(0.32))}; font-size: {s}pt; padding: 0;"

    def _style_pron_current(self) -> str:
        s = max(9, self._cfg.font_size - 4)
        return f"color: {css(self._colors.highlight(0.60))}; font-size: {s}pt; padding: 0;"

    def _style_trans(self) -> str:
        s = max(9, self._cfg.font_size - 3)
        return f"color: {css(self._colors.text(0.30))}; font-size: {s}pt; padding: 0 0 3px 0;"

    def _style_trans_current(self) -> str:
        s = max(9, self._cfg.font_size - 3)
        return f"color: {css(self._colors.text(0.58))}; font-size: {s}pt; padding: 0 0 3px 0;"

    def _reapply_all_styles(self):
        """폰트 크기나 색이 바뀌었을 때 전체 라벨 스타일 갱신"""
        if self._placeholder:
            self._show_placeholder(*self._placeholder)
            return
        for i, lbl in enumerate(self._line_labels):
            is_cur = (i == self._current_idx)
            is_adj = (self._current_idx >= 0 and abs(i - self._current_idx) == 1)
            lbl.setStyleSheet(
                self._style_current() if is_cur
                else self._style_adjacent() if is_adj
                else self._style_normal()
            )
            if i < len(self._pron_labels):
                self._pron_labels[i].setStyleSheet(
                    self._style_pron_current() if is_cur else self._style_pron()
                )
            if i < len(self._trans_labels):
                self._trans_labels[i].setStyleSheet(
                    self._style_trans_current() if is_cur else self._style_trans()
                )

    # ── 가사 로드 ────────────────────────────────────────────────────────

    def load_lyrics(self, lines: list):
        """LRC 싱크 가사 전체 로드"""
        texts = [getattr(l, "text", str(l)) for l in lines]
        self._populate(texts)

    def load_plain_lyrics(self, lines: list[str]):
        """plain 가사 로드 (싱크 없음, 스크롤만 가능)"""
        self._populate(lines)
        self._current_idx = -1

    def _populate(self, texts: list[str]):
        """라인별 컨테이너(원본 + 발음 + 번역 라벨) 생성"""
        self._clear_labels()
        self._current_idx = -1
        self._progress = None
        self._tracking = True
        self._btn_back.hide()

        if not texts:
            self._show_placeholder("♫")
            return

        for text in texts:
            # 라인 컨테이너
            container = QWidget()
            container.setStyleSheet("background: transparent;")
            cvbox = QVBoxLayout(container)
            cvbox.setContentsMargins(0, 2, 0, 2)
            cvbox.setSpacing(0)

            # 원본 가사
            lbl = QLabel(text or " ")
            lbl.setAlignment(Qt.AlignCenter)
            lbl.setWordWrap(True)
            lbl.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            lbl.setStyleSheet(self._style_normal())
            cvbox.addWidget(lbl)

            # 발음 (초기 숨김)
            lbl_pron = QLabel("")
            lbl_pron.setAlignment(Qt.AlignCenter)
            lbl_pron.setWordWrap(True)
            lbl_pron.setStyleSheet(self._style_pron())
            lbl_pron.hide()
            cvbox.addWidget(lbl_pron)

            # 번역 (초기 숨김)
            lbl_trans = QLabel("")
            lbl_trans.setAlignment(Qt.AlignCenter)
            lbl_trans.setWordWrap(True)
            lbl_trans.setStyleSheet(self._style_trans())
            lbl_trans.hide()
            cvbox.addWidget(lbl_trans)

            self._lyrics_layout.addWidget(container)
            self._containers.append(container)
            self._line_labels.append(lbl)
            self._pron_labels.append(lbl_pron)
            self._trans_labels.append(lbl_trans)

    # ── 번역 반영 ────────────────────────────────────────────────────────

    def set_translations(self, translations: list[tuple]):
        """발음/번역 목록 적용 — translator.translation_ready 콜백에서 호출"""
        for i, (pron, trans) in enumerate(translations):
            if i >= len(self._pron_labels):
                break
            if pron and pron.strip():
                self._pron_labels[i].setText(pron)
                self._pron_labels[i].show()
            else:
                self._pron_labels[i].hide()

            if trans and trans.strip():
                self._trans_labels[i].setText(trans)
                self._trans_labels[i].show()
            else:
                self._trans_labels[i].hide()

    # ── 공개 업데이트 ────────────────────────────────────────────────────

    def set_idle(self):
        """표시할 곡이 없음 — 사용자의 표시/숨김 설정은 건드리지 않고 화면만 비움"""
        self._clear_labels()
        self._current_idx = -1
        self._track_name = ""
        self._show_track_name()
        self._btn_back.hide()
        self._idle = True
        self._clear_offset()
        self.update()

    def set_track(self, title: str, artist: str):
        self._idle = False
        self._clear_offset()
        self.update()
        self._track_name = f"{title}  ·  {artist}" if artist else title
        self._show_track_name()
        self._tracking = True
        self._btn_back.hide()

    def update_state(self, state: LyricState):
        """가사 라인 인덱스 갱신 — 같으면 건너뜀"""
        if state.progress != self._progress:
            self._progress = state.progress
            self._follow_current()
        if state.line_index == self._current_idx:
            return

        prev = self._current_idx
        self._current_idx = state.line_index
        idx = state.line_index

        # 이전 현재·인접 라인 스타일 복원
        for i in (prev - 1, prev, prev + 1):
            if 0 <= i < len(self._line_labels):
                is_adj = (idx >= 0 and abs(i - idx) == 1)
                self._line_labels[i].setStyleSheet(
                    self._style_adjacent() if is_adj else self._style_normal()
                )
                if i < len(self._pron_labels):
                    self._pron_labels[i].setStyleSheet(self._style_pron())
                if i < len(self._trans_labels):
                    self._trans_labels[i].setStyleSheet(self._style_trans())

        # 새 현재·인접 라인 강조
        if 0 <= idx < len(self._line_labels):
            self._line_labels[idx].setStyleSheet(self._style_current())
            if idx < len(self._pron_labels):
                self._pron_labels[idx].setStyleSheet(self._style_pron_current())
            if idx < len(self._trans_labels):
                self._trans_labels[idx].setStyleSheet(self._style_trans_current())

            for nb in (idx - 1, idx + 1):
                if 0 <= nb < len(self._line_labels):
                    self._line_labels[nb].setStyleSheet(self._style_adjacent())

        self._follow_current()

    def _follow_current(self, *_):
        """추적 중이면 현재 줄로 스크롤 (첫 줄 이전이면 맨 위). 싱크 없는 가사는 진행률만큼 내림"""
        if not self._tracking:
            return
        if self._progress is not None:
            bar = self._scroll.verticalScrollBar()
            bar.setValue(round(self._progress * bar.maximum()))
            return
        if 0 <= self._current_idx < len(self._containers):
            self._scroll_to_widget(self._containers[self._current_idx])
        else:
            self._scroll.verticalScrollBar().setValue(0)

    def _scroll_to_widget(self, widget: QWidget):
        """위젯을 스크롤 뷰 중앙 근처로 이동"""
        sb = self._scroll.verticalScrollBar()
        vp_h = self._scroll.viewport().height()
        target = widget.y() - (vp_h - widget.height()) // 2
        sb.setValue(max(0, target))

    def set_paused(self, paused: bool):
        """일시정지 여부 반영"""
        self._paused = paused
        self._show_track_name()

    def _show_track_name(self):
        """곡 이름 표시. 일시정지 중이면 표시를 덧붙임"""
        mark = " ⏸" if self._paused and self._track_name else ""
        self._lbl_track.setText(self._track_name + mark)

    # ── 싱크 오프셋 표시 ─────────────────────────────────────────────────

    def set_offset(self, offset_ms: int, flash: bool = False):
        """적용 중인 오프셋 표시. flash=True면 잠시 강조 (방금 조정한 경우)"""
        self._offset_ms = offset_ms
        if flash:
            self.flash_message(self._offset_text(), _OFFSET_FLASH_MS)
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
        self._lbl_offset.setText(self._offset_text())
        self._style_offset(strong=False)
        self._lbl_offset.setVisible(self._offset_ms != 0)

    def _style_offset(self, strong: bool):
        """오프셋 자리의 글자 모양. strong은 방금 조정했거나 안내할 때"""
        color = css(self._colors.highlight(1.0 if strong else 0.65))
        self._lbl_offset.setStyleSheet(
            f"color: {color}; " + ("font-size: 14px; font-weight: bold;" if strong else "font-size: 11px;"))

    def _offset_text(self) -> str:
        """오프셋을 초 단위와 방향으로 표현 (+는 가사가 늦게 나옴)"""
        if self._offset_ms == 0:
            return tr("offset_zero")
        key = "offset_later" if self._offset_ms > 0 else "offset_earlier"
        return tr(key, sec=f"{self._offset_ms / 1000:+g}")

    def _clear_offset(self):
        """곡이 바뀌거나 비워질 때 이전 곡의 오프셋 표시 제거"""
        self._offset_ms = 0
        self._show_offset_steady()

    def set_searching(self):
        """가사 검색 중 상태 표시"""
        self._clear_offset()
        self._clear_labels()
        self._current_idx = -1
        self._tracking = True
        self._btn_back.hide()
        self._show_placeholder(tr("status_fetching"), style="muted")

    def set_no_lyrics(self, hint: str = ""):
        """가사 없음 상태 표시. hint는 아래에 작게 덧붙일 안내"""
        self._clear_labels()
        self._current_idx = -1
        self._tracking = True
        self._btn_back.hide()
        self._show_placeholder(tr("lyrics_not_found"), style="error", hint=hint)

    def set_font_size(self, size: int):
        self._cfg.font_size = size
        self._reapply_all_styles()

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

    # ── 트래킹 모드 제어 ─────────────────────────────────────────────────

    def _restore_tracking(self):
        """트래킹 모드 복귀 — 현재 가사로 즉시 스크롤"""
        self._tracking = True
        self._btn_back.hide()
        self._follow_current()

    def _enter_scroll_mode(self):
        """수동 스크롤 시작 — 트래킹 해제 + 복귀 버튼 표시"""
        if self._tracking and self._line_labels:
            self._tracking = False
            self._btn_back.setText(tr("overlay_back"))
            self._reposition_btn()
            self._btn_back.show()
            self._btn_back.raise_()

    # ── 이벤트 ───────────────────────────────────────────────────────────

    def eventFilter(self, obj, event):
        """스크롤 영역 휠 이벤트 감지 → 스크롤 모드 진입"""
        if obj is self._scroll.viewport() and event.type() == QEvent.Wheel:
            self._enter_scroll_mode()
        return super().eventFilter(obj, event)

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
        self.save_geometry_to_config()
        self.geometry_changed.emit()

    def mouseDoubleClickEvent(self, event):
        self.toggle_click_through()
        self.geometry_changed.emit()   # 설정 창의 토글도 함께 바뀌도록 알림

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # _setup_window는 _build_ui(_btn_back 생성)보다 먼저 크기를 정하므로,
        # 위젯이 아직 없으면 건너뛴다.
        if getattr(self, "_btn_back", None) is not None and not self._btn_back.isHidden():
            self._reposition_btn()

    def _apply_position(self):
        # 저장된 좌표가 현재 화면 밖이면(모니터 분리/해상도 변경 등) 보이는 위치로 보정
        x, y = self._clamp_to_screen(self._cfg.x, self._cfg.y)
        if (x, y) != (self._cfg.x, self._cfg.y):
            self._cfg.x, self._cfg.y = x, y
        self.move(x, y)

    def _clamp_to_screen(self, x: int, y: int) -> tuple[int, int]:
        """창이 충분히 보이도록 좌표를 가용 화면 영역 안으로 보정"""
        w, h = self._cfg.width, self._cfg.height
        rect = QRect(x, y, w, h)

        # 창이 어떤 화면과도 충분히(가로/세로 각 40px 이상) 겹치면 그대로 둔다
        for screen in QGuiApplication.screens():
            inter = screen.availableGeometry().intersected(rect)
            if inter.width() >= 40 and inter.height() >= 40:
                return x, y

        # 겹치지 않으면 기본(주) 화면 안쪽으로 끌어온다
        avail = QGuiApplication.primaryScreen().availableGeometry()
        nx = min(max(x, avail.left()), avail.right() - w + 1)
        ny = min(max(y, avail.top()), avail.bottom() - h + 1)
        nx = max(nx, avail.left())
        ny = max(ny, avail.top())
        return nx, ny
