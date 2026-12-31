"""가사를 직접 고르는 창 — 후보 검색, 미리 보기, 선택"""
from PySide6.QtCore import QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QGuiApplication
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QPlainTextEdit, QPushButton, QSplitter, QStyledItemDelegate, QVBoxLayout,
)

from src.i18n import tr
from src.lyrics.candidates import (
    SOURCES, CandidateSearch, FoundLyrics, Query, default_queries, sort_found,
)
from src.lyrics.lrc_parser import parse_lrc
from src.media.base import TrackInfo
from src.ui import fonts, theme
from src.ui.library import source_name
from src.ui.widgets import show_name, text_style

_ROW_HEIGHT = 56


def format_time(seconds: float) -> str:
    """초 → 분:초"""
    minutes, rest = divmod(round(seconds), 60)
    return f"{minutes}:{rest:02}"


def preview_text(lyrics: dict) -> str:
    """미리 보기 내용. 싱크 가사는 줄마다 시각을 함께 표시"""
    lines = parse_lrc(lyrics["lrc_text"] or "")
    if lines:
        return "\n".join(f"{format_time(l.time_ms / 1000)}   {l.text}" for l in lines)
    return lyrics["plain_text"] or ""


class _CandidateDelegate(QStyledItemDelegate):
    """후보 한 줄. 첫 줄(제목)은 또렷하게, 둘째 줄(가수와 가사 정보)은 작고 흐리게 그림"""

    def sizeHint(self, _option, _index) -> QSize:
        return QSize(0, _ROW_HEIGHT)

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        option.text = ""   # 바탕만 기본 방식으로 칠하고 글자는 paint에서 그림

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        colors = theme.colors()
        area = option.rect.adjusted(12, 8, -12, -8)
        title, _, details = index.data().partition("\n")
        painter.save()
        font = QFont(option.font)
        for text, color, size, y in ((title, colors.text, 14, 0), (details, colors.secondary, 12, 20)):
            font.setPixelSize(size)
            painter.setFont(fonts.for_text(font, text))
            painter.setPen(QColor(color))
            line = QRect(area.x(), area.y() + y, area.width(), 20)
            painter.drawText(line, Qt.AlignLeft | Qt.AlignVCenter,
                             painter.fontMetrics().elidedText(text, Qt.ElideRight, line.width()))
        painter.restore()


