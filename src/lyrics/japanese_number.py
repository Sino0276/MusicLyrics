"""일본어 숫자 읽기.

아라비아 숫자를 한자로 바꿔 사전이 단위와 함께 읽게 하고(13秒 → 十三秒), 사전이 틀리는
읽기를 바로잡는다(三百 サンビャク, 九時 クジ, 二日 フツカ). 단위에 따라 달라지는 읽기는 아래 표에 추가한다.
"""
from __future__ import annotations

import re
import unicodedata

_DIGITS = dict(enumerate("イチ ニ サン ヨン ゴ ロク ナナ ハチ キュウ".split(), 1))
# 자리의 읽기. 앞의 숫자와 이어질 때 소리가 바뀌는 것은 따로 적음
_PLACES = (
    (1000, "千", "セン", {1: "セン", 3: "サンゼン", 8: "ハッセン"}),
    (100, "百", "ヒャク", {1: "ヒャク", 3: "サンビャク", 6: "ロッピャク", 8: "ハッピャク"}),
    (10, "十", "ジュウ", {1: "ジュウ"}),
)
_GROUPS = ((10 ** 8, "億", "オク"), (10 ** 4, "万", "マン"), (1, "", ""))
_KANJI_DIGITS = "〇一二三四五六七八九"
_MAX = 10 ** 12

# 단위 앞에서 달라지는 끝자리의 읽기
_LAST_DIGIT = {
    "月": {4: "シ", 7: "シチ", 9: "ク"}, "時": {4: "ヨ", 7: "シチ", 9: "ク"}, "時間": {4: "ヨ", 7: "シチ", 9: "ク"},
    "時半": {4: "ヨ", 7: "シチ", 9: "ク"}, "年": {4: "ヨ"}, "年間": {4: "ヨ"}, "年生": {4: "ヨ"},
    "人": {4: "ヨ"}, "人組": {4: "ヨ"}, "円": {4: "ヨ"}, "畳": {4: "ヨ"},
}
# 날짜와 날수
_DAYS = {2: "フツカ", 3: "ミッカ", 4: "ヨッカ", 5: "イツカ", 6: "ムイカ", 7: "ナノカ", 8: "ヨウカ", 9: "ココノカ",
         10: "トオカ", 14: "ジュウヨッカ", 20: "ハツカ", 24: "ニジュウヨッカ"}
# 三, 千, 万, 何 뒤에서 달라지는 단위의 읽기
_AFTER_THREE = {"本": "ボン", "匹": "ビキ", "杯": "バイ", "階": "ガイ", "歩": "ポ", "分": "プン", "分間": "プンカン",
                "泊": "パク", "拍": "パク", "発": "パツ", "軒": "ゲン", "足": "ゾク"}
# 사전이 단위가 아닌 말로 읽는 것
_COUNTER_READINGS = {"杯": "ハイ", "話": "ワ", "本": "ホン", "歩": "ホ", "拍子": "ビョウシ"}

# 기호와 로마자로 적는 단위
_UNITS = {"%": "パーセント", "mm": "ミリ", "cm": "センチ", "m": "メートル", "km": "キロ", "mg": "ミリグラム", "g": "グラム",
          "kg": "キロ", "℃": "度", "°C": "度"}
_LATIN = "0-9０-９A-Za-zＡ-Ｚａ-ｚ"
_JAPANESE = "ぁ-ゖァ-ヺー一-鿿々〆"
_NUMBER = re.compile(
    rf"(?<![{_LATIN}#＃])(?<![{_LATIN}][.,:/．，：／-])"      # 3.14, 7:00, MP3처럼 숫자만 떼어 읽을 수 없는 것은 제외
    r"([0-9０-９]{1,3}(?:,[0-9]{3})+|[0-9０-９]+)"
    rf"(?:([%％㎜㎝㎞㎎㎏℃]|°C|[kcm]?m|[km]?g)(?![{_LATIN}])|(?![{_LATIN}]|[.,:/．，：／-][{_LATIN}]))")
# 10分, 30分. 十分으로 바꾸면 사전이 뒤에 오는 말에 따라 '충분'으로 읽으므로 분까지 미리 읽음.
# 10分の1과, 사전이 맞게 읽는 10分間, 10分後는 제외
_TENS_OF_MINUTES = re.compile(
    rf"(?<![{_LATIN}#＃])(?<![{_LATIN}][.,:/．，：／-])([0-9０-９]*[1-9１-９][0０])分(?![間後]|の[0-9０-９{_KANJI_DIGITS}十])")

# 1, 2, 3처럼 늘어놓은 수의 뒤쪽. 영어로 세기도 하므로 읽지 않음
_YEAR = re.compile(f"[{_KANJI_DIGITS[1:]}][{_KANJI_DIGITS}]{{3}}(?=年)")   # 二〇二四年
_LISTED = re.compile(r"[0-9０-９]\s*[,，、・\s]\s*$")


