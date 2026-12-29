"""가사 번역 모듈 (발음 표기는 pronounce.py).

발음은 로컬에서 바로 만들어 먼저 보내고, 번역은 온라인 결과가 오면 이어서 보낸다.
번역에 실패한 곡은 저장하지 않아 다음 재생 때 다시 시도한다.
※ deep-translator는 선택 의존성
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from PySide6.QtCore import QObject, Signal

from src.lyrics import cache as lyric_cache
from src.lyrics.pronounce import pronounce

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


# ── 번역 ─────────────────────────────────────────────────────────────────

# 번역 서버가 요청을 거부하면 이 시간 동안 다시 요청하지 않음 (초)
_COOLDOWN_SEC = 3600.0
_blocked_until = 0.0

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


def _translate_batch(texts: list[str], dest: str) -> list[str | None] | None:
    """여러 줄을 개행으로 묶어 번역. 서버 오류로 끝내지 못하면 None

    줄마다 요청하면 느리고 차단되기 쉬우므로, 응답은 왔지만 줄 수가 어긋난
    묶음만 줄 단위로 다시 번역한다. 오류가 나면 바로 멈추고 한동안 쉰다.
    """
    global _blocked_until
    if time.monotonic() < _blocked_until:
        return None
    try:
        from deep_translator import GoogleTranslator  # type: ignore
    except ImportError:
        return None

    translator = GoogleTranslator(source="auto", target=dest)
    results: list[str | None] = [None] * len(texts)
    try:
        for chunk in _make_chunks(texts):
            translated = translator.translate("\n".join(texts[i] for i in chunk))
            parts = translated.split("\n") if translated else []
            if len(parts) != len(chunk):
                parts = [translator.translate(texts[i]) for i in chunk]
            for idx, part in zip(chunk, parts):
                results[idx] = part if part and part.strip() else None
    except Exception:
        _blocked_until = time.monotonic() + _COOLDOWN_SEC
        return None
    return results


# ── 메인 클래스 ──────────────────────────────────────────────────────────

class LyricsTranslator(QObject):
    """가사 번역·발음을 백그라운드 스레드에서 수행.

    translation_ready(track_id, [(pron|None, trans|None), …])는 발음만 준비됐을 때와
    번역까지 끝났을 때 각각 발생한다. 번역에 실패하면 translation_failed가 발생한다.
    """

    translation_ready = Signal(str, list)
    translation_failed = Signal(str)

    def __init__(self):
        super().__init__()
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="lyr-xlat")

    def should_translate(self, src_lang: str, ui_lang: str) -> bool:
        return src_lang[:2] != ui_lang[:2]

    def translate_async(self, track_id: str, lines: list[str], ui_lang: str):
        """비동기 번역 요청"""
        self._pool.submit(self._run, track_id, list(lines), ui_lang)

    def _run(self, track_id: str, lines: list[str], ui_lang: str):
        """발음 → 저장된 번역 → 온라인 번역 순으로 처리"""
        src_lang = detect_lyrics_lang(lines)
        if not self.should_translate(src_lang, ui_lang):
            return
        # 발음은 빠르고 규칙이 개선될 수 있으므로 저장된 값 대신 매번 새로 만듦
        prons = [pronounce(l.strip(), src_lang, ui_lang) for l in lines]

        translations = self._load_saved(track_id, lines, ui_lang)
        if translations is None:
            self.translation_ready.emit(track_id, [(p, None) for p in prons])
            translations = self._translate_lines(lines, ui_lang)
            if translations is None:
                self.translation_failed.emit(track_id)
                return
            lyric_cache.put_translation(
                track_id, ui_lang, list(zip(prons, translations)))
        self.translation_ready.emit(track_id, list(zip(prons, translations)))

    @staticmethod
    def _load_saved(track_id: str, lines: list[str], ui_lang: str) -> list | None:
        """저장된 번역. 가사와 줄 수가 다르거나 전부 비어 있으면(과거 실패) None"""
        saved = lyric_cache.get_translation(track_id, ui_lang)
        if not saved or len(saved) != len(lines):
            return None
        translations = [row[1] if row else None for row in saved]
        return translations if any(translations) else None

    @staticmethod
    def _translate_lines(lines: list[str], ui_lang: str) -> list[str | None] | None:
        """빈 줄을 제외하고 번역해 원래 줄 위치에 맞춤. 실패 시 None"""
        indices = [i for i, l in enumerate(lines) if l.strip()]
        texts = [lines[i].strip() for i in indices]
        translated = _translate_batch(texts, _DEST_MAP.get(ui_lang, ui_lang))
        if translated is None:
            return None
        results: list[str | None] = [None] * len(lines)
        for i, orig, trans in zip(indices, texts, translated):
            # 원문과 같은 번역은 표시할 필요 없음
            if trans and trans.strip().lower() != orig.lower():
                results[i] = trans
        return results

    def shutdown(self):
        self._pool.shutdown(wait=False, cancel_futures=True)
