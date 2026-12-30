"""DeepL API 번역"""
import requests

from src.lyrics.language import detect_script
from src.lyrics.translators.base import (
    AUTH, BUSY, NO_KEY, QUOTA, TranslationError, TranslationRequest,
)

_TARGETS = {"ko": "KO", "en": "EN-US", "ja": "JA"}
_SOURCES = {"ja": "JA", "zh-CN": "ZH", "ko": "KO", "en": "EN"}
_MAX_TEXTS = 50      # 요청당 최대 문장 수
_TIMEOUT_SEC = 20


def _endpoint(api_key: str) -> str:
    """무료 요금제 키는 ':fx'로 끝나며 서버 주소가 다름"""
    host = "api-free.deepl.com" if api_key.endswith(":fx") else "api.deepl.com"
    return f"https://{host}/v2/translate"


def _group_by_language(request: TranslationRequest) -> dict[str | None, list[int]]:
    """원문 언어별 줄 번호. 일본어 곡의 영어 줄처럼 섞인 경우를 나눠 보내기 위함"""
    if request.src_lang == "en":
        # 라틴 문자 곡은 영어가 아닐 수 있으므로 DeepL이 언어를 감지하게 함
        return {None: list(range(len(request.lines)))}
    groups: dict[str | None, list[int]] = {}
    for i, line in enumerate(request.lines):
        script = detect_script(line)
        # 한자만 있는 줄은 곡의 언어를 따름
        lang = request.src_lang if script == "zh-CN" else script
        if lang != request.dest_lang:
            groups.setdefault(_SOURCES[lang], []).append(i)
    return groups


def _post(api_key: str, body: dict) -> list[str]:
    """요청 1회 전송. 실패는 TranslationError로 변환"""
    try:
        response = requests.post(
            _endpoint(api_key), json=body, timeout=_TIMEOUT_SEC,
            headers={"Authorization": f"DeepL-Auth-Key {api_key}"},
        )
    except requests.RequestException as e:
        raise TranslationError(BUSY, type(e).__name__) from e
    if response.status_code == 403:
        raise TranslationError(AUTH)
    if response.status_code == 456:
        raise TranslationError(QUOTA)
    if not response.ok:
        raise TranslationError(BUSY, f"HTTP {response.status_code}")
    try:
        return [t["text"] for t in response.json()["translations"]]
    except (ValueError, KeyError, TypeError) as e:
        raise TranslationError(BUSY, "unexpected response") from e


def translate(request: TranslationRequest, api_key: str) -> list[str | None]:
    """가사 번역. 곡 전체를 문맥으로 함께 보내 줄 단위 오역을 줄임"""
    if not api_key:
        raise TranslationError(NO_KEY)
    results: list[str | None] = [None] * len(request.lines)
    context = "\n".join(request.lines)
    for source, indices in _group_by_language(request).items():
        for start in range(0, len(indices), _MAX_TEXTS):
            chunk = indices[start:start + _MAX_TEXTS]
            body = {
                "text": [request.lines[i] for i in chunk],
                "target_lang": _TARGETS[request.dest_lang],
                "context": context,
            }
            if source:
                body["source_lang"] = source
            translated = _post(api_key, body)
            if len(translated) != len(chunk):
                raise TranslationError(BUSY, "line count mismatch")
            for i, text in zip(chunk, translated):
                results[i] = text
    return results
