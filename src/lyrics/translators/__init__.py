"""번역 서비스 모음.

서비스 추가: translate(request, api_key) 함수를 가진 모듈을 만들고 PROVIDERS에 등록.
"""
from src.lyrics.translators import claude, deepl

PROVIDERS = {
    "deepl": deepl.translate,
    "claude": claude.translate,
}
