"""영상 제목에서 곡명 추정.

가수 이름, 따옴표, 홍보 문구가 섞인 제목을 그대로 검색하면 찾지 못하므로, 곡명으로 보이는 부분만 골라낸다.
추정이 틀릴 수 있어 첫 검색에는 쓰지 않고, 실패했을 때 다시 검색하는 데만 사용한다.
"""
import re
from typing import Iterable, NamedTuple

from src.lyrics.normalizer import compare_key

_MAX_GUESSES = 3   # 서버에 요청을 많이 보내지 않도록 제한

# 곡명이 아닌 덧붙임: 【…】, 해시태그, @歌ってみた
_EXTRAS = re.compile(r"【[^】]*】|#\S+|[@＠]\S+")
# 제목 전체를 감싼 대괄호
_WRAPPED = re.compile(r"^\s*\[([^\[\]]*)\]\s*$")
# 따옴표로 감싼 곡명. don't 같은 낱말 속 기호는 제외
_QUOTED = re.compile(
    r"(?<!\w)'\s*([^'’]+(?:['’]\w[^'’]*)*?)\s*'(?!\w)|(?<!\w)‘\s*([^‘]+?)\s*’(?!\w)"
    r"|\"\s*([^\"]+?)\s*\"|“\s*([^”]+?)\s*”|「\s*([^」]+?)\s*」|『\s*([^』]+?)\s*』")
_PARENS = re.compile(r"[(（][^()（）]*[)）]|[\[［][^\[\]［］]*[\]］]")
# "[원제 / 원곡 가수]"
_ORIGINAL = re.compile(r"[\[［]([^\[\]［］/|ㅣ]+)[/|ㅣ]([^\[\]［］/|ㅣ]+)[\]］]")
_NOT_ORIGINAL = re.compile(r"가사|lyrics|해석|\bost\b|\brom\b", re.I)
_BARS = r"[/／|｜ㅣ┃│]"
_SEGMENTS = re.compile(_BARS + r"|\s[-–—]\s|\s-(?=\S)|(?<=\W)-\s")
# 곡명 바로 뒤의 괄호. 커버 영상에서는 대개 원곡 가수
_BESIDE = r"\s*[(（\[［]([^()（）\[\]［］/|ㅣ]+)[)）\]］]"
# 커버한 사람을 적은 부분
_COVERED_BY = re.compile(r"\bcover(?:ed)?\s*by\b.*", re.I)
_COVERED = re.compile(r"(?:\bcover\b|커버)(?!\s*(?:lyrics|가사))", re.I)
# 곡명 뒤에 이어지는 홍보·종류 표시. 여기부터 끝까지 버림
_PROMOTION = re.compile(
    r"\s(?:official|performance|special clip|(?:3d|live|duet|bass|guitar|piano|acoustic|arrange|remix)"
    r"(?: \w+)? (?:cover|ver)|cover|커버|lyrics?|가사|m/?v|pv|teaser|feat|ft|歌いました|歌ってみた|utattemita)(?!\w).*$", re.I)
_EDGES = " -–—~.,:✦♪*'\"‘’“”「」『』[]()"
# 한글 제목 옆에 적은 일본어 원제
_JAPANESE = re.compile(r"[぀-ヿ一-鿿々]+")
_HANGUL = re.compile(r"[가-힣]")


class SongGuess(NamedTuple):
    """추정한 곡 하나. 제목에 원곡 가수가 없으면 artist는 빈 문자열"""
    artist: str
    title: str
    is_title: bool = True   # False면 title이 가수 이름일 수도 있음 ("A - B"는 순서가 정해져 있지 않음)


def _clean(text: str) -> str:
    """괄호와 홍보 문구를 뺀 이름"""
    text = " ".join(_PARENS.sub(" ", text).split())
    return _PROMOTION.sub("", " " + text).strip(_EDGES)


def _take_quoted(text: str) -> tuple[str, str]:
    """(따옴표 속 곡명, 나머지 제목). 괄호 안이나 커버 표시 뒤의 따옴표는 곡명이 아니므로 제외"""
    for m in _QUOTED.finditer(text):
        before = _PARENS.sub("", text[:m.start()])
        name = next(filter(None, m.groups()))
        if _clean(name) and not re.search(r"[(（\[［]|\bcover\b", before, re.I):
            return name, f"{text[:m.start()]} | {text[m.end():]}"
    return "", text


def _split_names(text: str, own: set[str]) -> list[str]:
    """구분 기호로 나눈 이름들. 재생 중인 가수와 커버한 사람은 제외"""
    text = _PARENS.sub(" ", text)
    parts = _SEGMENTS.split(text)
    # "곡명 / 가수 cover"의 뒤는 커버한 사람이지만, "가수 - 곡명 cover"의 뒤는 곡명
    singer_last = len(parts) > 2 or re.search(_BARS, text)
    names = [_clean(part) for i, part in enumerate(parts)
             if not (i and singer_last and _COVERED.search(part))]
    return [name for name in names if compare_key(name) and compare_key(name) not in own]


def _singer_beside(name: str, text: str) -> str:
    """커버 영상의 곡명 바로 뒤 괄호에 적힌 이름"""
    beside = re.search(re.escape(name) + _BESIDE, text)
    return _clean(beside[1]) if beside and _COVERED.search(text) else ""


def _without_singer(name: str, text: str) -> str:
    """구분 기호 없이 "곡명 가수 cover"로 적었으면 마지막 낱말을 뺀 곡명, 아니면 빈 문자열"""
    if not re.search(re.escape(name) + r"\s+(?:cover|커버)(?!\w)", text, re.I):
        return ""
    return name.rpartition(" ")[0]


def guess_songs(title: str, own_names: Iterable[str]) -> list[SongGuess]:
    """제목에서 곡명으로 보이는 이름들 (가능성이 높은 순서). own_names는 재생 정보의 가수 이름(compare_key)"""
    own = set(own_names)
    text = _COVERED_BY.sub("", _EXTRAS.sub(" ", title))
    text = _WRAPPED.sub(r"\1", text)
    quoted, rest = _take_quoted(text)
    names = _split_names(rest, own)
    quoted_names = _split_names(quoted, own)

    if quoted_names and (names or len(quoted_names) == 1):   # 따옴표 속의 "/"는 같은 곡명의 다른 표기
        guesses = [SongGuess(names[-1] if names else "", name) for name in quoted_names]
    else:
        names = quoted_names or names
        if len(names) == 1:
            guesses = [SongGuess(_singer_beside(names[0], text), names[0]),
                       SongGuess("", _without_singer(names[0], text))]
        else:   # "곡명 - 가수", "가수 - 곡명", "커버한 사람 - 곡명 / 가수"
            guesses = [SongGuess(artist, name, False) for artist, name in
                       [*zip(names[1:2], names), *zip(names, names[1:2]), *zip(names[2:3], names[1:])]]

    original = _ORIGINAL.search(text)
    if original and not _NOT_ORIGINAL.search(original.group()):
        guesses.insert(1, SongGuess(_clean(original[2]), _clean(original[1]), False))
    for guess in guesses[:]:
        japanese = _JAPANESE.search(guess.title)
        if japanese and _HANGUL.search(guess.title):
            guesses.insert(0, SongGuess(guess.artist, japanese.group()))
    return [g for g in dict.fromkeys(guesses) if compare_key(g.title)][:_MAX_GUESSES]
