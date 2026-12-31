"""재생 위치 ↔ 가사 라인 매칭 + 오프셋 관리"""
import bisect
from dataclasses import dataclass
from typing import Optional

from src.lyrics.lrc_parser import LrcLine

# 싱크 없는 가사가 흐르는 구간 (곡 길이에 대한 비율). 싱크 가사가 있는 798곡의 첫 줄·마지막 줄
# 위치의 중간값이며, 이 구간에 고르게 나눴을 때 줄 위치의 오차는 보통 6~7초
_PLAIN_START = 0.05
_PLAIN_END = 0.92


@dataclass
class LyricState:
    prev: str = ""
    current: str = ""
    next: str = ""
    line_index: int = -1
    is_synced: bool = True   # False이면 plain 가사 표시 중
    progress: Optional[float] = None   # plain 가사의 어림 위치 (0~1). 곡 길이를 모르면 None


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

    def offset_at(self, line_index: int, position_sec: float) -> int:
        """이 줄이 position_sec에 시작하게 하는 오프셋. 단축키의 조정 단위(100ms)에 맞춰 내림"""
        return (int(position_sec * 1000) - self._timestamps[line_index]) // 100 * 100

    def line_start(self, line_index: int) -> float:
        """이 줄이 시작되는 재생 위치 (초). 소수점 오차로 앞줄에 걸리지 않게 1ms를 더함"""
        return max(0, self._timestamps[line_index] + self._offset_ms + 1) / 1000

    def get_state(self, position_sec: float, duration_sec: float = 0.0) -> LyricState:
        """현재 재생 위치에 해당하는 가사 상태 반환. 곡 길이는 싱크 없는 가사에만 사용"""
        if self._is_plain:
            return self._plain_state(position_sec, duration_sec)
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

    def _plain_state(self, position_sec: float, duration_sec: float) -> LyricState:
        """싱크 없는 가사의 위치를 곡 길이로 어림함. 길이를 모르면 첫 줄에 머묾"""
        if not self._plain_lines:
            return LyricState(is_synced=False)
        if duration_sec <= 0:
            return LyricState(current=self._plain_lines[0], is_synced=False)
        played = (position_sec / duration_sec - _PLAIN_START) / (_PLAIN_END - _PLAIN_START)
        progress = max(0.0, min(1.0, played))
        return LyricState(
            current=self._plain_lines[round(progress * (len(self._plain_lines) - 1))],
            is_synced=False,
            progress=progress,
        )
