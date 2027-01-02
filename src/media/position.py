"""재생 위치 추정.

플레이어는 위치를 드물게(Firefox는 약 15초마다) 알려 주므로, 마지막으로 받은
위치에 흐른 시간을 더해 현재 위치를 추정한다. 잘못된 통지로 가사가 처음으로
튀지 않도록 걸러내는 규칙도 여기에 모은다.
"""
import threading
import time
from datetime import datetime, timezone
from typing import Callable, Optional

# 이보다 오래된 갱신 시각은 신뢰할 수 없는 값으로 보고 보정하지 않음 (초)
_MAX_AGE_SEC = 600.0
# 곡 변경과 빈 타임라인 통지를 같은 사건으로 묶는 시간 (초)
_TRACK_CHANGE_SEC = 5.0


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class PositionTracker:
    """스레드 안전한 재생 위치 추정기"""

    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
        utc_now: Callable[[], datetime] = _utc_now,
    ):
        self._clock = clock
        self._utc_now = utc_now
        self._lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        """다른 세션으로 옮길 때 이전 추정값을 버림"""
        with self._lock:
            self._position = 0.0
            self._position_ts = self._clock()
            self._is_playing = False
            self._rate = 1.0                           # 재생 속도 (1.5배속이면 1.5)
            self._updated: Optional[datetime] = None   # 마지막으로 반영한 갱신 시각
            self._track_ts = self._clock()             # 곡이 바뀐 시각
            self._blank_ts: Optional[float] = None     # 무시한 빈 통지의 시각

    def position(self, ago: float = 0.0) -> float:
        """현재 재생 위치 추정값 (초). ago가 있으면 그만큼 전의 위치"""
        with self._lock:
            return self._extrapolate() - (ago * self._rate if self._is_playing else 0.0)

    def is_playing(self) -> bool:
        with self._lock:
            return self._is_playing

    def time_until(self, position: float) -> float:
        """그 위치까지 재생하는 데 남은 시간 (초). 지났으면 음수, 멈춰 있으면 무한대"""
        with self._lock:
            return (position - self._extrapolate()) / self._rate if self._is_playing else float("inf")

    def set_playing(self, playing: bool) -> None:
        """재생/일시정지 전환 — 멈춰 있던 시간이 더해지지 않도록 기준점을 옮김"""
        with self._lock:
            self._set(self._extrapolate())
            self._is_playing = playing

    def set_rate(self, rate: Optional[float]) -> None:
        """재생 속도 변경. 알려 주지 않거나 멈춘 동안 0으로 알려 오면 보통 속도로 봄"""
        with self._lock:
            self._set(self._extrapolate())   # 지금까지는 이전 속도로 흐름
            self._rate = rate if rate and rate > 0 else 1.0

    def track_changed(self) -> None:
        """같은 세션에서 곡이 바뀜. 직전에 무시한 빈 통지는 새 곡의 시작으로 처리"""
        with self._lock:
            now = self._clock()
            self._track_ts = now
            if self._blank_ts is not None and now - self._blank_ts < _TRACK_CHANGE_SEC:
                self._position = 0.0
                self._position_ts = self._blank_ts
            self._blank_ts = None

    def update(self, pos: float, end: float, updated: Optional[datetime]) -> None:
        """플레이어가 알려 준 타임라인 반영"""
        with self._lock:
            now = self._clock()
            # 길이도 위치도 0인 통지는 seek이 아니라 정보가 비워진 것
            if end <= 0 and pos <= 0 and now - self._track_ts > _TRACK_CHANGE_SEC:
                self._blank_ts = now
                return
            current = self._extrapolate()
            is_newer = (updated is None or self._updated is None
                        or updated > self._updated)
            # 이미 반영한 통지가 다시 온 경우 — 뒤로 되돌리지 않음
            if not is_newer and pos < current:
                return
            if self._is_playing:
                pos += self._age(updated) * self._rate
                if end > 0:
                    pos = min(pos, end)
            self._set(pos)
            self._blank_ts = None
            if updated is not None and is_newer:
                self._updated = updated

    # ── 내부 (lock 보유 상태에서 호출) ───────────────────────────────────

    def _extrapolate(self) -> float:
        if not self._is_playing:
            return self._position
        return self._position + (self._clock() - self._position_ts) * self._rate

    def _set(self, pos: float) -> None:
        self._position = pos
        self._position_ts = self._clock()

    def _age(self, updated: Optional[datetime]) -> float:
        """위치가 기록된 뒤 지금까지 흐른 시간. 비정상 값이면 0"""
        if updated is None:
            return 0.0
        try:
            age = (self._utc_now() - updated).total_seconds()
        except (TypeError, OverflowError):
            return 0.0
        return age if 0 < age < _MAX_AGE_SEC else 0.0
