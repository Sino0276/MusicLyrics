"""가사 언어 감지 (문자 범위 기반)"""
import re

# NetEase가 가사 앞뒤에 붙이는 제작 정보 줄의 이름표 (예: 作词 : …)
_LABEL = re.compile(r"^\s*([^:：]{1,40}?)\s*[:：]")
_CREDIT_WORD = re.compile(
    r"[词詞曲编編唱制製作监監混音录錄唄]|人声|人聲|母带|母帶|工程|翻译|翻譯|歌手|吉他|贝斯|貝斯|钢琴|鋼琴|日期|播放量|英文")
# 부르는 사람을 적은 줄(【이름】: 가사)과 콜론이 들어간 일본어 가사는 제작 정보가 아님
_NOT_LABEL = re.compile(r"^[【\[(（]|[ぁ-ゖ]")


def is_credit(line: str) -> bool:
    """가사가 아니라 작사·작곡 등 제작 정보를 적은 줄인지"""
    label = _LABEL.match(line)
    return bool(label and _CREDIT_WORD.search(label[1]) and not _NOT_LABEL.search(label[1]))


def _without_credits(lines: list[str]) -> list[str]:
    """제작 정보와 빈 줄을 제외한 가사"""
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


def is_cyrillic(text: str) -> bool:
    """러시아어 등 키릴 문자가 대부분인지"""
    letters = [c for c in text if c.isalpha()]
    return sum("Ѐ" <= c <= "ӿ" for c in letters) > len(letters) / 2


def is_chinese_lyrics(lines: list[str]) -> bool:
    """가사 대부분이 중국어인지 (가나나 한글이 섞이면 아님)"""
    body = _without_credits(lines)
    if detect_script(" ".join(body)) != "zh-CN":
        return False
    return sum(detect_script(l) == "zh-CN" for l in body) >= len(body) / 2
