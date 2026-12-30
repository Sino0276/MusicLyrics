"""가사 발음 표기.

일본어: 문맥에 맞는 읽기(가타카나, japanese_reading.py)를 구한 뒤 한글/로마자로 변환
중국어: 한글(chinese_hangul.py) 또는 병음
※ sudachipy가 없으면 pykakasi로 대체하고, 둘 다 없으면 발음을 표시하지 않는다.
"""
from __future__ import annotations

import gc
import logging
import re
import sqlite3
import sys
import threading
import unicodedata
from functools import lru_cache
from importlib.metadata import PackageNotFoundError, version

from src.log import describe
from src.lyrics import cache as lyric_cache
from src.lyrics.chinese_hangul import chinese_to_hangul
from src.lyrics.japanese_reading import KANJI, Word, is_counter, resolve
from src.lyrics.language import is_credit

log = logging.getLogger(__name__)
_lock = threading.Lock()   # 발음을 만드는 도중에 다른 곡이 사전을 내리지 않게 함

_JAPANESE = re.compile(r"[ぁ-ゖァ-ヺー一-鿿々]")
_HALF_WIDTH_KANA = re.compile(r"[ｦ-ﾟ]+")
# 글자와 합쳐지지 않고 남은 탁점 (あ゙ 등)
_LOOSE_VOICING_MARKS = re.compile(r"[\u3099\u309a゛゜]")
# 가사에 병기된 독음: 本気(マジ) → マジ
_FURIGANA = re.compile(r"([一-鿿々]+)[(（]([ぁ-ゖァ-ヺー]+)[)）]")

# ── 가타카나 → 한글 ───────────────────────────────────────────────────────

_KANA_KO: dict[str, str] = {}


def _add_row(kana: str, hangul: str) -> None:
    """공백으로 구분된 가나/한글 목록을 변환표에 등록"""
    _KANA_KO.update(zip(kana.split(), hangul.split(), strict=True))


_add_row("ア イ ウ エ オ ァ ィ ゥ ェ ォ", "아 이 우 에 오 아 이 우 에 오")
_add_row("カ キ ク ケ コ ガ ギ グ ゲ ゴ ヵ ヶ", "카 키 쿠 케 코 가 기 구 게 고 카 케")
_add_row("サ シ ス セ ソ ザ ジ ズ ゼ ゾ", "사 시 스 세 소 자 지 즈 제 조")
_add_row("タ チ ツ テ ト ダ ヂ ヅ デ ド", "타 치 츠 테 토 다 지 즈 데 도")
_add_row("ナ ニ ヌ ネ ノ ハ ヒ フ ヘ ホ", "나 니 누 네 노 하 히 후 헤 호")
_add_row("バ ビ ブ ベ ボ パ ピ プ ペ ポ", "바 비 부 베 보 파 피 푸 페 포")
_add_row("マ ミ ム メ モ ヤ ユ ヨ ャ ュ ョ", "마 미 무 메 모 야 유 요 야 유 요")
_add_row("ラ リ ル レ ロ ワ ヰ ヱ ヲ ヮ ヴ", "라 리 루 레 로 와 이 에 오 와 부")
_add_row("キャ キュ キョ ギャ ギュ ギョ", "캬 큐 쿄 갸 규 교")
_add_row("シャ シュ ショ シェ ジャ ジュ ジョ ジェ", "샤 슈 쇼 셰 자 주 조 제")
_add_row("チャ チュ チョ チェ ヂャ ヂュ ヂョ", "차 추 초 체 자 주 조")
_add_row("ニャ ニュ ニョ ヒャ ヒュ ヒョ", "냐 뉴 뇨 햐 휴 효")
_add_row("ビャ ビュ ビョ ピャ ピュ ピョ", "뱌 뷰 뵤 퍄 퓨 표")
_add_row("ミャ ミュ ミョ リャ リュ リョ", "먀 뮤 묘 랴 류 료")
_add_row("ファ フィ フェ フォ フュ ティ ディ トゥ ドゥ テュ デュ", "파 피 페 포 퓨 티 디 투 두 튜 듀")
_add_row("ウィ ウェ ウォ ヴァ ヴィ ヴェ ヴォ ヴュ", "위 웨 워 바 비 베 보 뷰")
_add_row("ツァ ツィ ツェ ツォ クァ クィ クェ クォ グァ イェ", "차 치 체 초 콰 퀴 퀘 쿼 과 예")

_BATCHIM = {"ㄴ": 4, "ㅁ": 16, "ㅅ": 19, "ㅇ": 21}
_NASAL_ALONE = {"ㄴ": "은", "ㅁ": "음", "ㅇ": "응"}


def _append_batchim(out: list[str], jamo: str) -> bool:
    """마지막 음절에 받침을 붙임. 붙일 수 없으면 False"""
    if not out or not "가" <= out[-1] <= "힣" or (ord(out[-1]) - 0xAC00) % 28:
        return False
    out[-1] = chr(ord(out[-1]) + _BATCHIM[jamo])
    return True


