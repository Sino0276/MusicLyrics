"""가사 캐시 라이브러리 페이지 — 검색, 삭제, 재검색"""
import datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QLineEdit, QMessageBox, QSizePolicy,
)

from src.i18n import tr
from src.lyrics import cache as lyric_cache
from src.media.base import TrackInfo
from src.ui.lazy_list import LazyRowList
from src.ui.widgets import text_style

_ROW_HEIGHT = 52

# 소스의 짧은 이름 (가사 고르기 창과 함께 사용)
SOURCE_LABELS = {
    "lrclib": "LRCLIB",
    "netease": "NetEase",
    "musixmatch": "Musixmatch",
    "genius": "Genius",
    "azlyrics": "AZL",
    "local": "로컬",
    "none": "실패",
}
_SOURCE_TONES = {
    "lrclib": "accent",
    "genius": "warning",
    "azlyrics": "link",
    "local": "special",
    "none": "danger",
}


def confirm_refetch_chosen(parent: QWidget | None = None) -> bool:
    """직접 고른 가사를 다시 검색해도 되는지 확인"""
    return QMessageBox.question(
        parent, tr("lib_confirm_title"), tr("lib_confirm_refetch_chosen"),
        QMessageBox.Yes | QMessageBox.No) == QMessageBox.Yes


