"""재생 중인 곡 — 앨범 그림과 가사가 있는 화면, 왼쪽 메뉴 아래의 작은 표시"""
from PySide6.QtCore import QEvent, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import QAbstractButton, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from src.i18n import tr
from src.ui import fonts, theme
from src.ui.lyrics_view import LyricsView
from src.ui.playback_bar import PlaybackBar
from src.ui.widgets import PAGE_MARGIN, AlbumArt, IconButton, LabeledButton, show_name, text_style

_ART_RATIO = 0.36            # 화면 너비에서 앨범 그림이 차지하는 비율
_ART_SIZES = (240, 280)      # 앨범 그림의 가장 작은 크기와 큰 크기. 아래의 버튼 한 줄(236)보다 좁으면 안 됨
_WIDE_MARGIN = 64            # 넓은 창에서 앨범 그림 왼쪽의 여백
_WIDE_FROM = 680             # 이 너비부터 넓은 창으로 봄
_EDGE_RATIO = 1 / 12         # 화면 높이에서 위아래 여백이 차지하는 비율
_ART_SHORT = 64              # 낮은 창에 긴 제목까지 있을 때 줄일 수 있는 크기
_MINI_ART = 56
_MINI_PADDING = 12
_MINI_TITLE, _MINI_DETAIL = (16, 24), (14, 20)   # 글자 크기와 줄 높이


