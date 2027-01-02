"""가사 번역·발음 조율.

발음(pronounce.py)은 로컬에서 바로 만들어 먼저 보내고, 번역(translators/)은 온라인
결과가 오면 이어서 보낸다. 온라인 번역은 따로 실행해 느려도 다음 곡의 발음을 막지 않는다.
선택한 서비스가 실패하면 다음 서비스로 넘어간다. 실패한 번역은 저장하지 않아 다음 재생 때
다시 시도한다. Google 번역으로 저장했거나 다른 줄의 번역이 섞인 곡은 재생할 때 선택한 서비스로 바꾼다.
같은 가사가 다른 이름으로 이미 번역돼 있으면 요청하지 않고 그 번역을 쓴다.
"""
from __future__ import annotations

import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

from PySide6.QtCore import QObject, Signal

from src.config import TranslationConfig
from src.log import describe
from src.lyrics import cache as lyric_cache
from src.lyrics.language import detect_lyrics_lang
from src.lyrics.pronounce import pronounce_lines
from src.lyrics.race import run_in_background
from src.lyrics.translators import PROVIDERS, fallback_order
from src.lyrics.translators.base import (
    AUTH, BUSY, LIMITED, NO_KEY, NOT_INSTALLED, QUOTA, REFUSED, TranslationError, TranslationRequest, has_other_lines,
)

log = logging.getLogger(__name__)

# 오류 뒤 같은 설정으로 다시 요청하기까지 기다리는 시간 (초)
_COOLDOWN_SEC = {AUTH: 3600.0, QUOTA: 3600.0, LIMITED: 3600.0, BUSY: 300.0}

# 사용자가 키나 요금제를 고쳐야 풀리는 오류
_KEY_PROBLEMS = (AUTH, QUOTA)

# 요청에 실어 보낼 수 있는 키. 한글이나 공백이 섞이면 보내기도 전에 연결 오류처럼 실패함
_SENDABLE_KEY = re.compile(r"[!-~]+")

# 키 없이 쓰는 대체 서비스. 여기서 받은 번역은 선택한 서비스를 쓸 수 있을 때 바꿈
_STOPGAP = "google"

# 다른 줄의 번역이 섞인 채 저장됐을 수 있는 서비스. None은 서비스를 기록하지 않던 때의 번역
_MAY_BE_MIXED = ("deepl", None)


