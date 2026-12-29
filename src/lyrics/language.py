"""가사 언어 감지 (문자 범위 기반)"""


def detect_script(text: str) -> str:
    """문자열의 언어 코드 추정: ja / ko / zh-CN / en(그 외 라틴 문자)"""
    if any("぀" <= c <= "ヿ" for c in text):
        return "ja"
    if any("가" <= c <= "힣" for c in text):
        return "ko"
    if any("一" <= c <= "鿿" for c in text):
        return "zh-CN"
    return "en"


def detect_lyrics_lang(lines: list[str]) -> str:
    """가사 앞부분을 보고 곡의 언어 추정"""
    return detect_script(" ".join(l for l in lines[:30] if l.strip()))
