"""가사 캐시 라이브러리 페이지 — 검색, 삭제, 재검색"""
import datetime
import logging
from typing import Callable

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QVBoxLayout, QWidget

from src.i18n import tr
from src.log import describe
from src.lyrics import cache as lyric_cache
from src.media.base import TrackInfo
from src.ui import dialogs
from src.ui.lazy_list import LazyRowList
from src.ui.menu import PopupMenu
from src.ui.widgets import PAGE_MARGIN, IconButton, note, page_title, show_name, text_style

log = logging.getLogger(__name__)

_ROW_HEIGHT = 56
_ROW_PADDING = 12   # 줄의 안쪽 여백. 목록의 바깥 여백에서 이만큼 빼서 제목과 글자의 왼쪽 끝을 맞춤
_ROW_END = 8

_SOURCE_NAMES = {
    "lrclib": "LRCLIB",
    "netease": "NetEase",
    # 이제 검색하지 않지만, 예전에 저장한 곡에 표시
    "musixmatch": "Musixmatch",
    "genius": "Genius",
    "azlyrics": "AZLyrics",
}


def source_name(source: str) -> str:
    """소스의 짧은 이름 (가사 고르기 창과 함께 사용)"""
    return tr("lib_source_local") if source == "local" else _SOURCE_NAMES.get(source, source)


def confirm_refetch_chosen(parent: QWidget | None = None) -> bool:
    """직접 고른 가사를 다시 검색해도 되는지 확인"""
    return dialogs.confirm(parent, tr("lib_refetch"), tr("lib_confirm_refetch_chosen"), tr("lib_refetch"),
                           tr("lib_confirm_refetch_chosen_details"))


