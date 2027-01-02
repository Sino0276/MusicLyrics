"""Google 번역 (deep-translator 경유) — API 키가 필요 없는 마지막 대안.

비공식 경로라 요청이 많으면 한동안 거부(429)될 수 있다.
"""
import time
from types import SimpleNamespace

import requests

from src.lyrics.translators.base import (
    BUSY, LIMITED, NOT_INSTALLED, TranslationError, TranslationRequest,
)

_MAX_CHARS = 4500    # 요청당 약 5000자 제한의 여유분
_TIMEOUT_SEC = 20    # 요청 하나가 답을 기다리는 시간
_TOTAL_SEC = 120     # 줄마다 따로 요청할 때도 한 곡에 쓸 최대 시간


def _make_chunks(lines: list[str]) -> list[list[int]]:
    """개행으로 합친 길이가 한도를 넘지 않도록 줄 번호를 묶음"""
    chunks: list[list[int]] = []
    size = _MAX_CHARS
    for i, line in enumerate(lines):
        if size + len(line) + 1 > _MAX_CHARS:
            chunks.append([])
            size = 0
        chunks[-1].append(i)
        size += len(line) + 1
    return chunks


def _translator(dest_lang: str):
    """deep-translator의 번역기. 이 라이브러리는 응답을 끝없이 기다리므로 시간 제한을 넣어 요청하게 함"""
    from deep_translator import GoogleTranslator, google  # type: ignore
    google.requests = SimpleNamespace(
        get=lambda url, **options: requests.get(url, **{"timeout": _TIMEOUT_SEC, **options}))
    return GoogleTranslator(source="auto", target=dest_lang)


def translate(request: TranslationRequest, api_key: str = "") -> list[str | None]:
    """가사 번역. 줄 수가 어긋난 묶음만 줄 단위로 다시 번역"""
    try:
        from deep_translator.exceptions import TooManyRequests  # type: ignore
        translator = _translator(request.dest_lang)
    except ImportError as e:
        raise TranslationError(NOT_INSTALLED) from e

    deadline = time.monotonic() + _TOTAL_SEC

    def _ask(text: str) -> str | None:
        if time.monotonic() > deadline:
            raise TimeoutError
        return translator.translate(text)

    results: list[str | None] = [None] * len(request.lines)
    try:
        for chunk in _make_chunks(request.lines):
            translated = _ask("\n".join(request.lines[i] for i in chunk))
            parts = translated.split("\n") if translated else []
            if len(parts) != len(chunk):
                parts = [_ask(request.lines[i]) for i in chunk]
            for i, part in zip(chunk, parts):
                results[i] = part
    except TooManyRequests as e:
        raise TranslationError(LIMITED) from e
    except Exception as e:
        raise TranslationError(BUSY, type(e).__name__) from e
    return results
