"""검색 후보가 재생 중인 곡인지 판정.

제목이 같은 다른 노래를 걸러내는 것이 목적이다. 가수가 일치하면 받아들이고,
가수를 확인할 수 없으면(커버, 다른 문자로 표기) 제목과 곡 길이로 판단한다.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Iterable, Optional, Sequence

from src.lyrics.language import is_chinese_lyrics
from src.lyrics.normalizer import extract_cover_source, is_cover
from src.media.base import TrackInfo

_SEPARATORS = re.compile(r"[()\[\]{}（）［］【】「」『』〈〉《》<>/／|｜ㅣ┃,、;&]|\s[-–—xl]\s|\bfeat\.?|\bft\.?", re.I)
_COVER_WORDS = re.compile(r"歌ってみた|불러\s*보았다|불러봤|弾いてみた")

_SAME_NAME = 0.75         # 같은 이름으로 볼 유사도
_TITLE_WITH_ARTIST = 0.6  # 가수가 일치할 때 필요한 제목 유사도
_TITLE_ALONE = 0.85       # 제목만으로 판단할 때 필요한 유사도
_CLOSE_SEC = 3.0          # 같은 음원으로 볼 길이 차이
_COVER_SEC = 12.0         # 커버·편곡까지 고려한 길이 차이


@dataclass(frozen=True)
class Candidate:
    """소스가 돌려준 검색 결과 하나. titles/artists에는 별칭도 포함"""
    titles: Sequence[str]
    artists: Sequence[str]
    duration: float = 0.0     # 초, 모르면 0
    synced: bool = True
    data: object = None       # 소스가 가사를 가져올 때 쓸 원본


def _key(text: str) -> str:
    """비교용 문자열: 전각/반각·대소문자·기호 차이를 없앰"""
    return "".join(c for c in unicodedata.normalize("NFKC", text).lower() if c.isalnum())


def _pieces(texts: Iterable[str]) -> set[str]:
    """괄호·구분자로 나눈 조각들. 병기된 원제와 원곡 가수를 각각 비교하기 위함"""
    keys = {_key(part) for text in texts if text for part in (text, *_SEPARATORS.split(text))}
    return {k for k in keys if k}


def _similarity(a: Iterable[str], b: Iterable[str]) -> float:
    """두 조각 집합에서 가장 비슷한 쌍의 유사도"""
    b = list(b)
    return max((SequenceMatcher(None, x, y).ratio() for x in a for y in b), default=0.0)


def _name_words(name: str) -> frozenset[str]:
    """이름 순서가 달라도 비교되도록 단어 집합으로 변환 (Kyung Ho Kim = Kim Kyung Ho)"""
    return frozenset(_key(w) for w in re.split(r"[\s\-]+", name) if _key(w))


def _scripts(texts: Iterable[str]) -> set[str]:
    """쓰인 문자 종류. 겹치지 않으면 표기만으로는 비교할 수 없음"""
    found = set()
    for c in "".join(texts):
        if c.isalpha():
            if c.isascii():
                found.add("latin")
            elif "가" <= c <= "힣":
                found.add("hangul")
            elif "぀" <= c <= "ヿ" or "一" <= c <= "鿿":
                found.add("cjk")
    return found


class TrackMatcher:
    """재생 중인 곡과 검색 후보를 비교"""

    def __init__(self, track: TrackInfo):
        # 곡 길이는 검색을 시작한 뒤에 채워질 수 있어 필요할 때마다 track에서 읽음
        self._track = track
        source = extract_cover_source(track.title) or ()
        self._titles = _pieces([track.title, *source[1:]])
        self._names = _pieces([track.artist, track.title, *source[:1]])
        self._artist_words = {_name_words(p) for p in _SEPARATORS.split(track.artist) if p.strip()}
        self._artist_scripts = _scripts([track.artist])
        self._is_cover = bool(source) or is_cover(track.title) or bool(_COVER_WORDS.search(track.title))
        text = track.artist + track.title
        self._may_be_chinese = (re.search(r"[一-鿿]", text) is not None
                                and re.search(r"[぀-ヿ가-힣]", text) is None)

    def choose(self, candidates: Iterable[Candidate]) -> Optional[Candidate]:
        """받아들일 수 있는 후보 중 가장 잘 맞는 것. 없으면 None"""
        accepted = [c for c in candidates if self.accepts(c)]
        return max(accepted, key=self._rank, default=None)

    def accepts(self, candidate: Candidate) -> bool:
        gap = self._duration_gap(candidate)
        title = self._title_similarity(candidate)
        if self.artist_matches(candidate):
            if title >= _TITLE_WITH_ARTIST:
                return True
            # 제목이 다른 문자로 적혀 비교할 수 없는 경우
            comparable = _scripts(self._titles) & _scripts(candidate.titles)
            return not comparable and (gap is None or gap <= _CLOSE_SEC)
        if title < _TITLE_ALONE:
            return False
        if self._is_cover or not self._artist_scripts & _scripts(candidate.artists):
            return gap is None or gap <= _COVER_SEC
        return gap is not None and gap <= _CLOSE_SEC

    def accepts_lyrics(self, candidate: Candidate, lines: list[str]) -> bool:
        """가수를 확인하지 못한 후보의 가사가 중국어인데 중국 노래로 볼 근거가 없으면 거절"""
        return (self.artist_matches(candidate) or self._may_be_chinese
                or not is_chinese_lyrics(lines))

    def artist_matches(self, candidate: Candidate) -> bool:
        """후보의 가수가 재생 정보의 가수 또는 제목에 적힌 원곡 가수와 같은지"""
        if any(_name_words(name) in self._artist_words for name in candidate.artists):
            return True
        return _similarity(_pieces(candidate.artists), self._names) >= _SAME_NAME

    def _title_similarity(self, candidate: Candidate) -> float:
        return _similarity(self._titles, _pieces(candidate.titles))

    def _duration_gap(self, candidate: Candidate) -> Optional[float]:
        """길이 차이(초). 어느 한쪽이라도 모르면 None"""
        if self._track.duration <= 0 or candidate.duration <= 0:
            return None
        return abs(self._track.duration - candidate.duration)

    def _rank(self, candidate: Candidate) -> tuple:
        """가수 일치 → 제목 → 길이 → 싱크 가사 보유 순으로 우선"""
        gap = self._duration_gap(candidate)
        closeness = 1 if gap is None or _CLOSE_SEC < gap <= _COVER_SEC else 2 if gap <= _CLOSE_SEC else 0
        return (self.artist_matches(candidate), round(self._title_similarity(candidate), 1),
                closeness, candidate.synced)
