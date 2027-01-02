"""처음 실행했을 때의 안내 창 — 듣는 서비스 고르기, 오버레이 옮겨 보기, 단축키.

설정은 고르는 즉시 적용되고, 도중에 닫아도 고른 값은 남는다. 단계를 추가하려면 _STEPS에 이름을 넣고
_build_<이름>과 locales의 welcome_<이름>_title / welcome_<이름>_body를 만든다.
"""
from typing import Callable

from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QPainter
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QStackedWidget, QVBoxLayout, QWidget

from src.config import AppConfig
from src.i18n import LANGUAGES, I18n, tr
from src.media.service_filter import SERVICES
from src.ui import theme
from src.ui.dialogs import FormDialog
from src.ui.hotkeys import display_name
from src.ui.widgets import SectionCard, ToggleSwitch, ignore_wheel, note, text_style

_STEPS = ("listen", "move", "keys")
_KEYS = ("toggle_overlay", "lock_position", "choose_lyrics")   # 가장 자주 쓰는 단축키만 소개
_WIDTH = 496   # 일본어로 된 서비스 이름도 두 열에 들어가는 너비
_DOT = 8
_MAP_HEIGHT = 152


class _StepDots(QWidget):
    """몇 번째 단계인지 나타내는 점"""

    def __init__(self):
        super().__init__()
        self._step = 0
        self.setFixedSize(_DOT * (2 * len(_STEPS) - 1) + _DOT, _DOT)   # 지금 단계의 점은 두 배로 긺

    def set_step(self, step: int):
        self._step = step
        self.setAccessibleName(tr("welcome_step", n=step + 1, total=len(_STEPS)))
        self.update()

    def paintEvent(self, _event):
        colors = theme.colors()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        x = 0
        for step in range(len(_STEPS)):
            current = step == self._step
            width = _DOT * 2 if current else _DOT
            p.setBrush(QColor(colors.accent if current else colors.dim))
            p.drawRoundedRect(QRectF(x, 0, width, _DOT), _DOT / 2, _DOT / 2)
            x += width + _DOT


class ScreenMap(QWidget):
    """모니터의 배치와 오버레이의 자리를 줄여 그린 그림. 오버레이를 어디에서 찾을지 알려 줌"""

    def __init__(self, area: Callable[[], QRect]):
        super().__init__()
        self._area = area   # 오버레이가 있는 자리를 알려 주는 함수
        self.setFixedHeight(_MAP_HEIGHT)
        self.setAccessibleName(tr("welcome_map"))

    def overlay_area(self) -> QRectF:
        """그림 안에서 오버레이의 자리"""
        return self._shrink(QRectF(self._area()))

    def _shrink(self, area: QRectF) -> QRectF:
        """화면의 좌표를 모든 모니터가 들어가는 크기로 줄임"""
        whole = QRectF(QGuiApplication.primaryScreen().virtualGeometry())
        scale = min(self.width() / whole.width(), self.height() / whole.height())
        shift = QPointF(self.width() - whole.width() * scale, self.height() - whole.height() * scale) / 2
        return QRectF((area.topLeft() - whole.topLeft()) * scale + shift, area.size() * scale)

    def paintEvent(self, _event):
        colors = theme.colors()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(colors.border))
        for screen in QGuiApplication.screens():
            p.drawRoundedRect(self._shrink(QRectF(screen.geometry())).adjusted(1, 1, -1, -1), 8, 8)
        p.setBrush(QColor(colors.accent))
        p.drawRoundedRect(self.overlay_area(), 4, 4)


