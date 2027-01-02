"""검색 후보가 재생 중인 곡인지 판정.

제목이 같은 다른 노래를 걸러내는 것이 목적이다. 가수가 일치하면 받아들이고,
확인할 수 없으면(커버, 다른 문자로 표기) 제목이 얼마나 특징적인지와 곡 길이로 판단한다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from typing import Iterable, Optional, Sequence

from src.lyrics.language import is_chinese_lyrics, is_credit, is_cyrillic
from src.lyrics.language_version import has_mark, is_sung_in, version_language, without_mark
from src.lyrics.normalizer import compare_key as _key, compose, extract_cover_source, is_cover, normalize_title
from src.lyrics.song_guess import guess_songs
from src.media.base import TrackInfo

# 곡 판정 규칙의 버전. 엉뚱한 가사를 받아들이던 규칙을 고치면 올림
# → 이전 규칙으로 저장한 가사를 재생할 때 다시 확인 (LyricsFetcher._recheck)
RULES_VERSION = 4

_SEPARATORS = re.compile(r"[()\[\]{}（）［］【】「」『』〈〉《》<>/／|｜ㅣ┃,、;&×#]|\s[-–—xl]\s|\bfeat\.?|\bft\.?", re.I)
_COVER_WORDS = re.compile(r"歌ってみた|불러\s*보았다|불러봤|弾いてみた")

# 제목을 "곡명 / 원곡 가수 / 커버 가수"처럼 큰 구간으로 나누는 기호 (괄호는 나누지 않음)
_SEGMENTS = re.compile(r"[/／|｜ㅣ┃]|\s[-–—]\s")
# 커버한 사람을 적은 부분 (cover by …) — 원곡 정보가 아니므로 제거
_COVERED_BY = re.compile(r"\bcover(?:ed)?\s+by\b[^/／|｜ㅣ┃()\[\]【】]*", re.I)
# 채널 이름에 붙는 말
_CHANNEL_WORDS = re.compile(r"\b(?:official|music|channel|topic)\b", re.I)
# 유튜브가 자동 생성한 가수 채널의 꼬리말
_TOPIC_SUFFIX = re.compile(r"\s+-\s+topic\s*$", re.I)
# 곡명도 가수도 아닌 조각
_NOISE = re.compile(r"(official)?(cover(ed)?(by)?|mv|musicvideo|video|audio|lyrics?|live|가사|커버|녹화본)")

_SAME_NAME = 0.75         # 같은 이름으로 볼 유사도
_TITLE_WITH_ARTIST = 0.6  # 가수가 일치할 때 필요한 제목 유사도
_TITLE_ALONE = 0.85       # 제목만으로 판단할 때 필요한 유사도
_CLOSE_SEC = 3.0          # 같은 음원으로 볼 길이 차이
_COVER_SEC = 12.0         # 커버·편곡까지 고려한 길이 차이
_LOOSE_SEC = 30.0         # 제목이 특징적이어서 같은 노래로 볼 수 있을 때의 길이 차이
_SAME_LYRICS = 0.5        # 같은 노래의 가사로 볼 겹침 비율 (저장된 444곡에서 같은 노래는 0.7 이상, 다른 노래는 0.26 이하)
_SAME_SCRIPT = 0.7        # 한글이나 일본어 부분만 비교할 때의 겹침 비율 (저장된 응답 19만 쌍에서 다른 노래가 이를 넘은 경우는 없음)
_MIN_FRAGMENTS = 60       # 이보다 짧은 가사는 우연히 맞거나 "연주곡" 같은 안내문일 수 있어 같은 노래의 근거로 쓰지 않음
_COMPLETE = 0.75          # 가사 전체를 비교할 때, 빠진 부분이 없다고 볼 비율
_ORIGINAL_SCRIPTS = (re.compile(r"[가-힣]"), re.compile(r"[ぁ-ヿ一-鿿]"))
_MIN_CONTAINED_NAME = 4   # 긴 제목 속에서 가수 이름을 찾을 때의 최소 글자 수

_ROMAN_INITIALS = "g kk n d tt r m b pp s ss  j jj ch k t p h".split(" ")
_ROMAN_VOWELS = "a ae ya yae eo e yeo ye o wa wae oe yo u wo we wi yu eu ui i".split(" ")
_ROMAN_FINALS = " k k k n n n t l k m p l l p l m p p t t ng t t k t p t".split(" ")


@dataclass(frozen=True)
class Candidate:
    """소스가 돌려준 검색 결과 하나. titles/artists에는 별칭도 포함"""
    titles: Sequence[str]
    artists: Sequence[str]
    duration: float = 0.0     # 초, 모르면 0
    sync_quality: int = 2     # 싱크 가사의 품질 (lrc_parser.sync_quality)
    data: object = None       # 소스가 가사를 가져올 때 쓸 원본


def _pieces(texts: Iterable[str]) -> set[str]:
    """괄호·구분자로 나눈 조각들. 병기된 원제와 원곡 가수를 각각 비교하기 위함.
    버전 표시(KR Version)는 다른 곡에도 똑같이 붙으므로 뺌"""
    keys = {_key(part) for text in map(without_mark, filter(None, texts)) for part in (text, *_SEPARATORS.split(text))}
    return {k for k in keys if k and not _NOISE.fullmatch(k)}


def romanize_hangul(text: str) -> str:
    """한글 이름을 로마자 표기와 비교하기 위한 변환 (아이리 칸나 → airi kanna)"""
    out = []
    for c in text:
        index = ord(c) - 0xAC00
        if 0 <= index < 11172:
            out += [_ROMAN_INITIALS[index // 588], _ROMAN_VOWELS[index % 588 // 28], _ROMAN_FINALS[index % 28]]
        else:
            out.append(c)
    return "".join(out)


def _name_pieces(texts: Iterable[str]) -> set[str]:
    """가수 이름 조각 + 한글 이름의 로마자 표기"""
    pieces = _pieces(texts)
    return pieces | {romanize_hangul(p) for p in pieces}


def _distinctiveness(title: str) -> float:
    """다른 노래와 우연히 겹치기 어려운 정도 (1 이상이면 특징적). 영문은 흔한 단어가 많아 더 길어야 함"""
    latin = sum(c.isascii() for c in title)
    return latin / 15 + (len(title) - latin) / 3


def _similarity(a: Iterable[str], b: Iterable[str]) -> float:
    """두 조각 집합에서 가장 비슷한 쌍의 유사도"""
    b = list(b)
    return max((SequenceMatcher(None, x, y).ratio() for x in a for y in b), default=0.0)


def _own_names(artist: str) -> set[str]:
    """가수 이름 조각 + 문자별로 나눈 이름 (아카네 리제 akane lize → 아카네리제, akanelize)"""
    runs = re.findall(r"[A-Za-z][A-Za-z\s]*|[가-힣][가-힣\s]*|[぀-ヿ一-鿿][぀-ヿ一-鿿\s]*", artist)
    # 제목에는 채널 꼬리말 없이 적힘 (StelLive Official → stellive)
    return _pieces([artist, *runs, *(_CHANNEL_WORDS.sub(" ", run) for run in runs)])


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


def _fragments(lines: Iterable[str], script: Optional[re.Pattern] = None) -> set[str]:
    """가사를 네 글자씩 나눈 조각. script를 주면 그 문자만 사용"""
    text = _key("".join(line for line in lines if not is_credit(line)))
    if script:
        text = "".join(script.findall(text))
    return {text[i:i + 4] for i in range(len(text) - 3)}


def _overlap(a: set[str], b: set[str]) -> float:
    """짧은 쪽을 기준으로 겹치는 비율"""
    return len(a & b) / min(len(a), len(b)) if a and b else 0.0


def same_lyrics(a: Iterable[str], b: Iterable[str]) -> bool:
    """같은 노래의 가사인지. 줄 나눔과 일부 표기가 달라도 되도록 네 글자 조각이 겹치는 비율로 판단"""
    return _overlap(_fragments(a), _fragments(b)) >= _SAME_LYRICS


def is_complete_copy(copy: Sequence[str], lyrics: Sequence[str]) -> bool:
    """copy가 lyrics와 같은 노래의 가사를 빠짐없이 적은 것인지. 제목과 가수를 보지 않고 판단하므로 same_lyrics보다 엄격함.

    원문에 발음이나 번역을 섞어 적은 등록본도 알아보도록 한글 부분이나 일본어 부분만 맞아도 인정한다.
    영어가 섞인 노래의 한국어판과 일본어판을 혼동하지 않도록, 그 부분이 있는 가사는 전체가 비슷해도 그 부분이 맞아야 한다.
    """
    def _coverage(script: Optional[re.Pattern] = None) -> Optional[float]:
        """lyrics의 내용이 copy에 들어 있는 비율. 비교하기에 너무 짧으면 None"""
        wanted = _fragments(lyrics, script)
        return len(_fragments(copy, script) & wanted) / len(wanted) if len(wanted) >= _MIN_FRAGMENTS else None

    originals = [c for c in map(_coverage, _ORIGINAL_SCRIPTS) if c is not None]
    if originals:
        return max(originals) >= _SAME_SCRIPT
    return (_coverage() or 0) >= _COMPLETE


def is_comparable(lyrics: Sequence[str]) -> bool:
    """같은 가사인지 비교할 수 있을 만큼 긴 가사인지"""
    return len(_fragments(lyrics)) >= _MIN_FRAGMENTS


class TrackMatcher:
    """재생 중인 곡과 검색 후보를 비교"""

    def __init__(self, track: TrackInfo):
        # 곡 길이는 검색을 시작한 뒤에 채워질 수 있어 필요할 때마다 track에서 읽음
        self._track = track
        title = compose(track.title)
        self._artist = _TOPIC_SUFFIX.sub("", compose(track.artist))
        self._own = _own_names(self._artist)
        self._artist_words = {_name_words(p) for p in _SEPARATORS.split(self._artist) if p.strip()}
        original_artist, original_title = extract_cover_source(title) or ("", "")
        self._names = _name_pieces([self._artist, title, original_artist])
        # 자기 이름의 일부를 다른 가수로 착각하지 않도록 이름을 뺀 제목
        self._title_without_own = _key(without_mark(title))
        for name in sorted(self._own, key=len, reverse=True):
            self._title_without_own = self._title_without_own.replace(name, " ")

        clean = _COVERED_BY.sub(" ", title)
        self._titles = self._without_own(_pieces([clean, normalize_title(title), original_title]))
        # 곡명이 적힌 구간(가수 자신의 이름만 있는 구간을 뺀 첫 구간)과 나머지 구간
        segments = [_pieces([part]) for part in _SEGMENTS.split(clean)]
        segments = [part for part in map(self._drop_own, segments) if part]
        self._main_titles = segments[0] if segments else self._titles
        self._other_parts = set().union(*segments[1:]) - self._main_titles
        # 홍보 문구 등에 묻힌 곡명. 추정이므로 가수가 확인된 후보의 제목을 비교할 때만 사용
        self.guesses = guess_songs(without_mark(title), self._own)
        self._guessed_titles = {_key(g.title) for g in self.guesses}

        self._is_cover = is_cover(title) or bool(_COVER_WORDS.search(title))
        self._is_marked = has_mark([title])
        self._language = version_language([title])   # 어느 언어로 부른 버전인지 적혀 있으면 그 언어
        text = self._artist + title
        self._may_be_chinese = (re.search(r"[一-鿿]", text) is not None
                                and re.search(r"[぀-ヿ가-힣]", text) is None)

    def _drop_own(self, pieces: set[str]) -> set[str]:
        """제목에 함께 적힌 가수 자신의 이름을 제외 (로마자는 우연히 겹치기 쉬워 4자부터 포함 검사)"""
        def has_own(piece: str) -> bool:
            return any(n == piece or n in piece and len(n) >= (4 if n.isascii() else 2) for n in self._own)
        return {p for p in pieces if not has_own(p)}

    def _without_own(self, pieces: set[str]) -> set[str]:
        """가수 이름을 뺀 제목 조각. 곡명이 가수 이름과 같으면 그대로 사용"""
        return self._drop_own(pieces) or pieces

    def choose(self, candidates: Iterable[Candidate]) -> Optional[Candidate]:
        """받아들일 수 있는 후보 중 가장 잘 맞는 것. 없으면 None"""
        return next(iter(self.ranked(candidates)), None)

    def ranked(self, candidates: Iterable[Candidate]) -> list[Candidate]:
        """받아들일 수 있는 후보를 잘 맞는 순서로 정렬"""
        return sorted(filter(self.accepts, candidates), key=self._rank, reverse=True)

    def sort_all(self, candidates: Iterable[Candidate]) -> list[Candidate]:
        """걸러내지 않고 정렬만 함 (사용자가 직접 고를 때). 가수만 같은 다른 곡이 앞서지 않게 제목부터 비교"""
        def _title_first(candidate: Candidate) -> tuple:
            artist, version, title, *rest = self._rank(candidate)
            return title, artist, version, *rest
        return sorted(candidates, key=_title_first, reverse=True)

    def same_length(self, candidate: Candidate, chosen: Candidate) -> bool:
        """이미 고른 후보 대신 써도 싱크가 어긋나지 않는 길이인지"""
        if self._track.duration > 0:
            return self._closeness(candidate) >= self._closeness(chosen)
        return abs(candidate.duration - chosen.duration) <= _CLOSE_SEC

    def fitting_sync(self, candidates: Iterable[Candidate], chosen: Candidate) -> Optional[Candidate]:
        """고른 등록본과 가사가 같은 후보 중 싱크가 가장 잘 맞을 것. 길이가 맞지 않으면 None"""
        # 재생 중인 곡의 길이를 모르면 등록본에 적힌 길이와 비교. 틀리게 적힌 경우가 있어 더 엄격하게 봄
        playing = self._track.duration
        length, limit = (playing, _COVER_SEC) if playing > 0 else (chosen.duration, _CLOSE_SEC)
        fitting = [c for c in candidates
                   if c.sync_quality and min(length, c.duration) > 0 and abs(c.duration - length) <= limit]
        return min(fitting, default=None, key=lambda c: (
            not self.artist_matches(c), round(abs(c.duration - length)), -c.sync_quality))

    def accepts(self, candidate: Candidate) -> bool:
        """후보가 재생 중인 곡인지. 가수와 제목이 뒤바뀐 등록본도 가수가 확인되면 허용"""
        version = version_language(candidate.titles)
        if self._language and version and version != self._language:
            return False   # 같은 가수라도 다른 언어로 부른 버전은 가사가 다름
        if self.artist_matches(candidate):
            return self._title_fits(candidate)
        if self._is_swapped(candidate):
            return True
        # 다른 가수가 번역해 부른 버전은 제목과 길이가 같아도 가사가 다름
        if not self._is_marked and has_mark(candidate.titles):
            return False
        return self._accepts_unverified(candidate)

    def is_verified(self, candidate: Candidate) -> bool:
        """받아들인 후보의 가수까지 확인했는지. 아니면 제목만 같은 다른 노래일 수 있음"""
        return self.artist_matches(candidate) or self._is_swapped(candidate)

    def _is_swapped(self, candidate: Candidate) -> bool:
        """가수와 제목이 뒤바뀌어 등록된 이 곡인지"""
        swapped = self._swapped(candidate)
        return self.artist_matches(swapped) and self._title_similarity(swapped) >= _TITLE_ALONE

    def _title_fits(self, candidate: Candidate) -> bool:
        """가수가 일치하는 후보의 제목 확인"""
        if self._title_similarity(candidate) >= _TITLE_WITH_ARTIST:
            return True
        if self._shared_guesses(candidate):
            return True
        # 제목이 다른 문자로 적혀 비교할 수 없으면 길이로만 확인
        gap = self._duration_gap(candidate)
        comparable = _scripts(self._titles) & _scripts(candidate.titles)
        return not comparable and gap is not None and gap <= _CLOSE_SEC

    def _accepts_unverified(self, candidate: Candidate) -> bool:
        """가수를 확인하지 못한 후보: 제목이 같고 길이나 다른 정보가 어긋나지 않아야 함"""
        gap = self._duration_gap(candidate)
        shared = self._shared_titles(candidate)
        if any(_distinctiveness(t) >= 1 for t in shared):
            return gap is None or gap <= _LOOSE_SEC
        if not self._main_titles.intersection(shared):
            return False
        if gap is not None and gap <= _CLOSE_SEC:
            return True
        # 제목에서 곡명을 뺀 나머지(커버는 대개 원곡 가수) 또는 재생 정보의 가수와
        # 같은 문자로 적힌 이름인데 다르면 동명이곡
        names = [self._artist]
        if self._is_cover:
            names = [p for p in self._main_titles | self._other_parts if not any(t in p for t in shared)]
        if _scripts(names) & _scripts(candidate.artists):
            return False
        if gap is None:
            return not (self._is_cover and self._other_parts)
        return gap <= _COVER_SEC

    def in_right_language(self, lines: list[str]) -> bool:
        """제목에 적힌 언어로 부른 가사인지. 적혀 있지 않으면 확인하지 않음"""
        return not self._language or is_sung_in(self._language, lines)

    def accepts_lyrics(self, candidate: Candidate, lines: list[str]) -> bool:
        """제목에 적힌 언어의 가사가 아니거나, 가수를 확인하지 못한 후보의 가사가 중국어나 러시아어인데
        그 나라 노래로 볼 근거가 없으면 거절"""
        if not self.in_right_language(lines):
            return False
        if self.artist_matches(candidate):
            return True
        text = "".join(line for line in lines if not is_credit(line))
        if is_cyrillic(text) and self._language != "ru" and not is_cyrillic(self._track.title):
            return False
        return self._may_be_chinese or not is_chinese_lyrics(lines)

    def artist_matches(self, candidate: Candidate) -> bool:
        """후보의 가수가 재생 정보의 가수 또는 제목에 적힌 원곡 가수와 같은지"""
        if any(_name_words(name) in self._artist_words for name in candidate.artists):
            return True
        # 가수명이 곡명과 같은 후보는 우리 쪽 곡명과 겹쳐 보일 뿐이므로 제외
        names = _name_pieces(candidate.artists) - {_key(t) for t in candidate.titles}
        if _similarity(names, self._names) >= _SAME_NAME:
            return True
        # 구분자 없이 제목에 섞여 있는 경우
        return any(len(n) >= _MIN_CONTAINED_NAME and n in self._title_without_own for n in names)

    @staticmethod
    def _swapped(candidate: Candidate) -> Candidate:
        """가수와 제목을 맞바꾼 후보"""
        return replace(candidate, titles=candidate.artists, artists=candidate.titles)

    def _title_pairs(self, candidate: Candidate) -> tuple[set[str], set[str]]:
        """비교할 제목 조각. 후보의 가수 이름은 제목이 아니므로 제외"""
        names = _pieces(candidate.artists)
        theirs = _pieces(candidate.titles)
        return self._titles - names or self._titles, theirs - names or theirs

    def _title_similarity(self, candidate: Candidate) -> float:
        return _similarity(*self._title_pairs(candidate))

    def _shared_titles(self, candidate: Candidate) -> list[str]:
        """양쪽에 거의 같게 적힌 제목 조각"""
        ours, theirs = self._title_pairs(candidate)
        return [t for t in ours if _similarity([t], theirs) >= _TITLE_ALONE]

    def _shared_guesses(self, candidate: Candidate) -> list[str]:
        """후보의 제목과 거의 같은 추정 곡명. 가수 이름을 곡명으로 착각한 것은 제외"""
        names = _pieces(candidate.artists)
        theirs = _pieces(candidate.titles) - names
        return [t for t in self._guessed_titles - names if _similarity([t], theirs) >= _TITLE_ALONE]

    def _duration_gap(self, candidate: Candidate) -> Optional[float]:
        """길이 차이(초). 어느 한쪽이라도 모르면 None"""
        if self._track.duration <= 0 or candidate.duration <= 0:
            return None
        return abs(self._track.duration - candidate.duration)

    def _closeness(self, candidate: Candidate) -> int:
        """곡 길이가 맞는 정도: 2 같은 음원, 1 모르거나 커버일 수 있음, 0 다름"""
        gap = self._duration_gap(candidate)
        return 1 if gap is None or _CLOSE_SEC < gap <= _COVER_SEC else 2 if gap <= _CLOSE_SEC else 0

    def _rank(self, candidate: Candidate) -> tuple:
        """가수 일치 → 같은 언어 버전 → 제목 → 길이 → 싱크 가사 품질 순으로 우선"""
        return (self.artist_matches(candidate), version_language(candidate.titles) == self._language,
                round(self._title_similarity(candidate), 1),
                self._closeness(candidate), candidate.sync_quality)

    def rank_order(self, candidates: Iterable[Candidate]) -> list[Candidate]:
        """이미 같은 노래로 확인된 후보를 거르지 않고 잘 맞는 순서로 정렬"""
        return sorted(candidates, key=self._rank, reverse=True)


class GuessMatcher(TrackMatcher):
    """추정한 곡명으로 찾은 후보를 비교.

    짧고 흔한 곡명만으로 찾으면 다른 노래가 많이 나오므로, 가수를 확인하지 못한 후보는 더 엄격하게 거른다.
    """

    def same_titled(self, candidates: Iterable[Candidate]) -> list[Candidate]:
        """추정한 곡명과 제목이 같은 후보들. 이 제목의 노래가 하나뿐인지 확인하는 데 사용.

        흔한 제목이거나, 재생 정보의 가수가 직접 부른 노래로 보이면 빈 목록
        """
        # 다른 문자로 적힌 이름은 같은 가수일 수 있음 (isegye idol, 이세계아이돌)
        names_others = any(_scripts([g.artist]) & _scripts([self._artist]) for g in self.guesses)
        if not (self._is_cover or names_others):
            return []
        return [c for c in candidates if any(_distinctiveness(t) >= 1 for t in self._shared_guesses(c))
                and (not has_mark(c.titles) or self._is_marked)]

    def near_length(self, candidates: Iterable[Candidate]) -> list[Candidate]:
        """같은 노래의 다른 녹음으로 볼 수 있는 길이의 후보를 잘 맞는 순서로 정렬. 길이를 모르면 모두 포함"""
        return self.rank_order(c for c in candidates if (self._duration_gap(c) or 0) <= _LOOSE_SEC)

    def _accepts_unverified(self, candidate: Candidate) -> bool:
        """추정한 곡명과 같고, 특징적인 제목일수록 길이 차이를 더 허용"""
        if not self._is_cover and _scripts([self._artist]) & _scripts(candidate.artists):
            return False   # 커버가 아닌데 같은 문자로 적힌 가수가 다르면 동명이곡
        level = max(map(_distinctiveness, self._shared_guesses(candidate)), default=0)
        gap = self._duration_gap(candidate)
        return gap is not None and level >= 1 and gap <= (_COVER_SEC if level >= 2 else _CLOSE_SEC)
