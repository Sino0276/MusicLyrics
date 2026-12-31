"""재생 중인 곡의 이름만 바뀌었는지 판단.

유튜브 뮤직은 곡이 시작된 뒤 제목을 다른 언어로 바꿔 보내기도 한다(怪獣 → Kaiju). 다음 곡으로 보면
가사가 사라지고 맞춰 둔 싱크도 적용되지 않으므로, 곡 길이가 그대로인지로 구분한다.
"""
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Callable, Optional

_SAME_END_SEC = 1.0    # 길이의 차이가 이 안이면 같은 곡 (불러오는 동안 조금 달라지기도 함)
_ENDING_SEC = 5.0      # 끝나기 이만큼 전부터 제목이 바뀌면 다음 곡
_SETTLE_SEC = 3.0      # 다음 곡의 제목과 길이가 따로 도착할 수 있는 시간
_TIMEOUT_SEC = 20.0    # 플레이어가 위치를 새로 알려 주지 않아도, 길이가 이만큼 그대로면 같은 곡


class Verdict(Enum):
    NEW_SONG = "new_song"
    WAIT = "wait"         # 아직 알 수 없음
    RENAMED = "renamed"


def _scripts(text: str) -> set[str]:
    """글에 쓰인 문자의 종류 (LATIN, HANGUL, CJK, KATAKANA …)"""
    return {unicodedata.name(c, "").partition(" ")[0] for c in text if c.isalpha()}


class RenameWatch:
    """따라가는 곡 하나를 지켜봄"""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self.start("", "", 0.0)

    def start(self, title: str, artist: str, previous_end: float) -> None:
        """새 곡을 따라가기 시작. previous_end는 아직 남아 있을 수 있는 이전 곡의 길이"""
        self._title, self._artist = title, artist
        self._previous_end = previous_end
        self._end = self._end_before = 0.0       # 이 곡의 길이와 달라지기 전의 길이
        self._end_changed_at = float("-inf")     # 제목은 그대로인데 길이가 달라진 시각
        self._stop_waiting()

    def _stop_waiting(self) -> None:
        self._new_title: Optional[str] = None    # 같은 곡인지 확인하고 있는 이름
        self._is_same = self._is_other = False

    def is_waiting(self) -> bool:
        return self._new_title is not None

    def _end_just_changed(self) -> bool:
        """길이가 방금 달라졌는지. 다음 곡의 길이가 제목보다 먼저 도착한 것일 수 있음"""
        return self._clock() - self._end_changed_at <= _SETTLE_SEC

    def finished_end(self) -> float:
        """다음 곡으로 넘어갈 때 — 방금까지 따라가던 곡의 길이. 모르면 0"""
        return self._end_before if self._end_just_changed() else self._end

    def timeline(self, end: float, updated: Optional[datetime]) -> None:
        """플레이어가 알려 준 곡 길이"""
        if end <= 0:
            return
        if not self._end:
            if end != self._previous_end:
                self._end = end
        elif abs(end - self._end) <= _SAME_END_SEC:
            # 이름이 바뀌고 한참 뒤에 새로 알려 준 길이도 같으면 같은 곡
            if self.is_waiting() and updated and updated > self._since_utc + timedelta(seconds=_SETTLE_SEC):
                self._is_same = True
        elif self.is_waiting():
            self._is_other = True
        else:
            self._end_before, self._end, self._end_changed_at = self._end, end, self._clock()

    def check(self, title: str, artist: str, position: float) -> Verdict:
        """제목이 바뀐 뒤 결론이 날 때까지 되풀이해 호출"""
        if title != self._new_title:
            self._stop_waiting()
            if not self._may_be_same(title, artist, position):
                return Verdict.NEW_SONG
            self._new_title = title
            self._since, self._since_utc = self._clock(), datetime.now(timezone.utc)
        if self._is_other:
            return Verdict.NEW_SONG
        if self._is_same or self._clock() - self._since >= _TIMEOUT_SEC:
            self._title = title
            self._stop_waiting()
            return Verdict.RENAMED
        return Verdict.WAIT

    def _may_be_same(self, title: str, artist: str, position: float) -> bool:
        """이름만 바뀌었을 수 있는지. 아니면 기다리지 않고 바로 다음 곡으로 넘어감"""
        return (self._end > 0
                and artist.casefold().strip() == self._artist.casefold().strip()
                and _scripts(title) != _scripts(self._title)
                and self._end - position > _ENDING_SEC
                and not self._end_just_changed())
