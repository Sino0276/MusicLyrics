"""가사 캐시 라이브러리 페이지 — 검색, 삭제, 재검색"""
import datetime

from PySide6.QtCore import Qt, QSize
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QSizePolicy,
)

from src.i18n import tr
from src.lyrics import cache as lyric_cache
from src.ui.theme import (
    ACCENT, ACCENT_BLUE, TEXT_PRIMARY, TEXT_SECONDARY, TEXT_DIM, BORDER, BG_CARD,
)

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
_SRC_COLOR = {
    "lrclib": ACCENT,
    "genius": "#FFA500",
    "azlyrics": ACCENT_BLUE,
    "local": "#BB86FC",
    "none": "rgba(255,90,90,0.85)",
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
        self._search.textChanged.connect(self._on_search_changed)
        tl.addWidget(self._search, 1)

        self._lbl_count = QLabel("")
        self._lbl_count.setStyleSheet(
            f"color: {TEXT_SECONDARY}; font-size: 11px; padding: 0 4px;"
        )
        tl.addWidget(self._lbl_count)

        btn_refresh = QPushButton(tr("lib_refresh"))
        btn_refresh.setFixedHeight(32)
        btn_refresh.clicked.connect(self.refresh)
        tl.addWidget(btn_refresh)

        btn_clear_failed = QPushButton(tr("lib_clear_failed"))
        btn_clear_failed.setFixedHeight(32)
        btn_clear_failed.setStyleSheet(
            "QPushButton { color: rgba(255,165,0,0.9); border-color: rgba(255,165,0,0.35); }"
            "QPushButton:hover { background: rgba(255,165,0,0.12); border-color: rgba(255,165,0,0.7); }"
        )
        btn_clear_failed.clicked.connect(self._on_clear_failed)
        tl.addWidget(btn_clear_failed)

        btn_clear = QPushButton(tr("lib_clear_all"))
        btn_clear.setFixedHeight(32)
        btn_clear.setStyleSheet(
            "QPushButton { color: rgba(255,90,90,0.85); border-color: rgba(255,90,90,0.35); }"
            "QPushButton:hover { background: rgba(255,90,90,0.12); border-color: rgba(255,90,90,0.7); }"
        )
        btn_clear.clicked.connect(self._on_clear_all)
        tl.addWidget(btn_clear)

        layout.addWidget(toolbar)

        # 재검색·직접 선택 결과 안내
        self._lbl_message = QLabel("")
        self._lbl_message.setWordWrap(True)
        self._lbl_message.setStyleSheet(f"color: {ACCENT_BLUE}; font-size: 11px;")
        self._lbl_message.hide()
        layout.addWidget(self._lbl_message)

        # 항목 리스트
        self._list = QListWidget()
        self._list.setSpacing(2)
        self._list.setStyleSheet(
            f"QListWidget {{ background: transparent; border: none; }}"
            f"QListWidget::item {{ background: {BG_CARD}; border: 1px solid {BORDER};"
            f" border-radius: 6px; padding: 0; margin: 1px 0; }}"
            f"QListWidget::item:hover {{ border-color: {ACCENT_BLUE}; }}"
        )
        layout.addWidget(self._list, 1)

    # ── 데이터 로드 ──────────────────────────────────────────────────────

    def refresh(self):
        """캐시 데이터 다시 로드"""
        self._on_search_changed(self._search.text())

    def _on_search_changed(self, text: str):
        rows = lyric_cache.list_all(text.strip())
        self._populate(rows)

    def _populate(self, rows: list[dict]):
        self._list.clear()
        for data in rows:
            self._add_row(data)
        total = lyric_cache.count()
        shown = len(rows)
        if self._search.text().strip():
            self._lbl_count.setText(f"{shown} / {total}")
        else:
            self._lbl_count.setText(tr("lib_count", n=total))

    def _add_row(self, data: dict):
        track_id = data["track_id"]
        parts = track_id.split("::", 1)
        artist = parts[0].title() if len(parts) > 1 else ""
        title = parts[1].title() if len(parts) > 1 else track_id

        row_w = self._make_row_widget(track_id, artist, title, data)

        item = QListWidgetItem()
        item.setSizeHint(QSize(0, 52))
        item.setFlags(item.flags() & ~Qt.ItemIsSelectable)
        self._list.addItem(item)
        self._list.setItemWidget(item, row_w)

    def _make_row_widget(
        self, track_id: str, artist: str, title: str, data: dict
    ) -> QWidget:
        w = QWidget()
        w.setStyleSheet("background: transparent;")
        hl = QHBoxLayout(w)
        hl.setContentsMargins(12, 4, 8, 4)
        hl.setSpacing(10)

        # 제목 + 아티스트 (가변 영역)
        text_w = QWidget()
        text_w.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        tvl = QVBoxLayout(text_w)
        tvl.setContentsMargins(0, 0, 0, 0)
        tvl.setSpacing(1)
        lbl_title = QLabel(title)
        lbl_title.setStyleSheet(
            f"color: {TEXT_PRIMARY}; font-size: 12px; font-weight: 500;"
        )
        lbl_artist = QLabel(artist)
        lbl_artist.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 11px;")
        tvl.addWidget(lbl_title)
        tvl.addWidget(lbl_artist)
        hl.addWidget(text_w, 1)

        # 직접 고른 가사 표시
        if data["chosen"]:
            lbl_chosen = QLabel(tr("lib_chosen"))
            lbl_chosen.setStyleSheet(f"color: {ACCENT_BLUE}; font-size: 10px; font-weight: bold;")
            hl.addWidget(lbl_chosen)

        # 소스 뱃지
        source = data["source"]
        lbl_src = QLabel(SOURCE_LABELS.get(source, source))
        lbl_src.setFixedWidth(64)
        lbl_src.setAlignment(Qt.AlignCenter)
        lbl_src.setStyleSheet(
            f"color: {_SRC_COLOR.get(source, TEXT_SECONDARY)}; font-size: 10px; font-weight: bold;"
        )
        hl.addWidget(lbl_src)

        # 가사 유형
        if data["has_lrc"]:
            type_str, type_color = tr("lib_type_synced"), ACCENT
        elif data["has_plain"]:
            type_str, type_color = tr("lib_type_plain"), TEXT_SECONDARY
        else:
            type_str, type_color = tr("lib_type_none"), "rgba(255,90,90,0.8)"
        lbl_type = QLabel(type_str)
        lbl_type.setFixedWidth(34)
        lbl_type.setAlignment(Qt.AlignCenter)
        lbl_type.setStyleSheet(f"color: {type_color}; font-size: 10px;")
        hl.addWidget(lbl_type)

        # 저장 날짜
        date_str = datetime.datetime.fromtimestamp(data["fetched_at"]).strftime("%m/%d")
        lbl_date = QLabel(date_str)
        lbl_date.setFixedWidth(34)
        lbl_date.setAlignment(Qt.AlignCenter)
        lbl_date.setStyleSheet(f"color: {TEXT_DIM}; font-size: 10px;")
        hl.addWidget(lbl_date)

        # 가사 고르기 버튼
        btn_pick = QPushButton(tr("picker_open"))
        btn_pick.setFixedHeight(26)
        btn_pick.setStyleSheet("QPushButton { padding: 0 10px; font-size: 11px; }")
        btn_pick.clicked.connect(lambda _, tid=track_id: self._on_pick(tid))
        hl.addWidget(btn_pick)

        # 삭제 버튼
        btn_del = QPushButton(tr("lib_delete"))
        btn_del.setFixedSize(42, 26)
        btn_del.setStyleSheet(
            "QPushButton { padding: 0; font-size: 11px;"
            " color: rgba(255,90,90,0.8); border-color: rgba(255,90,90,0.3); }"
            "QPushButton:hover { background: rgba(255,90,90,0.15); }"
        )
        btn_del.clicked.connect(lambda _, tid=track_id: self._on_delete(tid))
        hl.addWidget(btn_del)

        # 재검색 버튼 — 현재 재생 중인 트랙은 강조
        is_current = (track_id == self._current_track_id)
        btn_ref = QPushButton(tr("lib_refetch"))
        btn_ref.setFixedSize(54, 26)
        if is_current:
            btn_ref.setStyleSheet(
                f"QPushButton {{ padding: 0; font-size: 11px;"
                f" color: #0d1117; background: {ACCENT_BLUE}; border: none; font-weight: bold; }}"
                f"QPushButton:hover {{ background: #79b8ff; }}"
            )
        else:
            btn_ref.setStyleSheet("QPushButton { padding: 0; font-size: 11px; }")
        btn_ref.clicked.connect(lambda _, tid=track_id, chosen=data["chosen"]: self._on_refetch(tid, chosen))
        hl.addWidget(btn_ref)

        return w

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
        self._current_track_id = track_id
