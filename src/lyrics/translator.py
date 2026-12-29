"""가사 번역·발음 조율.

발음(pronounce.py)은 로컬에서 바로 만들어 먼저 보내고, 번역(translators/)은 온라인
결과가 오면 이어서 보낸다. 실패한 번역은 저장하지 않아 다음 재생 때 다시 시도한다.
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

from PySide6.QtCore import QObject, Signal

from src.config import TranslationConfig
from src.lyrics import cache as lyric_cache
from src.lyrics.language import detect_lyrics_lang
from src.lyrics.pronounce import pronounce
from src.lyrics.translators import PROVIDERS
from src.lyrics.translators.base import (
    AUTH, BUSY, QUOTA, TranslationError, TranslationRequest,
)

# 오류 뒤 같은 설정으로 다시 요청하기까지 기다리는 시간 (초)
_COOLDOWN_SEC = {AUTH: 3600.0, QUOTA: 3600.0, BUSY: 300.0}


class LyricsTranslator(QObject):
    """가사 번역·발음을 백그라운드 스레드에서 수행.

    translation_ready(track_id, [(pron|None, trans|None), …])는 발음만 준비됐을 때와
    번역까지 끝났을 때 각각 발생한다.
    translation_failed(track_id, 오류 종류)는 번역하지 못했을 때 발생한다.
    """

    translation_ready = Signal(str, list)
    translation_failed = Signal(str, str)

    def __init__(self, config: TranslationConfig):
        super().__init__()
        self._cfg = config
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="lyr-xlat")
        # 최근 오류: (서비스, 키, 오류 종류, 재시도 가능 시각)
        self._last_error: tuple[str, str, str, float] | None = None

    def should_translate(self, src_lang: str, ui_lang: str) -> bool:
        return src_lang[:2] != ui_lang[:2]

    def translate_async(self, track_id: str, lines: list[str], ui_lang: str):
        """비동기 번역 요청. 처리 중 설정이 바뀌어도 섞이지 않도록 복사본 사용"""
        self._pool.submit(self._run, track_id, list(lines), ui_lang, replace(self._cfg))

    def _run(self, track_id: str, lines: list[str], ui_lang: str, cfg: TranslationConfig):
        """발음 → 저장된 번역 → 온라인 번역 순으로 처리"""
        src_lang = detect_lyrics_lang(lines)
        if not self.should_translate(src_lang, ui_lang):
            return
        # 발음은 빠르고 규칙이 개선될 수 있으므로 저장된 값 대신 매번 새로 만듦
        prons = [pronounce(l.strip(), src_lang, ui_lang) for l in lines]

        translations = self._load_saved(track_id, lines, ui_lang)
        if translations is None:
            self.translation_ready.emit(track_id, [(p, None) for p in prons])
            try:
                translations = self._translate(track_id, lines, src_lang, ui_lang, cfg)
            except TranslationError as e:
                self.translation_failed.emit(track_id, e.kind)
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

    def _translate(self, track_id: str, lines: list[str], src_lang: str,
                   ui_lang: str, cfg: TranslationConfig) -> list[str | None]:
        """빈 줄을 제외하고 번역해 원래 줄 위치에 맞춤"""
        api_key = cfg.api_key()
        self._raise_if_cooling_down(cfg.provider, api_key)

        indices = [i for i, l in enumerate(lines) if l.strip()]
        artist, _, title = track_id.partition("::")
        request = TranslationRequest(
            [lines[i].strip() for i in indices], src_lang, ui_lang, title, artist)
        try:
            translated = PROVIDERS[cfg.provider](request, api_key)
        except TranslationError as e:
            self._remember_error(cfg.provider, api_key, e.kind)
            raise
        except Exception as e:
            self._remember_error(cfg.provider, api_key, BUSY)
            raise TranslationError(BUSY, str(e)) from e

        results: list[str | None] = [None] * len(lines)
        for i, orig, trans in zip(indices, request.lines, translated):
            # 원문과 같은 번역은 표시할 필요 없음
            if trans and trans.strip() and trans.strip().lower() != orig.lower():
                results[i] = trans.strip()
        return results

    def _raise_if_cooling_down(self, provider: str, api_key: str) -> None:
        """같은 서비스·키로 방금 실패했으면 요청하지 않고 같은 오류를 돌려줌"""
        if self._last_error is None:
            return
        last_provider, last_key, kind, retry_at = self._last_error
        if (provider, api_key) == (last_provider, last_key) and time.monotonic() < retry_at:
            raise TranslationError(kind)

    def _remember_error(self, provider: str, api_key: str, kind: str) -> None:
        if kind in _COOLDOWN_SEC:
            retry_at = time.monotonic() + _COOLDOWN_SEC[kind]
            self._last_error = (provider, api_key, kind, retry_at)

    def shutdown(self):
        self._pool.shutdown(wait=False, cancel_futures=True)