class NowPlayingPage(QWidget):
    """왼쪽에 곡 정보와 버튼, 오른쪽에 전체 가사"""
    shown = Signal()   # 다른 화면에서 넘어왔거나, 닫거나 최소화했던 창을 다시 엶

    def __init__(self, lyrics_view: LyricsView, parent=None):
        super().__init__(parent)
        self.art = AlbumArt(_ART_SIZES[0], radius=12)
        self.lbl_title = QLabel()
        self.lbl_title.setObjectName("songTitle")
        self.lbl_artist = text_style(QLabel(), "secondary", 14)
        self.lbl_status = text_style(QLabel(), "secondary", 12)
        # 재생 중인 곡이 있을 때만 보이는 버튼
        self.playback = PlaybackBar()
        self.playback.hide()
        self.btn_pick = IconButton("choose", "", icon_size=18, filled=True)
        self.btn_retranslate = IconButton("translate", "", icon_size=18, filled=True)
        self.btn_undo_sync = LabeledButton("undo")   # 줄을 더블클릭해 싱크를 맞춘 뒤에만 보임
        lyrics_view.pick_lines_changed.connect(self._on_pick_lines_changed)

        self._info = QWidget()
        column = QVBoxLayout(self._info)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(4)
        column.addStretch(1)
        column.addWidget(self.art)
        column.addSpacing(12)   # 줄 사이 간격 4와 합쳐 16
        for label in (self.lbl_title, self.lbl_artist, self.lbl_status):
            label.setTextFormat(Qt.PlainText)
            label.setWordWrap(True)
        for button in (self.btn_pick, self.btn_retranslate, self.btn_undo_sync):
            button.hide()
        column.addWidget(self.lbl_title)
        column.addWidget(self.lbl_artist)
        column.addSpacing(12)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addWidget(self.btn_pick)
        buttons.addWidget(self.btn_retranslate)
        buttons.addSpacing(8)
        buttons.addWidget(self.playback)
        buttons.addStretch()
        column.addLayout(buttons)
        kept = self.lbl_status.sizePolicy()
        kept.setRetainSizeWhenHidden(True)
        self.lbl_status.setSizePolicy(kept)
        # 잠시 보이는 것은 남는 자리에 두어, 나타나거나 사라져도 위의 그림과 버튼이 움직이지 않게 함
        extra = QWidget()
        below = QVBoxLayout(extra)
        below.setContentsMargins(0, 8, 0, 0)
        below.setSpacing(8)
        below.addWidget(self.lbl_status)
        below.addWidget(self.btn_undo_sync, 0, Qt.AlignLeft)
        below.addStretch()
        column.addWidget(extra, 1)

        layout = QHBoxLayout(self)
        layout.setSpacing(PAGE_MARGIN)
        layout.addWidget(self._info)
        layout.addWidget(lyrics_view, 1)
        self.retranslate()

    def _on_pick_lines_changed(self, _enabled: bool):
        """가사가 바뀌었을 때. 이전 가사에 맞춘 싱크는 되돌릴 수 없게 함"""
        self.btn_undo_sync.hide()

    def retranslate(self):
        """언어를 바꿨을 때 버튼 문구 갱신"""
        self.playback.retranslate()
        self.btn_pick.set_name(tr("picker_open"))
        self.btn_retranslate.set_name(tr("retranslate"))
        self.btn_undo_sync.setText(tr("sync_undo"))

    def show_track(self, title: str, artist: str, playing: bool):
        """곡 정보 표시. playing이 False면 표시할 곡이 없는 상태"""
        show_name(self.lbl_title, title)
        show_name(self.lbl_artist, artist)
        self.lbl_artist.setVisible(bool(artist))
        self.playback.setVisible(playing)
        self.btn_pick.setVisible(playing)
        self.btn_retranslate.setVisible(playing)

    def showEvent(self, event):
        super().showEvent(event)
        self.shown.emit()

    def event(self, event) -> bool:
        """제목의 길이나 보이는 버튼이 달라졌을 때도 앨범 그림의 크기를 다시 정함"""
        if event.type() == QEvent.LayoutRequest:
            self._fit_art()
        return super().event(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        left = _WIDE_MARGIN if self.width() >= _WIDE_FROM else PAGE_MARGIN
        edge = max(24, min(_WIDE_MARGIN, round(self.height() * _EDGE_RATIO / 8) * 8))
        self.layout().setContentsMargins(left, edge, PAGE_MARGIN, edge)
        self._fit_art()

    def _fit_art(self):
        """창이 넓으면 앨범 그림도 크게 하고, 높이가 모자라면 글과 겹치지 않게 그림만 줄임"""
        smallest, largest = _ART_SIZES
        width = max(smallest, min(largest, round(self.width() * _ART_RATIO / 8) * 8))
        self._info.setFixedWidth(width)
        margins = self.layout().contentsMargins()
        others = self._info.layout().totalHeightForWidth(width) - self.art.height()
        room = (self.height() - margins.top() - margins.bottom() - others) // 8 * 8
        side = max(_ART_SHORT, min(width, room))
        if side != self.art.width():
            self.art.setFixedSize(side, side)
            self._info.layout().activate()   # 나머지를 바로 옮겨 잠깐이라도 겹치지 않게 함


class MiniPlayer(QAbstractButton):
    """왼쪽 메뉴 아래의 곡 정보. 누르면 재생 중인 곡 화면으로 이동"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._title = self._detail = ""
        self.setFixedHeight(_MINI_ART + 2 * _MINI_PADDING)
        self.setCursor(Qt.PointingHandCursor)
        self.art = AlbumArt(_MINI_ART, radius=8, parent=self)
        self.art.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.art.move(_MINI_PADDING, _MINI_PADDING)

    def show_text(self, title: str, detail: str):
        """곡 제목과 가수. 곡이 없으면 안내와 그 이유"""
        self._title, self._detail = title, detail
        text = " · ".join(filter(None, (title, detail)))
        self.setAccessibleName(text)
        self.setToolTip(text)   # 긴 제목은 줄여서 표시하므로
        self.update()

    def paintEvent(self, _event):
        colors = theme.colors()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        fill = QColor(colors.text)
        fill.setAlphaF(0.16 if self.isDown() else 0.10 if self.underMouse() or self.hasFocus() else 0.05)
        p.setPen(Qt.NoPen)
        p.setBrush(fill)
        p.drawRoundedRect(QRectF(self.rect()), 12, 12)
        x = _MINI_ART + 2 * _MINI_PADDING
        width = self.width() - x - _MINI_PADDING
        rows = [(self._title, colors.text, QFont.DemiBold, *_MINI_TITLE)]
        if self._detail:
            rows.append((self._detail, colors.secondary, QFont.Normal, *_MINI_DETAIL))
        y = (self.height() - sum(height for *_, height in rows)) / 2
        for text, color, weight, size, height in rows:
            font = QFont(self.font())
            font.setPixelSize(size)
            font.setWeight(weight)
            p.setFont(fonts.for_text(font, text))
            p.setPen(QColor(color))
            p.drawText(QRectF(x, y, width, height), Qt.AlignLeft | Qt.AlignVCenter,
                       p.fontMetrics().elidedText(text, Qt.ElideRight, width))
            y += height
