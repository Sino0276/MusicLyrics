"""여러 검색을 동시에 실행하고, 도착한 결과 중 무엇을 언제 보여 줄지 정한다.

싱크 가사를 우선하되, 순위가 더 높은 검색이 늦어지면 정해진 시간까지만 기다린다.
한 번 보여 준 가사는 바꾸지 않으므로, 아래 순서로 맞는 가사를 가려낸 뒤에 보여 준다.

1. 가수까지 확인한 가사. 싱크가 없어도, 가수를 확인하지 못한 다른 노래의 싱크 가사보다 먼저 고른다.
2. 가수를 확인하지 못했으면 다른 가사와 대조해, 같은 노래로 확인되면 기다리지 않는다.
3. 한국어 제목인데 일본어로 부른 가사거나 로마자로 적은 일본어 가사면, 원래 언어의 가사가 없을 때만 고른다.
"""
import logging
import queue
import re
import threading
import time
from concurrent.futures import Future
from dataclasses import dataclass
from functools import cached_property
from typing import Callable, Hashable, Optional

from src.lyrics.availability import SourceUnavailable
from src.lyrics.language import detect_lyrics_lang
from src.lyrics.language_version import version_language
from src.lyrics.lrc_parser import parse_lrc
from src.lyrics.matching import same_lyrics
from src.lyrics.normalizer import compose, is_cover
from src.lyrics.romaji import is_japanese_version, is_romaji
from src.media.base import TrackInfo

log = logging.getLogger(__name__)

SYNCED_WAIT = 1.5   # 싱크 가사를 찾은 뒤, 순위가 더 높은 검색에 허용하는 시간 (초)
PLAIN_WAIT = 3.0    # 싱크 없는 가사만 찾았을 때 나머지 검색에 허용하는 시간
GIVE_UP = 10.0      # 아무것도 찾지 못했을 때 포기하는 시간
_MIN_LINES = 5      # 다른 가사와 대조할 근거로 삼을 싱크 없는 가사의 최소 줄 수 ("연주곡" 같은 안내문 제외)
_CHECK_SEC = 0.05   # 새 결과가 없을 때 대기 시간을 다시 확인하는 간격


def _is_same_song(a: list[str], b: list[str]) -> bool:
    """두 가사가 같은 노래인지 (한쪽을 로마자로 적은 경우 포함)"""
    return same_lyrics(a, b) or is_japanese_version(a, b) or is_japanese_version(b, a)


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
        """찾은 가사의 줄"""
        if self.result.get("lrc_text"):
            return [line.text for line in parse_lrc(self.result["lrc_text"])]
        return [line for line in (self.result.get("plain_text") or "").splitlines() if line.strip()]

    @cached_property
    def language(self) -> str:
        """찾은 가사의 언어"""
        return detect_lyrics_lang(self.lines)

    @cached_property
    def is_romaji(self) -> bool:
        """일본어 가사를 로마자로 적은 것인지"""
        return is_romaji(self.lines)


class SearchRace:
    """한 곡에 대한 검색들의 진행 상태"""

    def __init__(self, track: TrackInfo):
        self._track = track
        title = compose(track.title)
        # 가나가 있으면 한글은 번역한 제목 (플로: もう少しだけ (조금만 더))
        self._is_korean = (re.search(r"[가-힣]", title) is not None and not re.search(r"[ぁ-ゖァ-ヺ]", title)
                           and not is_cover(title)
                           and version_language([title]) in ("", "ko"))
        self._started = time.monotonic()
        self.is_over = False   # 보여 줄 가사를 정했는지. 더 찾고 있는 검색이 멈출 수 있게 함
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

    @property
    def age(self) -> float:
        """첫 검색을 시작한 뒤 지난 시간 (초)"""
        return time.monotonic() - self._started

    @property
    def has_synced(self) -> bool:
        """보여 줄 만한 싱크 가사를 찾았는지 (다른 노래로 보이는 것은 제외)"""
        return self._best_synced()[0] is not None

    def start(self, key: Hashable, source: str, rank: int,
              search: Callable[[], Optional[dict]], is_extra: bool = False) -> None:
        """검색 시작. 결과는 {"lrc_text", "plain_text", "verified"} 또는 None.

        is_extra는 가사를 이미 찾은 뒤에 더 찾아보는 검색으로, 처음부터 잰 시간이 PLAIN_WAIT를 넘으면 SYNCED_WAIT까지만 기다린다.
        """
        now = time.monotonic()
        self._pending[key] = _Entry(source, rank, max(self._started, now - SYNCED_WAIT) if is_extra else now)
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
        best, rivals = self._best_synced()
        wait = SYNCED_WAIT
        if best is None:
            best, rivals = self._best_plain()
            wait = PLAIN_WAIT
        if best is None or any(e.age() < wait for e in rivals):
            return None
        self.is_over = True
        return best.source, best.result

    def _found(self, field: str) -> list[_Entry]:
        """lrc_text 또는 plain_text를 찾은 검색들 (가수까지 확인한 것, 순위가 높은 것부터)"""
        return sorted((e for e in self._done.values() if e.result and e.result.get(field)),
                      key=lambda e: (not e.is_verified, e.rank))

    def _best_plain(self) -> tuple[Optional[_Entry], list[_Entry]]:
        """(가장 나은 싱크 없는 가사, 답을 기다려 볼 검색들)"""
        return next(iter(self._found("plain_text")), None), list(self._pending.values())

    def _best_synced(self) -> tuple[Optional[_Entry], list[_Entry]]:
        """(가장 나은 싱크 가사, 답을 기다려 볼 검색들)"""
        found = self._found("lrc_text")
        if not found:
            return None, []
        best = found[0]
        confirmed: Optional[list[_Entry]] = []
        if not best.is_verified:
            confirmed = self._confirmed(found)
            if confirmed is None:
                return None, []   # 가수까지 확인한 싱크 없는 가사와 다른 노래
            best = confirmed[0] if confirmed else best
        wait_for_all = not best.is_verified and not confirmed

        if self._is_korean and best.is_verified and best.language == "ja":
            korean = [e for e in found if e.is_verified and e.language == "ko"]
            best = korean[0] if korean else best
            wait_for_all |= not korean
        if best.is_romaji:
            japanese = [e for e in found if is_japanese_version(e.lines, best.lines)]
            best = min(japanese, key=lambda e: e.rank, default=best)
            wait_for_all |= not japanese
        # 확인한 싱크 가사는 순위가 더 높은 검색만, 덜 확실하거나 아쉬운 가사는 나머지 전부를 기다림
        return best, [e for e in self._pending.values()
                      if wait_for_all or not confirmed and e.rank < best.rank]

    def _confirmed(self, found: list[_Entry]) -> Optional[list[_Entry]]:
        """가수를 확인하지 못한 싱크 가사 중 다른 가사와 대조해 이 곡으로 확인한 것들.

        가수까지 확인한 싱크 없는 가사가 있으면 그것과 비교하고, 모두 다른 노래면 None.
        없으면 서로 다른 서버의 가사가 같은지 본다. 짧은 제목은 두 서버가 같은 동명이곡을 줄 수 있어 곡 길이를 알 때만 믿는다.
        """
        plain = [e for e in self._found("plain_text") if e.is_verified and len(e.lines) >= _MIN_LINES]
        if plain:
            return [e for e in found if _is_same_song(e.lines, plain[0].lines)] or None
        if self._track.duration <= 0:
            return []
        return [e for e in found
                if any(o.source != e.source and _is_same_song(e.lines, o.lines) for o in found)]
