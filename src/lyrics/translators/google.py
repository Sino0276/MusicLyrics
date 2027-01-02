"""Google 번역 (deep-translator 경유) — API 키가 필요 없는 마지막 대안.

비공식 경로라 요청이 많으면 한동안 거부(429)될 수 있다.
"""
from src.lyrics.translators.base import (
    BUSY, LIMITED, NOT_INSTALLED, TranslationError, TranslationRequest,
)

_MAX_CHARS = 4500    # 요청당 약 5000자 제한의 여유분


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


def translate(request: TranslationRequest, api_key: str = "") -> list[str | None]:
    """가사 번역. 줄 수가 어긋난 묶음만 줄 단위로 다시 번역"""
    try:
        from deep_translator import GoogleTranslator  # type: ignore
        from deep_translator.exceptions import TooManyRequests  # type: ignore
    except ImportError as e:
        raise TranslationError(NOT_INSTALLED) from e

    translator = GoogleTranslator(source="auto", target=request.dest_lang)
    results: list[str | None] = [None] * len(request.lines)
    try:
        for chunk in _make_chunks(request.lines):
            translated = translator.translate("\n".join(request.lines[i] for i in chunk))
            parts = translated.split("\n") if translated else []
            if len(parts) != len(chunk):
                parts = [translator.translate(request.lines[i]) for i in chunk]
            for i, part in zip(chunk, parts):
                results[i] = part
    except TooManyRequests as e:
        raise TranslationError(LIMITED) from e
    except Exception as e:
        raise TranslationError(BUSY, type(e).__name__) from e
    return results
