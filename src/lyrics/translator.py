"""가사 번역 + 발음 표기 모듈.

언어 감지(문자 범위 기반) → 발음 + 번역(deep-translator)
- 일본어 + 한국어 UI  → 한글 음역 (링고, 사쿠라 …)
- 일본어 + 영어 UI    → 헵번 로마자 (ringo, sakura …)
- 중국어              → 병음 (píng guǒ …)
※ 세 라이브러리(deep-translator / pykakasi / pypinyin) 모두 선택 의존성
"""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from PySide6.QtCore import QObject, Signal

from src.lyrics import cache as lyric_cache

_DEST_MAP: dict[str, str] = {"ko": "ko", "en": "en", "ja": "ja"}

# ── 언어 감지 ─────────────────────────────────────────────────────────────

def _detect_script(text: str) -> str:
    has_hira = any("぀" <= c <= "ゟ" for c in text)
    has_kata = any("゠" <= c <= "ヿ" for c in text)
    has_hangul = any("가" <= c <= "힣" for c in text)
    has_cjk = any("一" <= c <= "鿿" for c in text)
    if has_hira or has_kata:
        return "ja"
    if has_hangul:
        return "ko"
    if has_cjk:
        return "zh-CN"
    return "en"


def detect_lyrics_lang(lines: list[str]) -> str:
    sample = " ".join(l for l in lines[:30] if l.strip())
    return _detect_script(sample)


# ── 한글 음절 조작 헬퍼 ────────────────────────────────────────────────────

def _is_hangul_syllable(ch: str) -> bool:
    return "가" <= ch <= "힣"


def _add_batchim(syllable: str, jamo: str) -> str:
    """받침 없는 한글 음절에 받침(ㄴ/ㅁ/ㅇ) 추가."""
    code = ord(syllable) - 0xAC00
    if code < 0 or code > 11171 or code % 28 != 0:
        return syllable                       # 이미 받침 있거나 한글 아님
    jamo_idx = {"ㄴ": 4, "ㅁ": 16, "ㅇ": 21}.get(jamo)
    if jamo_idx is None:
        return syllable
    return chr(ord(syllable) + jamo_idx)


def _nasal_standalone(jamo: str) -> str:
    """받침을 붙일 앞 음절이 없을 때 독립 음절로 변환."""
    return {"ㄴ": "은", "ㅁ": "음", "ㅇ": "응"}.get(jamo, "은")


# ── 헵번 → 한글 음역 변환표 ────────────────────────────────────────────────

# 긴 패턴부터 매칭해야 하므로 리스트 순서가 중요
_ROMAJI_KO_LIST: list[tuple[str, str]] = [
    # 4-char
    ("tchi", "치"),
    # 3-char (복합 자음)
    ("sha",  "샤"), ("shi", "시"), ("shu", "슈"), ("she", "셰"), ("sho", "쇼"),
    ("chi",  "치"), ("cha", "차"), ("chu", "추"), ("cho", "초"),
    ("tsu",  "츠"),
    ("kya",  "캬"), ("kyu", "큐"), ("kyo", "쿄"),
    ("nya",  "냐"), ("nyu", "뉴"), ("nyo", "뇨"),
    ("hya",  "햐"), ("hyu", "휴"), ("hyo", "효"),
    ("mya",  "먀"), ("myu", "뮤"), ("myo", "묘"),
    ("rya",  "랴"), ("ryu", "류"), ("ryo", "료"),
    ("gya",  "갸"), ("gyu", "규"), ("gyo", "교"),
    ("bya",  "뱌"), ("byu", "뷰"), ("byo", "뵤"),
    ("pya",  "퍄"), ("pyu", "퓨"), ("pyo", "표"),
    ("dya",  "댜"), ("dyu", "듀"), ("dyo", "됴"),
    # 2-char
    ("ka", "카"), ("ki", "키"), ("ku", "쿠"), ("ke", "케"), ("ko", "코"),
    ("sa", "사"), ("su", "스"), ("se", "세"), ("so", "소"),
    ("ta", "타"), ("te", "테"), ("to", "토"),
    ("na", "나"), ("ni", "니"), ("nu", "누"), ("ne", "네"), ("no", "노"),
    ("ha", "하"), ("hi", "히"), ("fu", "후"), ("he", "헤"), ("ho", "호"),
    ("ma", "마"), ("mi", "미"), ("mu", "무"), ("me", "메"), ("mo", "모"),
    ("ya", "야"), ("yu", "유"), ("yo", "요"),
    ("ra", "라"), ("ri", "리"), ("ru", "루"), ("re", "레"), ("ro", "로"),
    ("wa", "와"), ("wi", "위"), ("we", "웨"), ("wo", "오"),
    ("ga", "가"), ("gi", "기"), ("gu", "구"), ("ge", "게"), ("go", "고"),
    ("za", "자"), ("ji", "지"), ("zu", "즈"), ("ze", "제"), ("zo", "조"),
    ("da", "다"), ("de", "데"), ("do", "도"), ("di", "디"), ("du", "두"),
    ("ba", "바"), ("bi", "비"), ("bu", "부"), ("be", "베"), ("bo", "보"),
    ("pa", "파"), ("pi", "피"), ("pu", "푸"), ("pe", "페"), ("po", "포"),
    # 1-char 모음
    ("a", "아"), ("i", "이"), ("u", "우"), ("e", "에"), ("o", "오"),
]
_ROMAJI_KO = {r: k for r, k in _ROMAJI_KO_LIST}


