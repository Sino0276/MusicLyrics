"""일본어 형태소별 읽기 결정.

사전(sudachi)이 준 읽기를 문맥에 맞게 바로잡는다. 틀린 읽기를 발견하면
항상 한 가지로 읽는 단어는 _FIXED, 앞뒤에 따라 달라지면 _contextual에 추가한다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from src.lyrics.japanese_number import from_kanji, read, read_number

KANJI = re.compile(r"[一-鿿々]")

# 사전은 격식체나 인명으로 읽지만 가사에서는 이렇게 읽는 단어
_FIXED = {
    "私": "ワタシ", "明日": "アシタ", "身体": "カラダ", "言う": "イウ", "愛": "アイ",
    "一途": "イチズ", "一千": "イッセン", "一回": "イッカイ", "正義": "セイギ", "正気": "ショウキ",
    "四方": "シホウ", "春風": "ハルカゼ", "海月": "クラゲ", "塵": "チリ",
    "素振り": "ソブリ", "性根": "ショウネ", "雑言": "ゾウゴン", "瞬く": "マタタク",
    "求め行く": "モトメユク", "酩酩": "メイメイ", "こんにちは": "コンニチワ", "こんばんは": "コンバンワ",
}
# 조사로 쓰일 때 소리가 달라지는 글자
_PARTICLES = {"は": "ワ", "へ": "エ"}
# 한자어의 일부가 아니라 홀로 쓰이면 훈독하는 글자
_STANDALONE = {
    "光": "ヒカリ", "心": "ココロ", "種": "タネ", "皆": "ミナ", "鏡": "カガミ",
    "箱": "ハコ", "夢": "ユメ", "海": "ウミ", "星": "ホシ", "今": "イマ",
}
# 一つ, 二つ …
_NATIVE_NUMBERS = dict(zip("一二三四五六七八九", "ヒト フタ ミッ ヨッ イツ ムッ ナナ ヤッ ココノ".split()))
# 사전이 단위로 표시하지 않았지만 수와 이어 읽는 말
_NOUN_COUNTERS = {"人", "曲", "話", "世紀", "分", "発", "冊", "拍", "拍子", "軒"}
# '~한 식으로'의 뜻일 때만 フウ
_MANNER_BEFORE_KAZE = {"あんな", "こんな", "そんな", "どんな", "いう"}
# '온 ~에'의 뜻으로 中를 ジュウ로 읽는 앞말
_THROUGHOUT = {"身体", "体", "世界", "街", "国", "日", "今日", "明日", "晩", "年", "今年"}
# 사전이 수와 단위를 묶어 인명으로 보기도 하는 단위 (三本 ミモト, 千年 チトセ)
_NAME_COUNTERS = {"年": "ネン", "日": "ニチ", "本": "ホン", "歩": "ホ", "曲": "キョク", "章": "ショウ", "分": "フン", "円": "エン"}
_NUMBER_AS_NAME = re.compile(f"([一二三四五六七八九十百千万億]+)([{''.join(_NAME_COUNTERS)}]?)")
# 수로 세는 말이 아니라 통째로 읽는 말
_PHRASES = {"三日月": "ミカヅキ", "三日三晩": "ミッカミバン", "三千世界": "サンゼンセカイ", "一石二鳥": "イッセキニチョウ"}
_LIST_MARKS = tuple("、・〜～~,，")
_H_TO_P = str.maketrans("ハヒフヘホ", "パピプペポ")


@dataclass
class Word:
    surface: str
    pos: tuple
    reading: str     # 사전 읽기 → resolve 이후 최종 읽기


_EDGE = Word("", ("", "", "", ""), "")


def is_counter(word: Word) -> bool:
    """수를 세는 단위(回, 歩, 年 …)인지"""
    return "助数詞" in word.pos[1] or "助数詞" in word.pos[2] or word.surface in _NOUN_COUNTERS


def _read_nani(following: Word) -> str:
    """何 — 단위나 だ/で/と/の 앞에서는 ナン, 그 외에는 ナニ"""
    if following.surface[:1] in ("一", "ひ"):    # 何一つ
        return "ナニ"
    if following.pos[1] == "数詞" or is_counter(following):
        return "ナン"
    is_function_word = following.pos[0] in ("助詞", "助動詞", "接続詞", "形状詞")
    return "ナン" if is_function_word and following.surface[:1] in tuple("だでとのてなっ") else "ナニ"


def _is_side_of(prev: Word) -> bool:
    """側가 '~쪽'의 뜻인지 (反対側, 女側). 아니면 '곁'의 뜻 (ずっと側に, 君の側で, 一番側で)"""
    return prev.pos[0] == "接頭辞" or prev.pos[0] == "名詞" and prev.pos[2] != "副詞可能"


def _contextual(prev: Word, word: Word, following: Word) -> str | None:
    """앞뒤 단어에 따라 달라지는 읽기. 해당 없으면 None"""
    surface = word.surface
    if surface in _PARTICLES and word.pos[0] == "助詞":
        return _PARTICLES[surface]
    if surface == "何":
        return _read_nani(following)
    if surface == "君" and prev.pos[2] != "人名":
        return "キミ"
    if surface == "方" and word.pos[0] == "名詞" and prev.surface not in ("この", "その", "あの", "どの"):
        return "ホウ"
    if surface == "風" and word.pos[0] != "接尾辞" and not KANJI.search(prev.surface[-1:]):
        if prev.surface in _MANNER_BEFORE_KAZE:
            return "フウ"
        return None if prev.surface in ("な", "た") else "カゼ"    # 吹いた風 / 疲れた風
    if surface == "中" and prev.surface in _THROUGHOUT:
        return "ジュウ"
    if surface == "話" and prev.surface.startswith("第"):    # 第一話
        return "ワ"
    if surface == "四六" and following.surface == "時":    # 四六時中
        return "シロク"
    if surface == "一" and following.surface == "晩":
        return "ヒト"
    if surface == "側" and not _is_side_of(prev):
        return "ソバ"
    if surface == "良い" and "良い" not in (prev.surface, following.surface) \
            and (following.pos[0] != "名詞" or following.surface == "感じ" or prev.surface == "気持ち"):
        return "イイ"    # 良い子, 良い夢처럼 명사를 꾸미면 ヨイ로도 부르므로 그대로 둠
    if surface == "新" and prev.surface == "真っ":
        return "サラ"
    if surface in _NATIVE_NUMBERS and following.surface == "つ":
        return _NATIVE_NUMBERS[surface]
    if surface in _STANDALONE and not KANJI.search(prev.surface[-1:]):
        return _STANDALONE[surface]
    return None


def _join_counter(number: Word, counter: Word) -> None:
    """수사와 단위가 이어질 때의 소리 변화: 一回 イッカイ, 一歩 イッポ, 四年 ヨネン"""
    head = counter.reading[:1]
    if head in tuple("カキクケコハヒフヘホパピプペポ"):
        endings = ("イチ", "ハチ", "ロク", "ャク", "ジュウ")
    elif head in tuple("サシスセソタチツテト"):
        endings = ("イチ", "ハチ", "ジュウ")
    else:
        return
    if counter.reading == "パーセント" and number.reading.endswith("ャク"):   # 百パーセント
        return
    if number.reading.endswith(endings):
        number.reading = number.reading[:-1] + "ッ"
        counter.reading = head.translate(_H_TO_P) + counter.reading[1:]


def _split_name(word: Word) -> list[Word]:
    """인명으로 잘못 본 수(三千 ミチ, 三本 ミモト)를 수와 단위로 나눔. 그 밖의 단어는 그대로"""
    parts = _NUMBER_AS_NAME.findall(word.surface)
    is_bare = len(word.surface) > 1 and parts == [(word.surface, "")]
    if word.pos[1] == "数詞" or word.surface == "八百万" or not (is_bare or word.pos[1] == "固有名詞") \
            or "".join(map("".join, parts)) != word.surface or not all(from_kanji(number) for number, _ in parts):
        return [word]
    split = []
    for number, counter in parts:
        split.append(Word(number, ("名詞", "数詞", "*", "*"), read(from_kanji(number))))
        if counter:
            split.append(Word(counter, ("名詞", "普通名詞", "助数詞可能", "*"), _NAME_COUNTERS[counter]))
    return split


def _join_phrases(words: list[Word]) -> list[Word]:
    """여러 단어로 나뉜 _PHRASES의 말을 한 단어로 합침"""
    joined, i = [], 0
    while i < len(words):
        for end in range(i + 2, min(i + 4, len(words)) + 1):
            surface = "".join(word.surface for word in words[i:end])
            if surface in _PHRASES:
                joined.append(Word(surface, ("名詞", "普通名詞", "一般", "*"), _PHRASES[surface]))
                i = end
                break
        else:
            joined.append(words[i])
            i += 1
    return joined


def _find_numbers(words: list[Word]) -> list[Word]:
    """수를 인명으로 본 단어를 나누고, 그 때문에 끊긴 수(千三 + 百)를 이음"""
    found: list[Word] = []
    for word in (part for word in words for part in _split_name(word)):
        if found and found[-1].pos[1] == word.pos[1] == "数詞" and from_kanji(found[-1].surface + word.surface):
            found[-1].surface += word.surface
        else:
            found.append(word)
    return found


def _read_numbers(words: list[Word]) -> None:
    """수와 단위의 읽기를 확정"""
    for i, number in enumerate(words):
        if number.pos[1] != "数詞" or not KANJI.search(number.surface):
            continue
        before = words[i - 1] if i else _EDGE
        counter, *rest = words[i + 1:i + 4] or [_EDGE]
        has_counter = is_counter(counter)
        if counter.surface == "分" and counter.reading == "ブン" and from_kanji(number.surface) \
                and not (len(rest) == 2 and rest[0].surface == "の" and rest[1].pos[1] == "数詞"):   # 三分の一
            counter.reading = "フン"
        number.reading, reading = read_number(
            number.surface, number.reading, counter.surface if has_counter else "", counter.reading, before.surface,
            is_listed=i > 1 and before.surface in _LIST_MARKS and words[i - 2].pos[1] == "数詞")
        if has_counter:
            counter.reading = reading
            _join_counter(number, counter)


def resolve(words: list[Word]) -> list[Word]:
    """단어들의 읽기를 문맥에 맞게 확정"""
    words = _find_numbers(_join_phrases(words))
    for i, word in enumerate(words):
        prev = words[i - 1] if i else _EDGE
        following = words[i + 1] if i + 1 < len(words) else _EDGE
        fixed = _FIXED.get(word.surface) or _PHRASES.get(word.surface) or _contextual(prev, word, following)
        if fixed:
            word.reading = fixed
        elif word.pos[0] == "接続詞" and word.surface.endswith("は"):   # では, または
            word.reading = word.reading[:-1] + "ワ"
    _read_numbers(words)
    return words