def to_kanji(number: int) -> str:
    """1~9999억을 한자로. 1000 → 千, 10000 → 一万, 10000000 → 一千万"""
    written = ""
    for size, name, _ in _GROUPS:
        group = number // size % 10000
        for place, kanji, _, _ in _PLACES:
            digit = group // place % 10
            if digit:
                is_bare = digit == 1 and not (place == 1000 and size > 1)
                written += ("" if is_bare else _KANJI_DIGITS[digit]) + kanji
        if group % 10:
            written += _KANJI_DIGITS[group % 10]
        written += name if group else ""
    return written


def from_kanji(text: str) -> int | None:
    """한자로 쓴 수. 二〇二四처럼 자릿수로 쓰지 않은 것은 None"""
    total = group = digit = 0
    sizes = {name: size for size, name, _ in _GROUPS if name}
    places = {kanji: place for place, kanji, _, _ in _PLACES}
    for char in text:
        if char in sizes:
            total += (group + digit) * sizes[char]
            group = digit = 0
        elif char in places:
            group += (digit or 1) * places[char]
            digit = 0
        elif char in _KANJI_DIGITS[1:]:
            digit = _KANJI_DIGITS.index(char)
        else:
            return None
    total += group + digit
    return total if 0 < total < _MAX and to_kanji(total) == text else None


def read(number: int) -> str:
    """수의 기본 읽기"""
    reading = ""
    for size, _, name in _GROUPS:
        group = number // size % 10000
        for place, _, unit, changed in _PLACES:
            digit = group // place % 10
            if digit == 1 and place == 1000 and size > 1:
                reading += "イッセン"
            elif digit:
                reading += changed.get(digit) or _DIGITS[digit] + unit
        reading += _DIGITS.get(group % 10, "") + (name if group else "")
    return reading


def write_digits(text: str) -> str:
    """일본어 문장 속의 아라비아 숫자를 한자로 바꿈. 어떻게 부르는지 알 수 없는 것(1, 2, 3 / 4443で)은 그대로 둠"""
    def _replace(match: re.Match) -> str:
        digits = unicodedata.normalize("NFKC", match[1]).replace(",", "")
        unit = _UNITS[unicodedata.normalize("NFKC", match[2])] if match[2] else ""
        before, after = text[:match.start()][-1:], unit or text[match.end():][:1]
        number = int(digits)
        if len(digits) > 1 and digits[0] == "0" or number >= _MAX or after in ("万", "億") and number >= 10000:
            return match[0]
        has_unit = bool(re.match("[一-鿿々ァ-ヺ]", after)) or after == "つ" and 0 < number < 10
        if not has_unit:
            is_in_sentence = re.match("[ぁ-ゖ]", after) or re.match("[ぁ-ゖ一-鿿々]", before)
            if not is_in_sentence or number >= 1000 and number % 1000 or after == "つ" \
                    or _LISTED.search(text[:match.start()]):
                return match[0]
        if number == 800 and after == "万":   # 八百万로 쓰면 ヤオヨロズ로 읽음
            return read(number)
        if number == 0:
            return ("零" if after in ("時", "点") else "ゼロ") + unit
        if number == 1000 and after in ("万", "億"):
            return "一千"
        return to_kanji(number) + unit
    text = _YEAR.sub(lambda m: to_kanji(int("".join(str(_KANJI_DIGITS.index(c)) for c in m[0]))), text)
    text = _TENS_OF_MINUTES.sub(lambda m: read(int(m[1]))[:-1] + "ップン", text)   # ジュウ → ジュップン
    return _NUMBER.sub(_replace, text)


def read_number(text: str, reading: str, counter: str, counter_reading: str, before: str,
                is_listed: bool = False) -> tuple[str, str]:
    """(수, 단위)의 읽기. reading과 counter_reading은 사전의 읽기, before는 수의 앞말, is_listed는 2、3日의 3인지"""
    number = from_kanji(text)
    counter_reading = _COUNTER_READINGS.get(counter, counter_reading)
    if text[-1] in "三千万何" and counter in _AFTER_THREE and counter_reading[:1] in "カケソハヒフホ":
        counter_reading = _AFTER_THREE[counter]
    if number is None:
        return reading, counter_reading
    if len(text) > 1 or counter == "羽" or counter and reading == "シ":   # あと四秒를 アトシ로 읽음
        reading = read(number)
    last = number % 10
    if counter == "日間":
        day = _DAYS.get(number, "")
        return (day[:-1], day[-1] + "カン") if day else (read(number), "ニチカン")
    if counter == "日" and is_listed:
        return read(number), "ニチ"
    if counter == "日" and (day := "ツイタチ" if number == 1 and before == "月" else _DAYS.get(number)):
        return day[:-1], day[-1]
    if counter == "月" and counter_reading != "ガツ":   # 一月 ヒトツキ
        return reading, counter_reading
    if changed := _LAST_DIGIT.get(counter, {}).get(last):
        reading = read(number)[:-len(_DIGITS[last])] + changed
    elif last == 4 and counter in ("分", "分間") and counter_reading.startswith("フン"):
        counter_reading = "プ" + counter_reading[1:]
    return reading, counter_reading