class LyricsTranslator(QObject):
    """가사 번역·발음을 백그라운드 스레드에서 수행.

    translation_ready(track_id, [(pron|None, trans|None), …])는 발음만 준비됐을 때와
    번역까지 끝났을 때 각각 발생한다.
    translation_fallback(track_id, 서비스)는 선택한 서비스 대신 다른 서비스로 번역했을 때,
    translation_failed(track_id, 오류 종류, 서비스)는 모든 서비스가 실패했을 때 발생한다.
    key_problem(서비스, 오류 종류)는 넣어 둔 키가 틀리거나 한도를 다 썼을 때 한 번만 발생하고,
    풀리면 오류 종류를 비워 다시 발생한다. 지금 상태는 key_problems()로 알 수 있다.
    retranslated(track_id, 서비스)는 사용자가 요청한 다시 번역이 끝났을 때 발생한다.
    """

    translation_ready = Signal(str, list)
    translation_fallback = Signal(str, str)
    translation_failed = Signal(str, str, str)
    key_problem = Signal(str, str)
    retranslated = Signal(str, str)

    def __init__(self, config: TranslationConfig):
        super().__init__()
        self._cfg = config
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="lyr-xlat")
        self._latest = 0   # 마지막 요청의 번호. 이보다 앞선 요청은 이미 지나간 곡
        self._latest_lyrics: tuple[str, list[str]] = ("", [])   # 마지막 요청의 (곡, 가사)
        self._latest_lang = ""   # 마지막 요청의 화면 언어
        self._retranslating: set[str] = set()   # 다시 번역 중인 곡. 여러 번 눌러 비용이 들지 않게 함
        self._upgrading: set[tuple[str, str]] = set()   # 선택한 서비스로 바꾸는 중이거나 거절당한 (곡, 서비스)
        # 최근 오류: (서비스, 키) → (오류 종류, 재시도 가능 시각)
        self._recent_errors: dict[tuple[str, str], tuple[str, float]] = {}
        self._key_problems: dict[str, tuple[str, str]] = {}   # 서비스 → (키, 오류 종류). 이미 알린 것

    def should_translate(self, src_lang: str, ui_lang: str) -> bool:
        return src_lang[:2] != ui_lang[:2]

    def key_problems(self) -> dict[str, str]:
        """키를 고쳐야 쓸 수 있는 서비스 → 오류 종류"""
        return {provider: kind for provider, (_, kind) in list(self._key_problems.items())}

    def forget_changed_keys(self):
        """키를 바꾸거나 지웠으면 이전 키의 문제는 더 알리지 않음"""
        for provider, (api_key, _) in list(self._key_problems.items()):
            if api_key != self._cfg.api_key(provider):
                self._set_key_problem(provider, "", "")

    def _report_key_problem(self, provider: str, api_key: str, kind: str):
        """키를 고쳐야 풀리는 오류면 알림. 요청하는 사이에 바꾼 키는 제외"""
        if kind in _KEY_PROBLEMS and api_key == self._cfg.api_key(provider):
            self._set_key_problem(provider, api_key, kind)

    def _set_key_problem(self, provider: str, api_key: str, kind: str):
        """키의 문제를 기억하고, 달라졌을 때만 알림. kind가 비어 있으면 풀린 것"""
        before = self._key_problems.pop(provider, None)
        if kind:
            self._key_problems[provider] = (api_key, kind)
        if before != self._key_problems.get(provider):
            self.key_problem.emit(provider, kind)

    def translate_async(self, track_id: str, lines: list[str], ui_lang: str):
        """비동기 번역 요청. 처리 중 설정이 바뀌어도 섞이지 않도록 복사본 사용"""
        self._latest += 1
        self._latest_lyrics = (track_id, list(lines))
        self._latest_lang = ui_lang
        self._pool.submit(
            self._run, self._latest, track_id, list(lines), ui_lang, replace(self._cfg))

    def retranslate_async(self, track_id: str, lines: list[str], ui_lang: str) -> bool:
        """저장된 번역이 있어도 선택한 서비스로 새로 번역. 번역할 필요가 없는 가사면 False"""
        src_lang = detect_lyrics_lang(lines)
        if not self.should_translate(src_lang, ui_lang):
            return False
        if track_id not in self._retranslating:
            self._retranslating.add(track_id)
            self._latest_lyrics = (track_id, list(lines))
            run_in_background(lambda: self._retranslate(
                track_id, list(lines), src_lang, ui_lang, replace(self._cfg)))
        return True

    def _retranslate(self, track_id: str, lines: list[str], src_lang: str, ui_lang: str,
                     cfg: TranslationConfig):
        """다시 번역. 이미 번역이 있으면 다른 서비스로 바꾸지 않고, 실패하면 기존 번역을 유지"""
        try:
            # 사용자가 직접 요청했으므로 최근 오류 때문에 건너뛰지 않음
            has_saved = self._load_saved(track_id, lines, ui_lang) is not None
            providers = [cfg.provider] if has_saved else fallback_order(cfg.provider)
            for provider in providers:
                recent = (provider, cfg.api_key(provider))
                # 대신 쓰는 서비스는 키가 틀렸거나 한도를 다 썼으면 그대로 건너뜀
                if provider == cfg.provider or self._recent_errors.get(recent, ("",))[0] in (BUSY, LIMITED):
                    self._recent_errors.pop(recent, None)
            prons = pronounce_lines(lines, src_lang, ui_lang)
            provider = self._translate_online(
                track_id, lines, prons, src_lang, ui_lang, cfg, providers)
            if provider:
                self.retranslated.emit(track_id, provider)
        finally:
            self._retranslating.discard(track_id)

    def _run(self, number: int, track_id: str, lines: list[str], ui_lang: str,
             cfg: TranslationConfig):
        """발음과 저장된 번역을 바로 보내고, 저장된 번역이 없으면 온라인 번역을 시작"""
        if number != self._latest:
            return   # 기다리는 사이 다른 곡으로 넘어감
        src_lang = detect_lyrics_lang(lines)
        if not self.should_translate(src_lang, ui_lang):
            return
        # 발음은 빠르고 규칙이 개선될 수 있으므로 저장된 값 대신 매번 새로 만듦
        prons = pronounce_lines(lines, src_lang, ui_lang)

        saved = self._load_saved(track_id, lines, ui_lang)
        saved = self._load_shared(track_id, lines, prons, ui_lang, cfg, saved is not None) or saved
        shown = self._without_mixed(track_id, lines, saved, ui_lang) if saved else [None] * len(lines)
        self.translation_ready.emit(track_id, list(zip(prons, shown)))
        if saved is None and number == self._latest:
            run_in_background(lambda: self._translate_online(
                track_id, lines, prons, src_lang, ui_lang, cfg, fallback_order(cfg.provider)))
        elif saved is not None and self._can_upgrade(track_id, ui_lang, cfg, shown != saved):
            self._upgrading.add((track_id, cfg.provider))
            run_in_background(lambda: self._upgrade(track_id, lines, prons, src_lang, ui_lang, cfg))

    @staticmethod
    def _without_mixed(track_id: str, lines: list[str], translations: list[str | None],
                       ui_lang: str) -> list[str | None]:
        """저장된 번역에서 다른 줄의 번역이 섞인 줄을 비움"""
        if lyric_cache.translation_provider(track_id, ui_lang) not in _MAY_BE_MIXED:
            return translations
        return [None if has_other_lines(line, trans, ui_lang) else trans
                for line, trans in zip(lines, translations)]

    def _can_upgrade(self, track_id: str, ui_lang: str, cfg: TranslationConfig, is_mixed: bool) -> bool:
        """Google 번역으로 저장했거나 다른 줄의 번역이 섞인 곡을 선택한 서비스로 바꿀 수 있는지"""
        if (cfg.provider == _STOPGAP or not cfg.api_key(cfg.provider)
                or (track_id, cfg.provider) in self._upgrading):
            return False
        return is_mixed or lyric_cache.translation_provider(track_id, ui_lang) == _STOPGAP

    def _upgrade(self, track_id: str, lines: list[str], prons: list[str | None], src_lang: str,
                 ui_lang: str, cfg: TranslationConfig):
        """저장된 번역을 선택한 서비스의 번역으로 바꿈. 이미 번역이 보이므로 실패해도 알리지 않음"""
        try:
            self._translate_and_save(track_id, lines, prons, src_lang, ui_lang, cfg, [cfg.provider])
        except TranslationError as e:
            if e.kind == REFUSED:
                return   # 다시 요청해도 거절하므로 이번 실행에서는 시도하지 않음
        self._upgrading.discard((track_id, cfg.provider))

    def _translate_online(self, track_id: str, lines: list[str], prons: list[str | None],
                          src_lang: str, ui_lang: str, cfg: TranslationConfig,
                          providers: list[str]) -> str | None:
        """온라인 번역을 요청하고, 실패하면 알림. 사용한 서비스를 반환하고, 번역을 쓰지 못했으면 None"""
        try:
            return self._translate_and_save(track_id, lines, prons, src_lang, ui_lang, cfg, providers)
        except TranslationError as e:
            self.translation_failed.emit(track_id, e.kind, e.provider)
            return None

    def _translate_and_save(self, track_id: str, lines: list[str], prons: list[str | None],
                            src_lang: str, ui_lang: str, cfg: TranslationConfig,
                            providers: list[str]) -> str | None:
        """온라인 번역을 요청해 저장하고 알림. 곡이 넘어가도 이미 받은 번역은 저장해 둠.

        사용한 서비스를 반환하고, 그사이 가사가 바뀌어 쓰지 못했으면 None.
        """
        translations, provider = self._translate(track_id, lines, src_lang, ui_lang, cfg, providers)
        latest_track, latest_lines = self._latest_lyrics
        if track_id == latest_track and lines != latest_lines:
            return None   # 기다리는 사이 같은 곡의 가사가 바뀌어 줄이 맞지 않음
        result = list(zip(prons, translations))
        lyric_cache.put_translation(track_id, ui_lang, result, provider)
        if self._latest_lang not in ("", ui_lang):
            return None   # 기다리는 사이 화면의 언어를 바꿈
        if provider != cfg.provider:
            self.translation_fallback.emit(track_id, provider)
        self.translation_ready.emit(track_id, result)
        return provider

    @staticmethod
    def _load_saved(track_id: str, lines: list[str], ui_lang: str) -> list | None:
        """저장된 번역. 가사와 줄 수가 다르거나, 과거에 실패해 전부 비어 있으면 None"""
        saved = lyric_cache.get_translation(track_id, ui_lang)
        if not saved or len(saved) != len(lines):
            return None
        translations = [row[1] if row else None for row in saved]
        # 선택한 서비스가 번역했는데도 비었으면 다시 요청해도 같으므로 재생할 때마다 요청하지 않게 함
        is_done = any(translations) or lyric_cache.translation_provider(track_id, ui_lang) not in (None, _STOPGAP)
        return translations if is_done else None

    @staticmethod
    def _load_shared(track_id: str, lines: list[str], prons: list[str | None], ui_lang: str,
                     cfg: TranslationConfig, has_saved: bool) -> list | None:
        """다른 이름으로 저장된 같은 가사의 번역을 이 곡에도 저장하고 반환.
        이미 번역이 있으면 Google 번역을 선택한 서비스의 번역으로 바꿀 때만 사용"""
        if has_saved and (cfg.provider == _STOPGAP
                          or lyric_cache.translation_provider(track_id, ui_lang) != _STOPGAP):
            return None
        shared = lyric_cache.shared_translation(track_id, lines, ui_lang, cfg.provider)
        if shared is None or has_saved and shared[1] != cfg.provider:
            return None
        translations, provider = shared
        lyric_cache.put_translation(track_id, ui_lang, list(zip(prons, translations)), provider)
        return translations

    def _translate(self, track_id: str, lines: list[str], src_lang: str, ui_lang: str,
                   cfg: TranslationConfig, providers: list[str]) -> tuple[list[str | None], str]:
        """빈 줄을 제외하고 번역해 원래 줄 위치에 맞춤. (번역, 사용한 서비스) 반환"""
        indices = [i for i, l in enumerate(lines) if l.strip()]
        artist, _, title = track_id.partition("::")
        request = TranslationRequest(
            [lines[i].strip() for i in indices], src_lang, ui_lang, title, artist, cfg.claude_model)
        translated, provider = self._request_in_order(request, cfg, providers)

        results: list[str | None] = [None] * len(lines)
        for i, orig, trans in zip(indices, request.lines, translated):
            # 원문과 같은 번역은 표시할 필요 없음
            if trans and trans.strip() and trans.strip().lower() != orig.lower():
                results[i] = trans.strip()
        return results, provider

    def _request_in_order(self, request: TranslationRequest, cfg: TranslationConfig,
                          providers: list[str]) -> tuple[list[str | None], str]:
        """주어진 서비스를 차례로 시도. 모두 실패하면 사용자가 고칠 수 있는 오류를 전달"""
        errors: list[TranslationError] = []
        for provider in providers:
            try:
                return self._request(provider, cfg.api_key(provider), request), provider
            except TranslationError as e:
                errors.append(e)
        # 키를 넣은 서비스의 오류 → 마지막 대안의 오류 순으로 알림. 키가 없어도 Google로 번역하므로,
        # 잠시 실패했을 때 키를 넣으라고 하지 않음
        last = errors[0] if errors[-1].kind == NOT_INSTALLED else errors[-1]
        raise next((e for e in errors[:-1] if e.kind != NO_KEY), last)

    def _request(self, provider: str, api_key: str,
                 request: TranslationRequest) -> list[str | None]:
        """서비스 한 곳에 요청. 같은 키로 방금 실패했으면 요청하지 않고 같은 오류를 돌려줌"""
        kind, retry_at = self._recent_errors.get((provider, api_key), ("", 0.0))
        if kind and time.monotonic() < retry_at:
            self._report_key_problem(provider, api_key, kind)   # 지웠다가 되돌린 키
            raise TranslationError(kind, provider=provider)
        try:
            if api_key and not _SENDABLE_KEY.fullmatch(api_key):
                raise TranslationError(AUTH)
            translated = PROVIDERS[provider](request, api_key)
        except Exception as e:
            error = e if isinstance(e, TranslationError) else TranslationError(BUSY, describe(e))
            error.provider = provider
            if error.kind != NO_KEY:
                log.warning("%s 번역 실패: %s, %s", provider, error.kind, describe(error.__cause__ or e))
            if error.kind in _COOLDOWN_SEC:
                self._recent_errors[(provider, api_key)] = (
                    error.kind, time.monotonic() + _COOLDOWN_SEC[error.kind])
            self._report_key_problem(provider, api_key, error.kind)
            raise error from e
        if self._key_problems.get(provider, ("",))[0] == api_key:
            self._set_key_problem(provider, "", "")
        return translated

    def shutdown(self):
        self._pool.shutdown(wait=False, cancel_futures=True)