def _nasal_for(next_kana: str) -> str:
    """ん 받침 — 뒤따르는 소리에 따라 ㅇ/ㅁ/ㄴ"""
    if next_kana and next_kana in "カキクケコガギグゲゴ":
        return "ㅇ"
    if next_kana and next_kana in "マミムメモバビブベボパピプペポ":
        return "ㅁ"
    return "ㄴ"


def kana_to_hangul(kana: str) -> str:
    """가타카나 한 어절을 한글로 변환. 변환표에 없는 문자는 그대로 둠"""
    out: list[str] = []
    i = 0
    while i < len(kana):
        pair, ch = kana[i:i + 2], kana[i]
        if len(pair) == 2 and pair in _KANA_KO:
            out.append(_KANA_KO[pair])
            i += 2
            continue
        if ch == "ン":
            jamo = _nasal_for(kana[i + 1:i + 2])
            if not _append_batchim(out, jamo):
                out.append(_NASAL_ALONE[jamo])
        elif ch == "ッ":
            _append_batchim(out, "ㅅ")
        elif ch == "ー":
            out.append("-")
        else:
            out.append(_KANA_KO.get(ch, ch))
        i += 1
    return "".join(out)


# ── 일본어 읽기 ───────────────────────────────────────────────────────────

def _normalize_kana(text: str) -> str:
    """반각 가타카나와 분리된 탁점을 일반 가나로 통일"""
    text = _HALF_WIDTH_KANA.sub(lambda m: unicodedata.normalize("NFKC", m[0]), text)
    return _LOOSE_VOICING_MARKS.sub("", unicodedata.normalize("NFC", text))


def _to_katakana(text: str) -> str:
    return "".join(chr(ord(c) + 0x60) if "ぁ" <= c <= "ゖ" else c for c in text)


@lru_cache(maxsize=1)
def _sudachi():
    """형태소 분석기 (최초 1회 로드). 미설치 시 None"""
    try:
        from sudachipy import Dictionary  # type: ignore
        dictionary = Dictionary()
    except Exception as e:
        log.warning("일본어 사전을 불러올 수 없음: %s", describe(e))
        return None
    # 0.7부터 create()가 tokenizer()로 바뀜
    make = getattr(dictionary, "tokenizer", None) or dictionary.create
    return make()


@lru_cache(maxsize=1)
def _kakasi():
    """pykakasi 변환기. 미설치 시 None"""
    try:
        import pykakasi  # type: ignore
        return pykakasi.kakasi()
    except Exception as e:
        log.warning("pykakasi를 불러올 수 없음: %s", describe(e))
        return None


def _kakasi_words(text: str) -> list[str]:
    """pykakasi로 읽기를 구함 (분석기가 없거나 모르는 한자일 때)"""
    kks = _kakasi()
    if kks is None:
        return [text]
    return [item["kana"] or item["orig"] for item in kks.convert(text)]


@lru_cache(maxsize=1)
def _kakasi_version() -> str:
    """읽기를 저장할 때 함께 적는 사전의 이름과 버전. 미설치 시 빈 문자열"""
    try:
        return f"pykakasi {version('pykakasi')}"
    except PackageNotFoundError:
        return ""


@lru_cache(maxsize=512)
def _rare_reading(word: str) -> str:
    """기본 사전이 모르는 한자의 읽기. 사전을 읽는 동안 화면이 멈칫하므로 찾은 결과를 파일에 저장"""
    dictionary = _kakasi_version()
    try:
        saved = lyric_cache.get_reading(word, dictionary)
        if saved is not None:
            return saved
    except sqlite3.Error as e:
        log.warning("저장된 읽기를 불러오지 못함: %s", describe(e))
    reading = "".join(_kakasi_words(word))
    if _kakasi() is not None:
        try:
            lyric_cache.put_reading(word, reading, dictionary)
        except sqlite3.Error as e:
            log.warning("읽기를 저장하지 못함: %s", describe(e))
    return reading


def _release_kakasi():
    """pykakasi의 사전을 메모리에서 내림 (약 80MB). 다시 필요하면 0.2초 걸려 새로 읽음.
    라이브러리가 안쪽에 계속 들고 있어 직접 비움. 구조가 바뀌면 비우지 못할 뿐 동작은 같음"""
    if not _kakasi.cache_info().currsize:
        return
    _kakasi.cache_clear()
    kanwa = getattr(sys.modules.get("pykakasi.kanji"), "Kanwa", None)
    state = getattr(kanwa, "_shared_state", {})
    if "_jisyo_table" in state:
        state["_jisyo_table"] = None