def _hepburn_chunk_to_ko(hep: str) -> str:
    """헵번 로마자 문자열(단어 전체)을 한글 음역으로 변환.

    pykakasi는 한 단어 전체를 하나의 hepburn 문자열로 반환하므로
    ん(n)이 'ringo' 안에 묻혀 있다. 테이블 매칭 실패 후 남은 'n'을 ん으로 처리.
    """
    s = hep.lower()
    # っ 이중 자음 처리: kka→ka, tte→te 등
    s = re.sub(r"([bcdfghjklmnpqrstvwxyz])\1", r"\1", s)

    result: list[str] = []
    i = 0
    while i < len(s):
        # 테이블에서 가장 긴 패턴부터 시도
        matched = False
        for length in (4, 3, 2, 1):
            chunk = s[i : i + length]
            if chunk in _ROMAJI_KO:
                result.append(_ROMAJI_KO[chunk])
                i += length
                matched = True
                break

        if not matched:
            if s[i] == "n":
                # 테이블에 매칭 안 된 'n' = ん
                # 뒤따르는 자음으로 비음 종류 결정
                next_ch = s[i + 1] if i + 1 < len(s) else ""
                if next_ch in ("k", "g"):
                    nasal = "ㅇ"    # 연구개 비음 (ng): りんご → 링고
                elif next_ch in ("m", "p", "b"):
                    nasal = "ㅁ"    # 양순 비음: さんぽ → 삼포
                else:
                    nasal = "ㄴ"    # 기본: だんし → 단시

                # 직전 한글 음절 받침으로 합성
                if result and _is_hangul_syllable(result[-1][-1]):
                    last = result[-1]
                    result[-1] = last[:-1] + _add_batchim(last[-1], nasal)
                else:
                    result.append(_nasal_standalone(nasal))
                i += 1
            elif s[i] == " ":
                result.append(" ")
                i += 1
            else:
                i += 1  # 알 수 없는 문자 무시
    return "".join(result)


# ── 일본어 발음 변환 ──────────────────────────────────────────────────────

def _pron_ja_korean(text: str) -> str | None:
    """일본어 → 한글 음역 (pykakasi 필요).

    pykakasi가 단어 단위로 묶어 반환하므로 ん 처리는
    _hepburn_chunk_to_ko 내부에서 수행.
    예) りんご → 링고, さんぽ → 삼포, さくら → 사쿠라
    """
    try:
        import pykakasi  # type: ignore
        kks = pykakasi.kakasi()
        segs: list[str] = []
        for item in kks.convert(text):
            hep = item.get("hepburn", "")
            orig = item.get("orig", "")
            if hep:
                ko = _hepburn_chunk_to_ko(hep)
                segs.append(ko if ko else orig)
            else:
                segs.append(orig)   # 공백·구두점 통과
        converted = "".join(segs)
        return converted if converted.strip() != text.strip() else None
    except ImportError:
        return None
    except Exception:
        return None


def _pron_ja_romaji(text: str) -> str | None:
    """일본어 → 헵번 로마자 (비한국어 UI용, pykakasi 필요)."""
    try:
        import pykakasi  # type: ignore
        kks = pykakasi.kakasi()
        roma = " ".join(item["hepburn"] for item in kks.convert(text) if item["hepburn"])
        return roma if roma.strip() != text.strip() else None
    except ImportError:
        return None
    except Exception:
        return None


def _pron_zh(text: str) -> str | None:
    """중국어 → 병음 (pypinyin 필요)."""
    try:
        from pypinyin import lazy_pinyin  # type: ignore
        return " ".join(lazy_pinyin(text))
    except ImportError:
        return None
    except Exception:
        return None


def _get_pronunciation(text: str, src_lang: str, target_lang: str = "en") -> str | None:
    """언어 조합에 따라 적절한 발음 표기 반환."""
    if src_lang == "ja":
        return _pron_ja_korean(text) if target_lang == "ko" else _pron_ja_romaji(text)
    if src_lang in ("zh-CN", "zh-TW", "zh"):
        return _pron_zh(text)
    return None


# ── 번역 ─────────────────────────────────────────────────────────────────

