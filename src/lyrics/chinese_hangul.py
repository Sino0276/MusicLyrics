"""중국어 → 한글 발음 (국립국어원 외래어 표기법의 중국어 규칙, 성조 생략)"""
from __future__ import annotations

import re

_ONSETS = "ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ"
_INITIALS = {
    "b": "ㅂ", "p": "ㅍ", "m": "ㅁ", "f": "ㅍ", "d": "ㄷ", "t": "ㅌ", "n": "ㄴ", "l": "ㄹ",
    "g": "ㄱ", "k": "ㅋ", "h": "ㅎ", "j": "ㅈ", "q": "ㅊ", "x": "ㅅ", "zh": "ㅈ", "ch": "ㅊ",
    "sh": "ㅅ", "r": "ㄹ", "z": "ㅉ", "c": "ㅊ", "s": "ㅆ", "": "ㅇ",
}
# 운모 → 초성이 ㅇ인 한글 (v는 ü)
_FINALS = {
    "a": "아", "o": "오", "e": "어", "ê": "에", "i": "이", "u": "우", "v": "위",
    "ai": "아이", "ei": "에이", "ao": "아오", "ou": "어우",
    "an": "안", "en": "언", "ang": "앙", "eng": "엉", "er": "얼", "ong": "웅",
    "ia": "야", "io": "요", "ie": "예", "iai": "야이", "iao": "야오", "iou": "유",
    "ian": "옌", "in": "인", "iang": "양", "ing": "잉", "iong": "융",
    "ua": "와", "uo": "워", "uai": "와이", "uei": "우이", "uan": "완", "uen": "운",
    "uang": "왕", "ueng": "웡", "ve": "웨", "van": "위안", "vn": "윈",
}
# 성모 없이 쓰일 때 달라지는 운모 (wei, wen)
_FINALS_ALONE = {"uei": "웨이", "uen": "원"}
# 혀끝소리 뒤의 i는 '으'
_APICAL = ("zh", "ch", "sh", "r", "z", "c", "s")
# ㅈ, ㅉ, ㅊ 뒤에서는 이중 모음을 쓰지 않음: 쟈 → 자
_PLAIN_VOWELS = {2: 0, 3: 1, 6: 4, 7: 5, 12: 8, 17: 13}    # ㅑㅒㅕㅖㅛㅠ → ㅏㅐㅓㅔㅗㅜ

_NON_CHINESE = "\0"   # 한자가 아닌 부분의 표시
_SPACE_BEFORE_CLOSING = re.compile(r"\s+([，。！？、；：,.!?;:)）」』》”’…])")
_SPACE_AFTER_OPENING = re.compile(r"([(（「『《“‘])\s+")


def _syllable(initial: str, final: str) -> str:
    """성모 + 운모 → 한글. 표에 없는 소리는 병음 그대로"""
    if final == "i" and initial in _APICAL:
        base = "으"
    else:
        base = (_FINALS_ALONE.get(final) if not initial else None) or _FINALS.get(final)
    if base is None or initial not in _INITIALS:
        return initial + final
    onset = _INITIALS[initial]
    vowel, coda = divmod((ord(base[0]) - 0xAC00) % 588, 28)
    if onset in "ㅈㅉㅊ":
        vowel = _PLAIN_VOWELS.get(vowel, vowel)
    return chr(0xAC00 + _ONSETS.index(onset) * 588 + vowel * 28 + coda) + base[1:]


def chinese_to_hangul(text: str) -> str | None:
    """중국어 문장 → 글자 단위로 띄어 쓴 한글 발음. pypinyin이 없으면 None"""
    try:
        from pypinyin import Style, lazy_pinyin  # type: ignore
    except ImportError:
        return None
    initials, finals = (
        lazy_pinyin(text, style=style, strict=True, errors=lambda part: _NON_CHINESE + part)
        for style in (Style.INITIALS, Style.FINALS))
    parts = [final[1:].strip() if final.startswith(_NON_CHINESE) else _syllable(initial, final)
             for initial, final in zip(initials, finals, strict=True)]
    joined = _SPACE_BEFORE_CLOSING.sub(r"\1", " ".join(p for p in parts if p))
    return _SPACE_AFTER_OPENING.sub(r"\1", joined)