class WelcomeDialog(FormDialog):
    """단계별 안내. 설정을 바꾸는 일은 모두 controller에 맡김"""

    def __init__(self, cfg: AppConfig, controller):
        super().__init__(tr("welcome_title"), tr("welcome_next"), width=_WIDTH)
        self._cfg = cfg
        self._ctrl = controller
        self._step = 0
        self._place: tuple | None = None   # 옮기기 전의 오버레이 자리와 크기
        self._pages = QStackedWidget()
        self._dots = _StepDots()
        self.body.addWidget(self._pages)
        self.buttons.insertWidget(0, self._dots)
        self.btn_cancel.clicked.disconnect()
        self.btn_cancel.clicked.connect(self._go_back)
        self._build_pages()
        I18n.instance().language_changed.connect(self._build_pages)
        self.finished.connect(self._leave)

    # ── 화면 ─────────────────────────────────────────────────────────────

    def _build_pages(self):
        """모든 단계를 지금 언어로 만듦 (언어를 바꾸면 다시 호출됨)"""
        self.setWindowTitle(tr("welcome_title"))
        self.apply_colors()   # 글꼴도 언어를 따름
        while self._pages.count():
            page = self._pages.widget(0)
            self._pages.removeWidget(page)
            page.deleteLater()
        for name in _STEPS:
            page = QWidget()
            column = QVBoxLayout(page)
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(16)
            texts = QVBoxLayout()
            texts.setSpacing(8)
            for label in (text_style(QLabel(tr(f"welcome_{name}_title")), "text", 20, strong=True),
                          text_style(QLabel(tr(f"welcome_{name}_body")), "secondary")):
                label.setWordWrap(True)
                texts.addWidget(label)
            column.addLayout(texts)
            getattr(self, f"_build_{name}")(column)
            column.addStretch()
            self._pages.addWidget(page)
        ignore_wheel(self)
        self._show_step()
        self.fit()

    def _build_listen(self, column: QVBoxLayout):
        """언어와 가사를 표시할 서비스"""
        language = SectionCard()
        self._cmb_language = QComboBox()
        self._cmb_language.setFixedWidth(160)
        for code, name in LANGUAGES.items():
            self._cmb_language.addItem(name, code)
        self._cmb_language.setCurrentIndex(self._cmb_language.findData(I18n.instance().current_language()))
        self._cmb_language.activated.connect(
            lambda _: self._ctrl.set_language(self._cmb_language.currentData()))
        language.add_row(tr("language_label"), self._cmb_language)
        column.addWidget(language)

        # 한 줄로 늘어놓으면 글자를 크게 쓰는 화면에서 창이 화면보다 높아짐
        cards = QHBoxLayout()
        cards.setSpacing(8)
        half = (len(SERVICES) + 1) // 2
        self._toggles = {}
        for names in (SERVICES[:half], SERVICES[half:]):
            card = SectionCard()
            for service in names:
                toggle = self._toggles[service] = ToggleSwitch(service in self._cfg.allowed_services)
                toggle.toggled.connect(self._on_services_changed)
                card.add_row(tr(f"service_{service}"), toggle)
            cards.addWidget(card)
        column.addLayout(cards)
        column.addWidget(note(tr("welcome_listen_web")))

    def _build_move(self, column: QVBoxLayout):
        """오버레이가 있는 자리, 옮겼는지, 잠겨 있는지"""
        self._map = ScreenMap(self._ctrl.overlay_area)
        self._lbl_move = text_style(QLabel(), "text")
        self._lbl_move.setWordWrap(True)
        card = SectionCard()
        card.add_widget(self._map)
        card.add_widget(self._lbl_move)
        column.addWidget(card)
        self.refresh_move()

    def _build_keys(self, column: QVBoxLayout):
        """자주 쓰는 단축키, 자동 실행, 설정을 여는 방법"""
        keys = SectionCard()
        taken = self._ctrl.unavailable_hotkeys()
        for action in _KEYS:
            key = QLabel(display_name(getattr(self._cfg.hotkeys, action)) or tr("hk_none"))
            key.setObjectName("keyCap")
            key.setAccessibleName(key.text())
            keys.add_row(tr(f"hk_{action}"), key, tr("welcome_key_taken") if action in taken else "")
        column.addWidget(keys)
        startup = SectionCard()
        self._toggle_startup = ToggleSwitch(self._cfg.launch_on_startup)
        self._toggle_startup.toggled.connect(self._ctrl.set_launch_on_startup)
        startup.add_row(tr("launch_on_startup"), self._toggle_startup)
        startup.add_note(note(tr("welcome_tray")))
        column.addWidget(startup)

    # ── 단계 이동 ────────────────────────────────────────────────────────

    def step(self) -> str:
        """보고 있는 단계의 이름"""
        return _STEPS[self._step]

    def _go(self, step: int):
        """다른 단계로 이동. 옮겨 보는 동안에만 오버레이의 잠금을 품"""
        moving = "move" in (self.step(), _STEPS[step]) and step != self._step
        self._step = step
        if moving:
            entering = self.step() == "move"
            self._place = self._overlay_place() if entering else None
            self._ctrl.guide_moving(entering)
            self.refresh_move()
        self._show_step()

    def _go_back(self):
        """첫 단계에서는 안내를 건너뜀"""
        if self._step == 0:
            self.reject()
        else:
            self._go(self._step - 1)

    def accept(self):
        """다음 단계로. 마지막이면 끝냄"""
        if self._step + 1 < len(_STEPS):
            self._go(self._step + 1)
        else:
            super().accept()

    def _leave(self, _result: int):
        """옮겨 보던 중에 닫아도 오버레이를 다시 잠금"""
        I18n.instance().language_changed.disconnect(self._build_pages)
        if self.step() == "move":
            self._ctrl.guide_moving(False)

    def _show_step(self):
        """단계에 맞는 화면과 버튼"""
        last = self._step == len(_STEPS) - 1
        self._pages.setCurrentIndex(self._step)
        self._dots.set_step(self._step)
        self.btn_cancel.setText(tr("welcome_back" if self._step else "welcome_skip"))
        self.btn_accept.setText(tr("welcome_finish" if last else "welcome_next"))
        self._check_services()

    # ── 동작 ─────────────────────────────────────────────────────────────

    def _on_services_changed(self, _checked: bool):
        self._ctrl.set_allowed_services([name for name, toggle in self._toggles.items() if toggle.isChecked()])
        self._check_services()

    def _check_services(self):
        """서비스를 모두 끄면 가사가 나오지 않으므로 넘어갈 수 없게 함"""
        self.btn_accept.setEnabled(self.step() != "listen" or bool(self._cfg.allowed_services))

    def _overlay_place(self) -> tuple:
        cfg = self._cfg.overlay
        return cfg.x, cfg.y, cfg.width, cfg.height

    def refresh_move(self):
        """오버레이를 옮기거나 잠갔을 때 호출 — 지금 상태를 알려 줌"""
        if self._cfg.overlay.click_through and self._place:   # 더블클릭하거나 단축키를 눌러 직접 잠금
            hotkey = display_name(self._cfg.hotkeys.lock_position) or tr("hk_none")
            text = tr("welcome_move_locked", hotkey=hotkey)
        elif self._place and self._place != self._overlay_place():
            text = tr("welcome_move_done")
        else:
            text = tr("welcome_move_waiting")
        self._lbl_move.setText(text)
        self._map.update()