class LyricsPicker(QDialog):
    """한 곡의 가사 후보를 찾아 보여 주고, 고른 가사를 picked로 알림"""

    picked = Signal(str, dict)   # track_id, {"lrc_text", "plain_text", "source"}

    def __init__(self, search: CandidateSearch, track: TrackInfo, sources: list[str], parent=None):
        super().__init__(parent)
        self._search = search
        self._track = track
        self._sources = [s for s in sources if s in SOURCES]
        self._number = 0                                   # 화면에 표시 중인 검색의 번호
        self._waiting: set[str] = set()                    # 아직 응답하지 않은 소스
        self._unavailable: list[str] = []                  # 접속하지 못한 소스
        self._found: dict[str, list[FoundLyrics]] = {}     # 소스별 후보
        self._lyrics: dict[FoundLyrics, dict | None] = {}  # 받아 온 가사 (None이면 받지 못함)

        self._build_ui()
        search.found.connect(self._on_found)
        search.failed.connect(self._on_failed)
        search.loaded.connect(self._on_loaded)
        self._start(default_queries(track))

    def bring_to_front(self):
        """창을 보여 줌. 단축키로 열면 Windows가 다른 창 뒤에 둘 수 있어 항상 위로 띄움"""
        self.show()
        self.raise_()
        self.activateWindow()

    def _move_to_cursor_screen(self):
        """마우스가 있는 모니터의 가운데로 이동"""
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        frame = self.frameGeometry()
        frame.moveCenter(screen.availableGeometry().center())
        self.move(frame.topLeft())

    @property
    def track_id(self) -> str:
        return self._track.track_id()

    def apply_colors(self):
        """관리 창과 같은 테마 색을 적용"""
        self.setStyleSheet(theme.stylesheet())
        theme.paint_title_bar(self)

    # ── UI 구성 ──────────────────────────────────────────────────────────

    def _build_ui(self):
        self.setWindowTitle(tr("picker_title"))
        self.setWindowFlag(Qt.WindowStaysOnTopHint)
        self.apply_colors()   # 창 종류를 바꾸면 창이 새로 만들어지므로 그 뒤에 칠함
        self.resize(864, 560)
        self._move_to_cursor_screen()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(16)

        lbl_title = QLabel()
        lbl_title.setObjectName("songTitle")
        length = format_time(self._track.duration) if self._track.duration > 0 else ""
        lbl_artist = text_style(QLabel(), "secondary")
        for label, text in ((lbl_title, self._track.title),
                            (lbl_artist, " · ".join(filter(None, (self._track.artist, length))))):
            label.setTextFormat(Qt.PlainText)
            label.setWordWrap(True)
            show_name(label, text)
        names = QVBoxLayout()
        names.setSpacing(4)
        names.addWidget(lbl_title)
        names.addWidget(lbl_artist)
        layout.addLayout(names)

        # 검색어
        artist, title = default_queries(self._track)[0]
        self._edit_title = QLineEdit(title)
        self._edit_title.setPlaceholderText(tr("picker_song"))
        self._edit_artist = QLineEdit(artist)
        self._edit_artist.setPlaceholderText(tr("picker_artist"))
        self._btn_search = QPushButton(tr("picker_search"))
        self._btn_search.setDefault(True)   # 입력칸에서 Enter로 검색
        self._btn_search.clicked.connect(self._on_search_clicked)
        row = QHBoxLayout()
        row.addWidget(self._edit_title, 3)
        row.addWidget(self._edit_artist, 2)
        row.addWidget(self._btn_search)
        layout.addLayout(row)

        # 후보 목록 | 미리 보기
        self._list = QListWidget()
        self._list.setObjectName("candidateList")
        self._list.setItemDelegate(_CandidateDelegate(self._list))
        self._list.currentItemChanged.connect(self._on_selected)
        self._preview = QPlainTextEdit()
        self._preview.setReadOnly(True)
        self._preview.setPlaceholderText(tr("picker_preview_hint"))
        self._preview.setObjectName("lyricsPreview")
        splitter = QSplitter()
        splitter.setHandleWidth(16)
        splitter.addWidget(self._list)
        splitter.addWidget(self._preview)
        splitter.setSizes([416, 384])
        splitter.setChildrenCollapsible(False)
        layout.addWidget(splitter, 1)

        # 상태 + 버튼
        self._lbl_status = text_style(QLabel(""), "secondary", 12)
        self._lbl_status.setWordWrap(True)
        btn_close = QPushButton(tr("picker_close"))
        btn_close.setAutoDefault(False)
        btn_close.clicked.connect(self.reject)
        self._btn_use = QPushButton(tr("picker_use"))
        self._btn_use.setObjectName("primaryBtn")
        self._btn_use.setAutoDefault(False)
        self._btn_use.clicked.connect(self._on_use_clicked)
        row = QHBoxLayout()
        row.addWidget(self._lbl_status, 1)
        row.addWidget(btn_close)
        row.addWidget(self._btn_use)
        layout.addLayout(row)

    # ── 검색 ─────────────────────────────────────────────────────────────

    def _start(self, queries: list[Query]):
        """이전 후보를 비우고 새로 검색"""
        self._found.clear()
        self._lyrics.clear()
        self._unavailable.clear()
        self._waiting = set(self._sources)
        self._list.blockSignals(True)
        self._list.clear()
        self._list.blockSignals(False)
        self._number = self._search.start(queries, self._sources)
        self._show_found()

    def _on_search_clicked(self):
        """입력한 검색어로 검색. 기본 검색어 그대로면 제목 속 원곡 정보로도 함께 검색"""
        query = (self._edit_artist.text().strip(), self._edit_title.text().strip())
        if not any(query):
            return
        defaults = default_queries(self._track)
        self._start(defaults if query == defaults[0] else [query])

    def _on_found(self, number: int, source: str, found: list):
        if number == self._number:
            self._found[source] = found
            self._waiting.discard(source)
            self._show_found()

    def _on_failed(self, number: int, source: str):
        if number == self._number:
            self._unavailable.append(source)
            self._waiting.discard(source)
            self._show_status()

    # ── 후보 목록 ────────────────────────────────────────────────────────

    def _show_found(self):
        """소스가 응답할 때마다 다시 정렬. 고르던 후보는 선택을 유지"""
        selected = self._selected()
        found = sort_found((f for s in self._sources for f in self._found.get(s, [])), self._track)
        self._list.blockSignals(True)
        self._list.clear()
        for f in found:
            item = QListWidgetItem(self._describe(f))
            item.setData(Qt.UserRole, f)
            item.setToolTip(item.text())   # 긴 제목은 줄여서 표시하므로
            self._list.addItem(item)
            if f is selected:
                self._list.setCurrentItem(item)
        self._list.blockSignals(False)
        self._show_status()
        self._show_preview()

    def _describe(self, found: FoundLyrics) -> str:
        """후보 한 줄: 제목 / 가수 · 길이 · 소스 · 싱크 여부"""
        if found in self._lyrics:
            lyrics = self._lyrics[found]
        else:   # 검색 결과에 가사가 들어 있는 소스는 받기 전에도 알 수 있음
            lyrics = found.candidate.data if isinstance(found.candidate.data, dict) else {}
        if lyrics is None:
            sync = tr("picker_no_lyrics")
        elif not lyrics:
            sync = tr("picker_sync_unknown")
        else:
            sync = tr("lib_type_synced" if lyrics["lrc_text"] else "lib_type_plain")
        length = format_time(found.duration) if found.duration > 0 else "–"
        source = source_name(found.source)
        return f"{found.title}\n{found.artist} · {length} · {source} · {sync}"

    def _show_status(self):
        """찾은 개수와 응답하지 않은 소스 안내"""
        count = self._list.count()
        if self._waiting:
            text = tr("picker_searching")
        elif count:
            text = tr("picker_count", n=count)
        else:
            text = tr("picker_nothing")
        if self._unavailable:
            names = ", ".join(source_name(s) for s in self._unavailable)
            text += "  " + tr("picker_unavailable", names=names)
        self._lbl_status.setText(text)

    # ── 미리 보기와 선택 ─────────────────────────────────────────────────

    def _selected(self) -> FoundLyrics | None:
        item = self._list.currentItem()
        return item.data(Qt.UserRole) if item else None

    def _on_selected(self, *_):
        """처음 고른 후보면 가사를 받아 옴"""
        selected = self._selected()
        if selected and self._lyrics.get(selected) is None:
            self._lyrics.pop(selected, None)   # 받지 못했던 후보는 다시 시도
            self._search.load(selected)
        self._show_preview()

    def _on_loaded(self, found: FoundLyrics, lyrics: dict | None):
        for row in range(self._list.count()):
            item = self._list.item(row)
            if item.data(Qt.UserRole) is found:
                self._lyrics[found] = lyrics
                item.setText(self._describe(found))
        self._show_preview()

    def _show_preview(self):
        """고른 후보의 가사를 표시. 가사를 받은 뒤에만 사용할 수 있음"""
        selected = self._selected()
        lyrics = self._lyrics.get(selected)
        if lyrics:
            text = preview_text(lyrics)
        elif selected is None:
            text = ""
        else:
            text = tr("picker_load_failed" if selected in self._lyrics else "picker_loading")
        if text != self._preview.toPlainText():
            self._preview.setPlainText(text)
        self._btn_use.setEnabled(bool(lyrics))

    def _on_use_clicked(self):
        lyrics = self._lyrics.get(self._selected())
        if lyrics:
            self.picked.emit(self._track.track_id(), lyrics)
            self.accept()
