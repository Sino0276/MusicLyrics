"""가사 언어 감지 (문자 범위 기반)"""
import re

# NetEase가 가사 앞에 붙이는 제작 정보 줄 (예: 作词 : …)
_CREDIT = re.compile(r"^[^:：]{0,24}[:：]")
_CREDIT_WORD = re.compile(r"[词詞曲编編唱制製作监監混音录錄]")


def _without_credits(lines: list[str]) -> list[str]:
    """제작 정보와 빈 줄을 제외한 가사"""
    def is_credit(line: str) -> bool:
        head = _CREDIT.match(line)
        return bool(head and _CREDIT_WORD.search(head[0]))
    return [l for l in lines if l.strip() and not is_credit(l)]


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
    return detect_script(" ".join((_without_credits(lines) or lines)[:30]))


def is_chinese_lyrics(lines: list[str]) -> bool:
    """가사 대부분이 중국어인지 (가나나 한글이 섞이면 아님)"""
    body = _without_credits(lines)
    if detect_script(" ".join(body)) != "zh-CN":
        return False
    return sum(detect_script(l) == "zh-CN" for l in body) >= len(body) / 2
