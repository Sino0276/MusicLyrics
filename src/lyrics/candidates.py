"""사용자가 가사를 직접 고를 때 보여 줄 후보 검색.

자동 검색(fetcher.py)은 확실하지 않은 후보를 버리지만, 여기서는 잘못 버려진 가사도
고를 수 있도록 모두 보여 주고 순서만 정한다.
소스 추가: list_candidates(artist, title)와 load_lyrics(candidate)를 가진 모듈을 SOURCES에 등록.
"""
import logging
from dataclasses import dataclass
from typing import Iterable, Optional

from PySide6.QtCore import QObject, Signal

from src.log import describe
from src.lyrics.matching import Candidate, TrackMatcher
from src.lyrics.normalizer import (
    extract_artist_from_title, extract_cover_source, normalize_artist, normalize_title,
)
from src.lyrics.race import run_in_background
from src.lyrics.sources import lrclib, musixmatch, netease
from src.media.base import TrackInfo

log = logging.getLogger(__name__)

SOURCES = {"lrclib": lrclib, "netease": netease, "musixmatch": musixmatch}

Query = tuple[str, str]   # (가수, 제목)


@dataclass(frozen=True, eq=False)
class FoundLyrics:
    """고를 수 있는 가사 하나"""
    source: str
    candidate: Candidate

    @property
    def title(self) -> str:
        return self.candidate.titles[0] if self.candidate.titles else ""

    @property
    def artist(self) -> str:
        return self.candidate.artists[0] if self.candidate.artists else ""

    @property
    def duration(self) -> float:
        return self.candidate.duration

    def same_as(self) -> tuple:
        """같은 가사가 여러 번 등록된 것을 하나로 묶는 기준"""
        data = self.candidate.data
        if isinstance(data, dict):   # 가사가 이미 있으면 내용으로 비교
            data = (data["lrc_text"], data["plain_text"])
        return self.source, self.title, self.artist, round(self.duration), data


def default_queries(track: TrackInfo) -> list[Query]:
    """곡 정보로 만든 검색어들. 첫 번째가 화면에 표시할 기본 검색어"""
    title = normalize_title(track.title)
    queries = [(normalize_artist(track.artist), title)]
    for source in (extract_cover_source(track.title), extract_artist_from_title(title)):
        if source:
            queries.append((normalize_artist(source[0]), source[1]))
    # 홍보 문구 등에 묻힌 곡명
    queries += [(normalize_artist(guess.artist or track.artist), guess.title)
                for guess in TrackMatcher(track).guesses if guess.is_title]
    return list(dict.fromkeys(queries))


def sort_found(found: Iterable[FoundLyrics], track: TrackInfo) -> list[FoundLyrics]:
    """중복을 빼고 곡과 잘 맞는 순서로 정렬 (제목 → 가수 → 길이 → 싱크)"""
    unique = {f.same_as(): f for f in reversed(list(found))}
    by_candidate = {id(f.candidate): f for f in reversed(unique.values())}
    ordered = TrackMatcher(track).sort_all(f.candidate for f in by_candidate.values())
    return [by_candidate[id(c)] for c in ordered]


class CandidateSearch(QObject):
    """후보 검색과 가사 받기를 백그라운드에서 수행하고 결과를 Signal로 전달"""

    found = Signal(int, str, list)     # 검색 번호, 소스, [FoundLyrics]
    failed = Signal(int, str)          # 검색 번호, 소스
    loaded = Signal(object, object)    # FoundLyrics, 가사 dict (받지 못하면 None)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._number = 0

    def start(self, queries: list[Query], sources: Iterable[str]) -> int:
        """소스마다 모든 검색어로 검색. 늦게 온 이전 검색의 결과와 구분할 번호를 반환"""
        self._number += 1
        for source in sources:
            run_in_background(lambda n=self._number, s=source: self._search(n, s, queries))
        return self._number

    def load(self, found: FoundLyrics) -> None:
        """후보의 가사를 받아 옴"""
        run_in_background(lambda: self._load(found))

    def _search(self, number: int, source: str, queries: list[Query]) -> None:
        """한 소스에서 검색어를 차례로 검색. 하나라도 응답하면 성공으로 처리"""
        found: list[FoundLyrics] = []
        answered = False
        for artist, title in queries:
            try:
                candidates = SOURCES[source].list_candidates(artist, title)
            except Exception as e:
                log.warning("%s 후보 검색 실패: %s", source, describe(e))
                if not answered:
                    break   # 접속할 수 없는 소스에 되풀이해 요청하지 않음
                continue
            answered = True
            found += [FoundLyrics(source, c) for c in candidates]
        if answered:
            self.found.emit(number, source, found)
        else:
            self.failed.emit(number, source)

    def _load(self, found: FoundLyrics) -> None:
        result: Optional[dict] = None
        try:
            result = SOURCES[found.source].load_lyrics(found.candidate)
        except Exception as e:
            log.warning("%s 가사 받기 실패: %s", found.source, describe(e))
        self.loaded.emit(found, result)