class LibraryPage(QWidget):
    """캐시된 가사 목록 조회·삭제·재검색 페이지"""

    def __init__(self, controller=None, parent=None):
        super().__init__(parent)
        self._ctrl = controller
        self._current_track_id: str | None = None
        self._rows: list[dict] = []   # 저장된 전체 목록
        self._build_ui()

    # ── UI 구성 ──────────────────────────────────────────────────────────

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(10)

        # 상단 툴바
        toolbar = QWidget()
        tl = QHBoxLayout(toolbar)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.setSpacing(8)

        self._search = QLineEdit()
        self._search.setPlaceholderText(tr("lib_search_placeholder"))
        self._search.textChanged.connect(lambda _: self._show_rows())
        tl.addWidget(self._search, 1)

        self._lbl_count = text_style(QLabel(""), "secondary", 11)
        tl.addWidget(self._lbl_count)

        btn_refresh = QPushButton(tr("lib_refresh"))
        btn_refresh.setFixedHeight(32)
        btn_refresh.clicked.connect(self.refresh)
        tl.addWidget(btn_refresh)

        btn_clear_failed = QPushButton(tr("lib_clear_failed"))
        btn_clear_failed.setFixedHeight(32)
        text_style(btn_clear_failed, "warning")
        btn_clear_failed.clicked.connect(self._on_clear_failed)
        tl.addWidget(btn_clear_failed)

        btn_clear = QPushButton(tr("lib_clear_all"))
        btn_clear.setFixedHeight(32)
        text_style(btn_clear, "danger")
        btn_clear.clicked.connect(self._on_clear_all)
        tl.addWidget(btn_clear)

        layout.addWidget(toolbar)

        # 재검색·직접 선택 결과 안내
        self._lbl_message = text_style(QLabel(""), "link", 11)
        self._lbl_message.setWordWrap(True)
        self._lbl_message.hide()
        layout.addWidget(self._lbl_message)

        # 항목 리스트
        self._list = LazyRowList(self._make_row_widget, _ROW_HEIGHT)
        self._list.setObjectName("libraryList")
        layout.addWidget(self._list, 1)

    # ── 데이터 로드 ──────────────────────────────────────────────────────

    def refresh(self):
        """저장된 목록을 다시 읽음. 보고 있던 위치는 유지"""
        self._rows = lyric_cache.list_all()
        for data in self._rows:
            data["search_key"] = data["track_id"].replace("::", " ").casefold()
        self._show_rows(keep_position=True)

    def _show_rows(self, keep_position: bool = False):
        """검색어의 단어가 제목이나 가수에 모두 들어 있는 곡만 표시 (단어 순서는 상관없음)"""
        words = self._search.text().casefold().split()
        rows = [data for data in self._rows if all(word in data["search_key"] for word in words)]
        self._list.set_rows(rows, keep_position)
        total = len(self._rows)
        self._lbl_count.setText(f"{len(rows)} / {total}" if words else tr("lib_count", n=total))

    def _make_row_widget(self, data: dict) -> QWidget:
        """곡 하나의 줄 — 제목, 가수, 가사 정보, 버튼"""
        track_id = data["track_id"]
        track = TrackInfo.from_track_id(track_id)
        artist, title = track.artist.title(), track.title.title()

        w = QWidget()
        hl = QHBoxLayout(w)
        hl.setContentsMargins(12, 4, 8, 4)
        hl.setSpacing(10)

        # 제목 + 아티스트 (가변 영역)
        text_w = QWidget()
        text_w.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        tvl = QVBoxLayout(text_w)
        tvl.setContentsMargins(0, 0, 0, 0)
        tvl.setSpacing(1)
        tvl.addWidget(text_style(QLabel(title), "text", 12))
        tvl.addWidget(text_style(QLabel(artist), "secondary", 11))
        hl.addWidget(text_w, 1)

        # 직접 고른 가사 표시
        if data["chosen"]:
            hl.addWidget(text_style(QLabel(tr("lib_chosen")), "link", 10, strong=True))

        # 소스 뱃지
        source = data["source"]
        lbl_src = text_style(
            QLabel(SOURCE_LABELS.get(source, source)), _SOURCE_TONES.get(source, "secondary"), 10, strong=True)
        lbl_src.setFixedWidth(64)
        lbl_src.setAlignment(Qt.AlignCenter)
        hl.addWidget(lbl_src)

        # 가사 유형
        if data["has_lrc"]:
            type_str, tone = tr("lib_type_synced"), "accent"
        elif data["has_plain"]:
            type_str, tone = tr("lib_type_plain"), "secondary"
        else:
            type_str, tone = tr("lib_type_none"), "danger"
        lbl_type = text_style(QLabel(type_str), tone, 10)
        lbl_type.setFixedWidth(34)
        lbl_type.setAlignment(Qt.AlignCenter)
        hl.addWidget(lbl_type)

        # 저장 날짜
        date_str = datetime.datetime.fromtimestamp(data["fetched_at"]).strftime("%m/%d")
        lbl_date = text_style(QLabel(date_str), "dim", 10)
        lbl_date.setFixedWidth(34)
        lbl_date.setAlignment(Qt.AlignCenter)
        hl.addWidget(lbl_date)

        # 가사 고르기 버튼
        btn_pick = self._row_button("picker_open")
        btn_pick.setFixedHeight(26)
        btn_pick.clicked.connect(lambda _, tid=track_id: self._on_pick(tid))
        hl.addWidget(btn_pick)

        # 삭제 버튼
        btn_del = self._row_button("lib_delete", "danger")
        btn_del.setFixedSize(42, 26)
        btn_del.clicked.connect(lambda _, tid=track_id: self._on_delete(tid))
        hl.addWidget(btn_del)

        # 재검색 버튼 — 현재 재생 중인 트랙은 강조
        btn_ref = self._row_button("lib_refetch")
        btn_ref.setFixedSize(54, 26)
        if track_id == self._current_track_id:
            btn_ref.setObjectName("primaryBtn")
        btn_ref.clicked.connect(lambda _, tid=track_id, chosen=data["chosen"]: self._on_refetch(tid, chosen))
        hl.addWidget(btn_ref)

        return w

    @staticmethod
    def _row_button(key: str, tone: str = "text") -> QPushButton:
        """줄에 넣는 작은 버튼"""
        button = text_style(QPushButton(tr(key)), tone, 11)
        button.setProperty("compact", True)
        return button

    # ── 액션 ─────────────────────────────────────────────────────────────

    def _on_delete(self, track_id: str):
        """캐시 항목 삭제 후 목록 갱신"""
        if self._ctrl:
            self._ctrl.delete_cache_entry(track_id)
        self.refresh()

    def _on_pick(self, track_id: str):
        """가사 고르기 창 열기"""
        if self._ctrl:
            self._ctrl.open_lyrics_picker(track_id)

    def _on_refetch(self, track_id: str, chosen: bool):
        """다시 검색. 직접 고른 가사는 바뀔 수 있음을 먼저 확인"""
        if chosen and not confirm_refetch_chosen(self):
            return
        if self._ctrl:
            self._ctrl.force_refetch_track(track_id)

    def _on_clear_all(self):
        """전체 캐시 초기화 (확인 다이얼로그 후)"""
        reply = QMessageBox.question(
            self, tr("lib_confirm_title"), tr("lib_confirm_clear"),
            QMessageBox.Yes | QMessageBox.No,
        )
        if reply == QMessageBox.Yes:
            lyric_cache.clear_all()
            self.refresh()

    def _on_clear_failed(self):
        """검색 실패(source="none") 캐시만 삭제 (확인 다이얼로그 후)"""
        reply = QMessageBox.question(
            self, tr("lib_confirm_title"), tr("lib_confirm_clear_failed"),
            QMessageBox.Yes | QMessageBox.No,
        )
        if reply == QMessageBox.Yes:
            lyric_cache.clear_failed()
            self.refresh()

    # ── 공개 API ─────────────────────────────────────────────────────────

    def show_message(self, text: str):
        """목록 위에 결과 안내를 표시"""
        self._lbl_message.setText(text)
        self._lbl_message.setVisible(bool(text))

    def set_current_track_id(self, track_id: str | None):
        """현재 재생 중인 트랙 ID 갱신 — 재검색 버튼 강조에 사용"""
        if track_id != self._current_track_id:
            self._current_track_id = track_id
            self._list.refresh_widgets()
