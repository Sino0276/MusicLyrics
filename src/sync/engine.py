"""재생 위치 ↔ 가사 라인 매칭 + 오프셋 관리"""
import bisect
from dataclasses import dataclass
from typing import Optional

from src.lyrics.lrc_parser import LrcLine


@dataclass
class LyricState:
    prev: str = ""
    current: str = ""
    next: str = ""
    line_index: int = -1
    is_synced: bool = True   # False이면 plain 가사 표시 중


class SyncEngine:
    def __init__(self):
        self._lines: list[LrcLine] = []
        self._timestamps: list[int] = []  # 이진 탐색용
        self._offset_ms: int = 0
        self._plain_lines: list[str] = []
        self._is_plain: bool = False

    # ------------------------------------------------------------------

    def load_lrc(self, lines: list[LrcLine], offset_ms: int = 0) -> None:
        """싱크 가사 로드"""
        self._lines = lines
        self._timestamps = [l.time_ms for l in lines]
        self._offset_ms = offset_ms
        self._plain_lines = []
        self._is_plain = False

    def load_plain(self, text: str) -> None:
        """타임스탬프 없는 plain 가사 로드 (줄 단위 표시)"""
        self._plain_lines = [l for l in text.splitlines() if l.strip()]
        self._lines = []
        self._timestamps = []
        self._is_plain = True

    def clear(self) -> None:
        self._lines = []
        self._timestamps = []
        self._plain_lines = []
        self._is_plain = False

    def has_lyrics(self) -> bool:
        return bool(self._lines or self._plain_lines)

    def is_synced(self) -> bool:
        """오프셋이 의미 있는 싱크 가사가 로드됐는지 여부"""
        return bool(self._lines)

    def set_offset(self, offset_ms: int) -> None:
        self._offset_ms = offset_ms

    def get_offset(self) -> int:
        return self._offset_ms

    def get_state(self, position_sec: float) -> LyricState:
        """현재 재생 위치에 해당하는 가사 상태 반환"""
        if self._is_plain:
            return self._plain_state()
        if not self._lines:
            return LyricState()

        pos_ms = int(position_sec * 1000) - self._offset_ms
        # bisect_right: pos_ms보다 큰 첫 인덱스 → 한 칸 앞이 현재 라인
        idx = bisect.bisect_right(self._timestamps, pos_ms) - 1

        if idx < 0:
            return LyricState(
                next=self._lines[0].text if self._lines else "",
                line_index=-1,
            )

        return LyricState(
            prev=self._lines[idx - 1].text if idx > 0 else "",
            current=self._lines[idx].text,
            next=self._lines[idx + 1].text if idx + 1 < len(self._lines) else "",
            line_index=idx,
            is_synced=True,
        )

    def _plain_state(self) -> LyricState:
        """plain 가사는 첫 번째 줄을 current로 표시 (사용자가 스크롤)"""
        if not self._plain_lines:
            return LyricState(is_synced=False)
        return LyricState(
            current=self._plain_lines[0] if self._plain_lines else "",
            is_synced=False,
        )