_CHUNK_CHAR_LIMIT = 4500  # GoogleTranslator 단일 요청 ~5000자 제한 여유분


def _make_chunks(texts: list[str]) -> list[list[int]]:
    """줄들을 개행 결합 길이가 한계 미만이 되도록 인덱스 그룹으로 분할."""
    chunks: list[list[int]] = []
    cur: list[int] = []
    cur_len = 0
    for i, t in enumerate(texts):
        add = len(t) + 1  # 결합 시 개행 1자 포함
        if cur and cur_len + add > _CHUNK_CHAR_LIMIT:
            chunks.append(cur)
            cur, cur_len = [], 0
        cur.append(i)
        cur_len += add
    if cur:
        chunks.append(cur)
    return chunks


def _translate_batch(texts: list[str], dest: str) -> list[str | None]:
    """deep-translator 번역 — 여러 줄을 개행으로 묶어 요청 수 최소화.

    translate_batch 는 줄마다 순차 HTTP 요청을 보내 느리므로,
    한계 길이 내에서 줄들을 \\n 으로 결합해 한 번에 번역한다.
    번역 후 줄 수가 어긋난 청크만 줄 단위로 폴백한다.
    """
    try:
        from deep_translator import GoogleTranslator  # type: ignore
    except ImportError:
        return [None] * len(texts)

    translator = GoogleTranslator(source="auto", target=dest)
    results: list[str | None] = [None] * len(texts)

    for chunk in _make_chunks(texts):
        block = "\n".join(texts[i] for i in chunk)
        try:
            translated = translator.translate(block)
        except Exception:
            translated = None

        parts = translated.split("\n") if translated else []
        if len(parts) == len(chunk):
            # 줄 수 일치 — 안전하게 1:1 매핑
            for idx, part in zip(chunk, parts):
                results[idx] = part if part.strip() else None
        else:
            # 줄 수 어긋남(병합/누락) — 해당 청크만 줄 단위 폴백
            for idx in chunk:
                try:
                    r = translator.translate(texts[idx])
                except Exception:
                    r = None
                results[idx] = r if (r and r.strip()) else None

    return results


# ── 메인 클래스 ──────────────────────────────────────────────────────────

class LyricsTranslator(QObject):
    """가사 번역·발음을 백그라운드 스레드에서 수행.

    완료 시 translation_ready(track_id, [(pron|None, trans|None), …]) 시그널 발생.
    """

    translation_ready = Signal(str, list)

    def __init__(self):
        super().__init__()
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="lyr-xlat")
        self._cache: dict[str, list[tuple[str | None, str | None]]] = {}

    def should_translate(self, src_lang: str, ui_lang: str) -> bool:
        return src_lang[:2] != ui_lang[:2]

    def translate_async(self, track_id: str, lines: list[str], ui_lang: str):
        """비동기 번역 요청. 메모리/디스크 캐시 히트 시 재번역 생략."""
        key = f"{track_id}::{ui_lang}"
        # 1) 메모리 캐시 — 즉시 반환
        if key in self._cache:
            self.translation_ready.emit(track_id, self._cache[key])
            return

        def _run():
            # 2) 디스크 캐시(SQLite) — 재시작/재생 반복 시 재번역 방지
            cached = lyric_cache.get_translation(track_id, ui_lang)
            if cached is not None:
                self._cache[key] = cached
                self.translation_ready.emit(track_id, cached)
                return
            # 3) 실제 번역 후 양쪽 캐시에 저장
            result = self._do_translate(track_id, lines, ui_lang)
            self._cache[key] = result
            lyric_cache.put_translation(track_id, ui_lang, result)
            self.translation_ready.emit(track_id, result)

        self._pool.submit(_run)

    def _do_translate(
        self, track_id: str, lines: list[str], ui_lang: str
    ) -> list[tuple[str | None, str | None]]:
        src_lang = detect_lyrics_lang(lines)
        dest = _DEST_MAP.get(ui_lang, ui_lang)

        if not self.should_translate(src_lang, ui_lang):
            return [(None, None)] * len(lines)

        non_empty = [(i, l.strip()) for i, l in enumerate(lines) if l.strip()]
        results: list[tuple[str | None, str | None]] = [(None, None)] * len(lines)

        if not non_empty:
            return results

        texts = [t for _, t in non_empty]

        # 발음: 로컬 변환 (API 불필요)
        prons = [_get_pronunciation(t, src_lang, ui_lang) for t in texts]

        # 번역: 줄들을 개행으로 묶어 요청 수 최소화 (보통 1~2회)
        translations = _translate_batch(texts, dest)

        for (i, orig), pron, trans in zip(non_empty, prons, translations):
            if trans and trans.strip().lower() == orig.strip().lower():
                trans = None
            results[i] = (pron, trans)

        return results

    def clear_cache(self):
        self._cache.clear()

    def shutdown(self):
        self._pool.shutdown(wait=False)