def _attaches(pos: tuple, prev_pos: tuple | None, prev_surface: str) -> bool:
    """앞 단어에 붙여 쓸 형태소인지 (조사, 어미, 보조용언, 수를 세는 단위 등)"""
    if prev_pos is None or pos[1] == "括弧開":
        return False
    if prev_pos[1] == "括弧開":
        return True
    if pos[0] in ("助詞", "助動詞", "接尾辞", "補助記号") or prev_pos[0] == "接頭辞":
        return True
    if (prev_pos[1] == "数詞" or prev_surface == "何") and (pos[1] == "数詞" or is_counter(pos)):
        return True
    # 生きて+いる, じゃ+ない 처럼 앞말에 기대는 용언
    return (pos[0] in ("動詞", "形容詞") and pos[1] == "非自立可能"
            and (prev_pos[0] in ("動詞", "助動詞") or prev_surface in ("て", "で", "ちゃ", "じゃ")))


def _dictionary_reading(morph) -> str:
    """사전의 읽기. 영어·숫자·기호는 원문 유지"""
    surface = morph.surface()
    if not _JAPANESE.search(surface):
        return surface
    if not KANJI.search(surface):
        return _to_katakana(surface)
    reading = morph.reading_form()
    if not reading or KANJI.search(reading):
        return _rare_reading(surface)
    return reading


def _analyze(text: str, tokenizer) -> list[Word]:
    """형태소로 나누고 문맥에 맞는 읽기를 붙임 (공백 형태소 포함)"""
    return resolve([Word(m.surface(), m.part_of_speech(), _dictionary_reading(m))
                    for m in tokenizer.tokenize(text)])


def japanese_words(text: str) -> list[str] | None:
    """일본어 문장 → 어절별 가타카나 읽기. 변환기가 없으면 None"""
    # 가사에 독음이 적혀 있으면 사전보다 우선 (추임새 ららら 등은 제외)
    # (추임새는 분석기가 독음으로 오해해 지우지 않도록 띄어 둠)
    text = _FURIGANA.sub(
        lambda m: m[2] if len(set(m[2])) > 1 or len(m[2]) == 1 else f"{m[1]} ({m[2]})", text)
    tokenizer = _sudachi()
    if tokenizer is None:
        if _kakasi() is None:
            return None
        return [w for w in (_to_katakana(x).strip() for x in _kakasi_words(text)) if w]

    words: list[str] = []
    prev_pos, prev_surface = None, ""
    for word in _analyze(text, tokenizer):
        if not word.surface.strip():
            prev_pos, prev_surface = None, ""
            continue
        if words and _attaches(word.pos, prev_pos, prev_surface):
            words[-1] += word.reading
        else:
            words.append(word.reading)
        prev_pos, prev_surface = word.pos, word.surface
    return words


# ── 공개 API ──────────────────────────────────────────────────────────────

def _japanese_to_korean(text: str) -> str | None:
    words = japanese_words(text)
    return " ".join(kana_to_hangul(w) for w in words) if words else None


def _japanese_to_romaji(text: str) -> str | None:
    words, kks = japanese_words(text), _kakasi()
    if not words or kks is None:
        return None
    return " ".join("".join(x["hepburn"] or x["orig"] for x in kks.convert(w)) for w in words)


def _chinese_to_pinyin(text: str) -> str | None:
    try:
        from pypinyin import lazy_pinyin  # type: ignore
    except ImportError:
        return None
    return " ".join(lazy_pinyin(text))


def _release_pypinyin():
    """중국어 사전을 메모리에서 내림 (약 40MB). 다음 중국어 곡에서 0.2초 걸려 새로 읽음"""
    names = [name for name in sys.modules if name.partition(".")[0] == "pypinyin"]
    for name in names:
        del sys.modules[name]
    if names:
        gc.collect()   # 모듈끼리 서로 참조해 저절로 바로 사라지지 않음


def pronounce_lines(lines: list[str], src_lang: str, ui_lang: str) -> list[str | None]:
    """가사 전체의 줄별 발음 표기"""
    with _lock:
        prons = [pronounce(line.strip(), src_lang, ui_lang) for line in lines]
        if ui_lang == "ko":   # 로마자는 모든 단어에 사전 객체를 쓰므로 계속 둠
            _release_kakasi()
        _release_pypinyin()
        return prons


def pronounce(text: str, src_lang: str, ui_lang: str) -> str | None:
    """가사 한 줄의 발음 표기. 표기할 필요가 없거나 변환할 수 없으면 None"""
    if is_credit(text):
        return None   # 부르지 않는 줄. 중국어 이름표가 섞여 일본어로 읽으면 엉뚱한 발음이 됨
    text = _normalize_kana(text)
    if not _JAPANESE.search(text):
        return None   # 영어·한글만 있는 줄
    try:
        if src_lang == "ja":
            convert = _japanese_to_korean if ui_lang == "ko" else _japanese_to_romaji
            return convert(text)
        if src_lang.startswith("zh"):
            convert = chinese_to_hangul if ui_lang == "ko" else _chinese_to_pinyin
            return convert(text)
    except Exception:
        log.exception("발음 변환 오류")
        return None
    return None
