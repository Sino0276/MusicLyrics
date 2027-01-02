"""제목에 적힌 다른 언어 버전 표시 (KR Version, 日本語版, 한국어 버전).

같은 노래를 다른 언어로 부른 버전은 제목과 곡 길이가 같아도 가사가 다르므로, 표시된 언어로 가사를 구분한다.
"""
import re
from collections import Counter
from functools import lru_cache
from typing import Iterable

from src.lyrics.language import detect_script, is_credit, is_cyrillic
from src.lyrics.romaji import is_romaji

# 언어 → (영어로 적는 이름, 한글로 적는 이름, 한자·가나로 적는 이름)
_NAMES = {
    "ko": ("korean|kor|kr", "한국어|한글|한국말", "韓国語|韩国语|韓國語|韩文|韓文|韩语|韓語"),
    "ja": ("japanese|jpn?", "일본어|일어", "日本語|日本语|日文|日语|日語"),
    "zh-CN": ("chinese|chn|cn|mandarin", "중국어", "中国語|中国语|中國語|中文|(?<![韩韓中])(?:国语|國語)"),
    "en": ("english|eng?", "영어|영문", "英語|英文|英语"),
    "ru": ("russian|rus", "러시아어", "ロシア語|俄语|俄文"),
    "es": ("spanish", "스페인어", "スペイン語"),
    "fr": ("french", "프랑스어", "フランス語"),
    "de": ("german", "독일어", "ドイツ語"),
    "it": ("italian", "이탈리아어", "イタリア語"),
    "pt": ("portuguese", "포르투갈어", "ポルトガル語"),
    "th": ("thai", "태국어", "タイ語"),
    "vi": ("vietnamese", "베트남어", "ベトナム語"),
    "id": ("indonesian", "인도네시아어", "インドネシア語"),
}
_VERSION = r"ver(?:sion)?(?![a-z])"
_NOT_IN_WORD = r"(?<![a-z0-9À-ɏ])"


def _mark(latin: str, hangul: str, kanji: str, extra: str = "") -> str:
    """언어의 이름 뒤에 버전이라는 말이 붙은 표시의 정규식"""
    return (rf"{_NOT_IN_WORD}(?:{latin})[\s.\-]*(?:{_VERSION}{extra})"
            rf"|(?:{hangul})\s*(?:버[전젼]|{_VERSION})|(?:{kanji})\s*(?:版|{_VERSION}|バージョン|ヴァージョン)")


_MARKS = {language: re.compile(_mark(*names), re.I) for language, names in _NAMES.items()}
_LANGUAGE_NAMES = {language: rf"{_NOT_IN_WORD}(?:{latin})(?![a-z])|{hangul}|{kanji}"
                   for language, (latin, hangul, kanji) in _NAMES.items()}
# 여러 언어를 섞어 부른 버전(KOR/ENG Ver., 한국어/일본어 버전)에서 마지막 언어 앞에 적힌 이름들
_OTHERS = rf"(?:(?:{'|'.join(_LANGUAGE_NAMES.values())})\.?\s*(?:[/／&＆,，、+＋・·ㆍ|｜]|and(?![a-z]))\s*)+"
_LIST = re.compile(rf"{_OTHERS}(?:{'|'.join(_mark(*names) for names in _NAMES.values())})", re.I)
# "Korean cover"는 한국어로 불렀다는 뜻일 수도, 한국인이 불렀다는 뜻일 수도 있어 언어를 정할 때는 쓰지 않음
_ANY = "|".join(_mark(*names, extra=r"|cover(?![a-z])") for names in _NAMES.values())
_ANY = rf"(?:{_OTHERS})?(?:{_ANY})"
_ANY_MARK = re.compile(rf"-{_ANY}\.?-|[(\[（［【「~〜～]?\s*{_ANY}\.?\s*[)\]）］】」~〜～]?", re.I)


@lru_cache(maxsize=1024)
def _languages_of(text: str) -> frozenset[str]:
    listed = "\n".join(part.group() for part in _LIST.finditer(text))
    return frozenset(language for language, mark in _MARKS.items()
                     if mark.search(text) or re.search(_LANGUAGE_NAMES[language], listed, re.I))


def version_languages(titles: Iterable[str]) -> frozenset[str]:
    """제목에 적힌 버전의 언어들. 섞어 부른 버전(KOR/ENG Ver.)이면 여럿, 표시가 없으면 빈 집합"""
    return _languages_of("\n".join(titles))


def version_language(titles: Iterable[str]) -> str:
    """한 언어로만 부른 버전이면 그 언어. 표시가 없거나 여러 언어가 적혀 있으면 빈 문자열"""
    languages = version_languages(titles)
    return next(iter(languages)) if len(languages) == 1 else ""


def has_mark(titles: Iterable[str]) -> bool:
    """다른 언어로 바꿔 부른 노래일 수 있다는 표시가 있는지"""
    return any(map(_ANY_MARK.search, titles))


def without_mark(title: str) -> str:
    """버전 표시를 뺀 제목 (To Be Continued (KR Version) → To Be Continued). 표시뿐이면 그대로"""
    rest, count = _ANY_MARK.subn(" ", title)
    return rest.strip(" -–/") or title if count else title


def is_sung_in(language: str, lines: list[str]) -> bool:
    """가사가 그 언어로 부른 것으로 보이는지. 영어를 섞어 부르는 노래가 많으므로 영어가 아닌 줄끼리 비교"""
    body = [line for line in lines if line.strip() and not is_credit(line)]
    scripts = Counter(map(detect_script, body))
    foreign = len(body) - scripts["en"]   # 한글, 가나, 한자가 있는 줄
    if language == "ru":
        return is_cyrillic("".join(body))
    if language not in ("ko", "ja", "zh-CN"):   # 알파벳으로 적는 언어끼리는 구분하지 않음
        return 0 < len(body) >= foreign * 2 and not is_romaji(body)
    if language == "ja" and is_romaji(body):
        return True
    # 줄마다 발음과 번역을 함께 적은 가사도 있으므로 넷 중 하나면 인정
    return scripts[language] > 0 and scripts[language] * 4 >= foreign