def confirm_delete_chosen(parent: QWidget | None = None) -> bool:
    """직접 고른 가사를 지워도 되는지 확인"""
    return dialogs.confirm(parent, tr("lib_delete"), tr("lib_confirm_delete_chosen"), tr("lib_clear_accept"),
                           tr("lib_confirm_delete_chosen_details"), danger=True)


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
        layout = QVBoxLayout()
        layout.setContentsMargins(PAGE_MARGIN, 24, PAGE_MARGIN, 0)
        layout.setSpacing(16)

        # 제목과 저장된 곡 수
        heading = QHBoxLayout()
        heading.addWidget(page_title(tr("nav_library")))
        heading.addStretch()
        self._lbl_count = text_style(QLabel(""), "secondary", 12)
        heading.addWidget(self._lbl_count, 0, Qt.AlignBottom)
        layout.addLayout(heading)

        # 검색칸. 자주 쓰지 않고 되돌릴 수 없는 삭제는 메뉴 안에 둠
        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)
        self._search = QLineEdit()
        self._search.setPlaceholderText(tr("lib_search_placeholder"))
        self._search.setAccessibleName(tr("lib_search_placeholder"))
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(lambda _: self._show_rows())
        toolbar.addWidget(self._search, 1)
        self._btn_more = IconButton("more", tr("lib_more"))
        self._btn_more.clicked.connect(self._open_menu)
        toolbar.addWidget(self._btn_more)
        layout.addLayout(toolbar)

        # 재검색·직접 선택 결과 안내
        self._lbl_message = note()
        self._lbl_message.hide()
        layout.addWidget(self._lbl_message)

        # 곡 목록
        self._list = LazyRowList(self._make_row_widget, _ROW_HEIGHT)
        self._lbl_empty = text_style(QLabel(), "secondary")   # 표시할 곡이 없을 때 목록 대신 보이는 안내
        self._lbl_empty.setAlignment(Qt.AlignCenter)
        self._lbl_empty.setWordWrap(True)
        self._list_box = QVBoxLayout()
        self._list_box.addWidget(self._list)
        self._list_box.addWidget(self._lbl_empty, 1)
        self._list.verticalScrollBar().rangeChanged.connect(self._fit_list)
        self._fit_list()
        page = QVBoxLayout(self)
        page.setContentsMargins(0, 0, 0, 0)
        page.setSpacing(8)
        page.addLayout(layout)
        page.addLayout(self._list_box, 1)

    def _fit_list(self, *_):
        """줄의 글자와 버튼을 위쪽 검색칸의 양 끝에 맞춤. 스크롤 막대가 생겨도 그대로"""
        bar = self._list.verticalScrollBar()
        taken = bar.sizeHint().width() if bar.maximum() > 0 else 0
        self._list_box.setContentsMargins(PAGE_MARGIN - _ROW_PADDING, 0, PAGE_MARGIN - _ROW_END - taken, 16)

    def _open_menu(self):
        """목록 전체에 대한 동작"""
        menu = PopupMenu(parent=self)
        menu.setAttribute(Qt.WA_DeleteOnClose)
        menu.add("refresh", tr("lib_refresh"), self._on_refresh)
        menu.addSeparator()
        saved = self._use_storage(lyric_cache.list_all) or []
        failed = sum(entry["source"] == "none" for entry in saved)
        # 지울 곡이 없으면 누를 수 없음
        menu.add("close", tr("lib_clear_failed"), lambda: self._on_clear_failed(failed)).setEnabled(failed > 0)
        menu.add("delete", tr("lib_clear_all"), lambda: self._on_clear_all(len(saved))).setEnabled(bool(saved))
        corner = self._btn_more.mapToGlobal(QPoint(self._btn_more.width(), self._btn_more.height() + 4))
        menu.popup(corner - QPoint(menu.sizeHint().width(), 0))   # 누른 버튼의 오른쪽 끝에 맞춰 펼침

    # ── 데이터 로드 ──────────────────────────────────────────────────────

    def refresh(self):
        """저장된 목록을 다시 읽음. 보고 있던 위치는 유지"""
        rows = self._use_storage(lyric_cache.list_all)
        if rows is None:
            return   # 읽지 못했으면 보여 주던 목록을 그대로 둠
        self._rows = rows
        for data in self._rows:
            data["search_key"] = data["track_id"].replace("::", " ").casefold()
        self._show_rows(keep_position=True)

    def _use_storage(self, job: Callable):
        """저장 파일을 읽거나 지움. 실패하면 안내하고 None"""
        try:
            return job()
        except lyric_cache.ERRORS as e:
            log.warning("보관함에서 저장 파일을 쓰지 못함: %s", describe(e))
            self.show_message(tr("lib_storage_failed"))
            return None

    def _show_rows(self, keep_position: bool = False):
        """검색어의 단어가 제목이나 가수에 모두 들어 있는 곡만 표시 (단어 순서는 상관없음)"""
        words = self._search.text().casefold().split()
        rows = [data for data in self._rows if all(word in data["search_key"] for word in words)]
        self._list.set_rows(rows, keep_position)
        self._list.setVisible(bool(rows))
        self._lbl_empty.setVisible(not rows)
        self._lbl_empty.setText(tr("lib_no_match" if words else "lib_empty"))
        total = len(self._rows)
        self._lbl_count.setText(f"{len(rows)} / {total}" if words else tr("lib_count", n=total))

    def _make_row_widget(self, data: dict) -> QWidget:
        """곡 하나의 줄 — 제목, 가수, 가사 정보, 버튼"""
        track_id = data["track_id"]
        track = TrackInfo.from_track_id(track_id)
        playing = track_id == self._current_track_id

        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(_ROW_PADDING, 0, _ROW_END, 0)
        layout.setSpacing(4)

        texts = QVBoxLayout()
        texts.setSpacing(4)
        texts.addStretch()
        for name, tone, size in ((track.title.title(), "accent" if playing else "text", 14),
                                 (track.artist.title(), "secondary", 12)):
            label = text_style(QLabel(), tone, size)
            label.setTextFormat(Qt.PlainText)
            show_name(label, name)
            texts.addWidget(label)
        texts.addStretch()
        layout.addLayout(texts, 1)

        details, tone = self._details(data)
        layout.addWidget(text_style(QLabel(details), tone, 12))
        date = datetime.datetime.fromtimestamp(data["fetched_at"]).strftime("%m/%d")
        lbl_date = text_style(QLabel(date), "secondary", 12)
        lbl_date.setFixedWidth(56)
        lbl_date.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        layout.addWidget(lbl_date)
        layout.addSpacing(8)

        for icon, key, action in (
                ("choose", "picker_open", lambda: self._on_pick(track_id)),
                ("refresh", "lib_refetch", lambda: self._on_refetch(track_id, data["chosen"])),
                ("delete", "lib_delete", lambda: self._on_delete(track_id, data["chosen"]))):
            button = IconButton(icon, tr(key))
            button.clicked.connect(action)
            layout.addWidget(button)
        return row

    @staticmethod
    def _details(data: dict) -> tuple[str, str]:
        """어디서 받은 어떤 가사인지와 글자색의 역할. 싱크 가사가 보통이므로 아닌 것만 덧붙임"""
        if data["source"] == "none":
            return tr("picker_no_lyrics"), "warning"
        parts = [source_name(data["source"])]
        if data["chosen"]:
            parts.insert(0, tr("lib_chosen"))
        if not data["has_lrc"]:
            parts.append(tr("lib_no_sync"))
        return " · ".join(parts), "secondary"

    # ── 액션 ─────────────────────────────────────────────────────────────
    # 다시 시도해 성공한 뒤에도 이전의 실패 안내가 남지 않도록, 시작할 때 안내를 지움

    def _on_refresh(self):
        """메뉴에서 목록을 다시 읽음"""
        self.show_message("")
        self.refresh()

    def _on_delete(self, track_id: str, chosen: bool):
        """캐시 항목 삭제 후 목록 갱신. 직접 고른 가사는 되돌릴 수 없으므로 먼저 확인"""
        if chosen and not confirm_delete_chosen(self):
            return
        self.show_message("")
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

    def _on_clear_all(self, count: int):
        """저장된 가사와 번역을 모두 지움 (확인한 뒤)"""
        if dialogs.confirm(self, tr("lib_clear_title"), tr("lib_confirm_clear", n=count), tr("lib_clear_accept"),
                           tr("lib_confirm_clear_details"), danger=True):
            self.show_message("")
            self._use_storage(self._ctrl.clear_saved_lyrics if self._ctrl else lyric_cache.clear_all)
            self.refresh()

    def _on_clear_failed(self, count: int):
        """가사를 찾지 못했다는 기록만 지움 (확인한 뒤)"""
        if dialogs.confirm(self, tr("lib_clear_title"), tr("lib_confirm_clear_failed", n=count),
                           tr("lib_clear_accept"), tr("lib_confirm_clear_failed_details")):
            self.show_message("")
            self._use_storage(lyric_cache.clear_failed)
            self.refresh()

    # ── 공개 API ─────────────────────────────────────────────────────────

    def show_message(self, text: str):
        """목록 위에 결과 안내를 표시"""
        self._lbl_message.setText(text)
        self._lbl_message.setVisible(bool(text))

    def set_current_track_id(self, track_id: str | None):
        """현재 재생 중인 트랙 ID 갱신 — 그 곡의 제목을 강조색으로 표시"""
        if track_id != self._current_track_id:
            self._current_track_id = track_id
            self._list.refresh_widgets()
