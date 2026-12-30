"""여러 검색을 동시에 실행하고, 도착한 결과 중 무엇을 언제 보여 줄지 정한다.

싱크 가사를 우선하되, 순위가 더 높은 검색이 늦어지면 정해진 시간까지만 기다린다.
가수까지 확인한 가사를 제목만 같은 가사보다 먼저 고르고, 로마자로 적은 일본어 가사는 같은 노래의 일본어 가사가 없을 때만 고른다.
"""
import logging
import queue
import threading
import time
from concurrent.futures import Future
from dataclasses import dataclass
from functools import cached_property
from typing import Callable, Hashable, Optional

from src.lyrics.availability import SourceUnavailable
from src.lyrics.lrc_parser import parse_lrc
from src.lyrics.romaji import is_japanese_version, is_romaji

log = logging.getLogger(__name__)

SYNCED_WAIT = 1.5   # 싱크 가사를 찾은 뒤, 순위가 더 높은 검색에 허용하는 시간 (초)
PLAIN_WAIT = 3.0    # 싱크 없는 가사만 찾았을 때 나머지 검색에 허용하는 시간
GIVE_UP = 10.0      # 아무것도 찾지 못했을 때 포기하는 시간
_CHECK_SEC = 0.05   # 새 결과가 없을 때 대기 시간을 다시 확인하는 간격


def run_in_background(work: Callable[[], object]) -> Future:
    """데몬 스레드에서 실행 — 응답이 없는 검색이 다음 곡이나 앱 종료를 막지 않게 함"""
    future: Future = Future()

    def _run():
        try:
            future.set_result(work())
        except Exception as e:
            if not isinstance(e, OSError):   # 연결 오류는 요청한 쪽에서 기록
                log.exception("백그라운드 작업 오류")
            future.set_exception(e)

    threading.Thread(target=_run, daemon=True).start()
    return future


@dataclass
class _Entry:
    """실행 중이거나 끝난 검색 하나. rank가 작을수록 우선"""
    source: str
    rank: int
    started: float
    result: Optional[dict] = None

    def age(self) -> float:
        return time.monotonic() - self.started

    @property
    def is_verified(self) -> bool:
        """가수까지 확인한 결과인지. 소스가 알려 주지 않으면 확인한 것으로 봄"""
        return self.result.get("verified", True)

    @cached_property
    def lines(self) -> list[str]:
        """찾은 싱크 가사의 줄"""
        return [line.text for line in parse_lrc(self.result["lrc_text"])]

    @cached_property
    def is_romaji(self) -> bool:
        """일본어 가사를 로마자로 적은 것인지"""
        return is_romaji(self.lines)


class SearchRace:
    """한 곡에 대한 검색들의 진행 상태"""

    def __init__(self):
        self._arrived: queue.Queue = queue.Queue()
        self._pending: dict[Hashable, _Entry] = {}
        self._done: dict[Hashable, _Entry] = {}
        self._unanswered: list[float] = []   # 답을 받지 못한 검색마다, 다시 찾기 전에 기다려야 하는 시간

    @property
    def interrupted(self) -> bool:
        """답을 받지 못한 검색이 있어, 찾지 못했어도 가사가 없다고 할 수 없는지"""
        return bool(self._unanswered)

    @property
    def retry_after(self) -> float:
        """답하지 못한 서버 중 하나라도 답할 수 있을 때까지의 시간 (초)"""
        return min(self._unanswered, default=0.0)

    def start(self, key: Hashable, source: str, rank: int,
              search: Callable[[], Optional[dict]]) -> None:
        """검색 시작. 결과는 {"lrc_text", "plain_text", "verified"} 또는 None"""
        self._pending[key] = _Entry(source, rank, time.monotonic())
        run_in_background(search).add_done_callback(
            lambda f: self._arrived.put((key, f.exception(), None if f.exception() else f.result())))

    def is_pending(self, *keys: Hashable) -> bool:
        """주어진 검색 중 아직 끝나지 않은 것이 있는지"""
        return any(k in self._pending for k in keys)

    def found_any(self, field: str) -> bool:
        """lrc_text 또는 plain_text를 찾은 검색이 있는지"""
        return any(e.result and e.result.get(field) for e in self._done.values())

    def wait(self) -> bool:
        """결과 하나가 도착하거나 대기 시간을 다시 확인할 때까지 기다림. 진행 중인 검색이 없으면 False"""
        if not self._pending:
            return False
        try:
            key, error, result = self._arrived.get(timeout=_CHECK_SEC)
        except queue.Empty:
            waiting = {k: e for k, e in self._pending.items() if e.age() < GIVE_UP}
            self._unanswered += [0.0] * (len(self._pending) - len(waiting))
            self._pending = waiting
        else:
            if isinstance(error, SourceUnavailable):
                self._unanswered.append(error.retry_after)
            entry = self._pending.pop(key, None)
            if entry:
                entry.result = result
                self._done[key] = entry
        return True

    def choice(self) -> Optional[tuple[str, dict]]:
        """지금 보여 줄 (소스, 결과). 더 기다려야 하거나 찾은 것이 없으면 None"""
        for field, wait in (("lrc_text", SYNCED_WAIT), ("plain_text", PLAIN_WAIT)):
            found = [e for e in self._done.values() if e.result and e.result.get(field)]
            if not found:
                continue
            best = min(found, key=lambda e: (not e.is_verified, e.rank))
            wait_for_all = field == "plain_text" or not best.is_verified
            if field == "lrc_text" and best.is_romaji:
                japanese = [e for e in found if is_japanese_version(e.lines, best.lines)]
                best = min(japanese, key=lambda e: e.rank, default=best)
                wait_for_all |= not japanese
            # 싱크 가사는 순위가 더 높은 검색만, 덜 확실하거나 아쉬운 가사는 나머지 전부를 기다림
            rivals = [e for e in self._pending.values() if wait_for_all or e.rank < best.rank]
            if any(e.age() < wait for e in rivals):
                return None
            return best.source, best.result
        return None
