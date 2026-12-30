"""번역 서비스 모음.

서비스 추가: translate(request, api_key) 함수를 가진 모듈을 만들고 PROVIDERS에 등록.
"""
from src.lyrics.translators import claude, deepl, google

# 등록 순서 = 실패 시 넘어가는 순서. 키가 필요 없는 Google은 마지막에 둠
PROVIDERS = {
    "deepl": deepl.translate,
    "claude": claude.translate,
    "google": google.translate,
}


def fallback_order(selected: str) -> list[str]:
    """선택한 서비스를 먼저, 나머지는 등록 순서대로"""
    return sorted(PROVIDERS, key=lambda name: name != selected)
