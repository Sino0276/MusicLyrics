"""일본어 형태소별 읽기 결정.

사전(sudachi)이 준 읽기를 문맥에 맞게 바로잡는다. 틀린 읽기를 발견하면
항상 한 가지로 읽는 단어는 _FIXED, 앞뒤에 따라 달라지면 _contextual에 추가한다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from src.lyrics.japanese_number import read_number

KANJI = re.compile(r"[一-鿿々]")

# 사전은 격식체나 인명으로 읽지만 가사에서는 이렇게 읽는 단어
_FIXED = {
    "私": "ワタシ", "明日": "アシタ", "身体": "カラダ", "言う": "イウ", "愛": "アイ",
    "一途": "イチズ", "一千": "イッセン", "一回": "イッカイ", "正義": "セイギ", "正気": "ショウキ",
    "四方": "シホウ", "春風": "ハルカゼ", "海月": "クラゲ", "塵": "チリ",
    "素振り": "ソブリ", "性根": "ショウネ", "雑言": "ゾウゴン", "瞬く": "マタタク",
    "求め行く": "モトメユク", "三本": "サンボン", "三百": "サンビャク", "酩酩": "メイメイ", "こんにちは": "コンニチワ", "こんばんは": "コンバンワ",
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
_NOUN_COUNTERS = {"人", "曲", "話", "世紀"}
# '~한 식으로'의 뜻일 때만 フウ
_MANNER_BEFORE_KAZE = {"あんな", "こんな", "そんな", "どんな", "いう"}
# '온 ~에'의 뜻으로 中를 ジュウ로 읽는 앞말
_THROUGHOUT = {"身体", "体", "世界", "街", "国", "日", "今日", "明日", "晩", "年", "今年"}
_H_TO_P = str.maketrans("ハヒフヘホ", "パピプペポ")


@dataclass
class Word:
    surface: str
    pos: tuple
    reading: str     # 사전 읽기 → resolve 이후 최종 읽기


_EDGE = Word("", ("", "", "", ""), "")


def is_counter(pos: tuple) -> bool:
    """수를 세는 단위(回, 歩, 年 …)인지"""
    return "助数詞" in pos[1] or "助数詞" in pos[2]


def _read_nani(following: Word) -> str:
    """何 — 단위나 だ/で/と/の 앞에서는 ナン, 그 외에는 ナニ"""
    if following.surface[:1] in ("一", "ひ"):    # 何一つ
        return "ナニ"
    if following.pos[1] == "数詞" or is_counter(following.pos):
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


def resolve(words: list[Word]) -> list[Word]:
    """단어들의 읽기를 문맥에 맞게 확정"""
    for i, word in enumerate(words):
        prev = words[i - 1] if i else _EDGE
        following = words[i + 1] if i + 1 < len(words) else _EDGE
        fixed = _FIXED.get(word.surface) or _contextual(prev, word, following)
        if fixed:
            word.reading = fixed
        elif word.pos[0] == "接続詞" and word.surface.endswith("は"):   # では, または
            word.reading = word.reading[:-1] + "ワ"
    for i, number in enumerate(words):
        if number.pos[1] != "数詞" or not KANJI.search(number.surface):
            continue
        counter = words[i + 1] if i + 1 < len(words) else _EDGE
        has_counter = is_counter(counter.pos) or counter.surface in _NOUN_COUNTERS
        number.reading, reading = read_number(
            number.surface, number.reading, counter.surface if has_counter else "", counter.reading,
            words[i - 1].surface if i else "")
        if has_counter:
            counter.reading = reading
            _join_counter(number, counter)
    return words
