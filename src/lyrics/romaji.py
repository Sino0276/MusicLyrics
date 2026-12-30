"""로마자로 받아 적은 일본어 가사를 알아보고, 일본어로 적힌 가사와 같은 노래인지 비교.

같은 노래가 일본어와 로마자로 각각 등록된 경우가 많다. 로마자 가사에는 발음을 붙일 수 없으므로
일본어 가사가 있으면 그쪽을 고르기 위함이다. 비교에는 사전이 필요 없도록 가나 부분의 소리만 사용한다.
"""
import re
import unicodedata

from src.lyrics.language import detect_lyrics_lang, is_credit

_WORD = re.compile(r"[a-z']+")
# 로마자 표기로 읽을 수 있는 단어 (영어 단어는 대부분 자음으로 끝나거나 자음이 이어져 맞지 않음)
_ROMAJI_WORD = re.compile(
    r"(?:(?:[kgnhbpmrj]y|s?sh|[ct]?ch|t?ts|[kgsztdnhbpmyrwfj]|(?:kk|ss|tt|pp|gg|dd|bb|zz|jj)y?)?[aiueo]"
    r"|n(?![aiueoy])|m(?=[bp]))+")
_MIN_WORDS = 20          # 이보다 짧으면 우연히 맞을 수 있어 판단하지 않음
_ROMAJI_SHARE = 0.8      # 로마자 가사로 볼 단어 비율 (저장된 응답에서 로마자는 0.86 이상, 영어는 0.4 이하)

_KANA = re.compile(r"[ぁ-ゖァ-ヺー]+")
# 표기법마다 다르게 적는 소리를 하나로 맞춤 (shi = si, wo = o, 장음과 촉음은 생략)
_SOUNDS = [(re.compile(pattern), sound) for pattern, sound in (
    (r"sh", "sy"), (r"ch", "ty"), (r"ts", "t"), (r"j", "zy"), (r"y+i", "i"), (r"f", "h"), (r"dz", "z"),
    (r"wo", "o"), (r"d([iu])", r"z\1"), (r"ou", "o"), (r"m(?=[bp])", "n"), (r"(.)\1+", r"\1"))]
_FRAGMENT = 6            # 비교할 소리 조각의 글자 수
_MIN_FRAGMENTS = 20      # 가나가 거의 없는 가사는 우연히 맞을 수 있어 비교하지 않음
_SAME_SONG = 0.5         # 같은 노래로 볼 겹침 비율 (저장된 응답에서 같은 노래는 0.85 이상, 다른 노래는 0.2 이하)


def _plain_latin(text: str) -> str:
    """장음 부호 등을 뗀 소문자 (ō → o)"""
    return "".join(c for c in unicodedata.normalize("NFD", text.lower()) if not unicodedata.combining(c))


def is_romaji(lines: list[str]) -> bool:
    """로마자로 받아 적은 일본어 가사인지"""
    if detect_lyrics_lang(lines) != "en":
        return False
    text = _plain_latin(" ".join(line for line in lines if not is_credit(line)))
    words = [w for w in (word.replace("'", "") for word in _WORD.findall(text)) if w]
    return (len(words) >= _MIN_WORDS
            and sum(bool(_ROMAJI_WORD.fullmatch(w)) for w in words) >= len(words) * _ROMAJI_SHARE)


def _sound(latin: str) -> str:
    """로마자를 표기법과 띄어쓰기에 상관없이 비교할 수 있는 소리로 변환"""
    latin = re.sub(r"[^a-z]", "", _plain_latin(latin))
    for pattern, sound in _SOUNDS:
        latin = pattern.sub(sound, latin)
    return latin


def _kana_sound(kana: str) -> str:
    """가나를 소리로 변환. 유니코드 글자 이름(HIRAGANA LETTER KA)에 적힌 소리를 사용"""
    out = ""
    for char in kana:
        name = unicodedata.name(char, "").partition("LETTER ")[2].lower()
        small = name.startswith("small ")
        name = name.removeprefix("small ")
        if small and name == "tu":
            continue
        # きゃ → kya, ファ → ha: 작은 글자는 앞 글자의 모음을 대신함
        out = (out[:-1] if small else out) + name
    return _sound(out)


def is_same_song(romaji: list[str], japanese: list[str]) -> bool:
    """일본어 가사의 가나 부분이 로마자 가사에 같은 소리로 들어 있는지"""
    sung = _sound("".join(line for line in romaji if not is_credit(line)))
    sounds = [_kana_sound(kana) for line in japanese if not is_credit(line) for kana in _KANA.findall(line)]
    fragments = {s[i:i + _FRAGMENT] for s in sounds for i in range(len(s) - _FRAGMENT + 1)}
    return (len(fragments) >= _MIN_FRAGMENTS
            and sum(f in sung for f in fragments) >= len(fragments) * _SAME_SONG)


def is_japanese_version(japanese: list[str], romaji: list[str]) -> bool:
    """japanese가 로마자 가사 romaji와 같은 노래를 일본어로 적은 가사인지"""
    return detect_lyrics_lang(japanese) == "ja" and is_romaji(romaji) and is_same_song(romaji, japanese)
