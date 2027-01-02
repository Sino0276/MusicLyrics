"""번역 서비스 공통 타입"""
import unicodedata
from dataclasses import dataclass

# 오류 종류 — locales의 translation_error_<종류> 문구와 대응
NO_KEY = "no_key"            # API 키 미입력
AUTH = "auth"                # 키가 잘못됨
QUOTA = "quota"              # 사용량/잔액 소진
BUSY = "busy"                # 일시적 오류, 연결 실패
LIMITED = "limited"          # 키 없이 쓰는 서비스가 요청이 많다며 잠시 거절
REFUSED = "refused"          # 서비스가 이 가사의 번역을 거절
NOT_INSTALLED = "not_installed"


class TranslationError(Exception):
    """번역 실패. kind로 사용자에게 보여 줄 이유를 구분하고, provider는 실패한 서비스 (조율하는 쪽에서 채움)"""

    def __init__(self, kind: str, detail: str = "", provider: str = ""):
        super().__init__(detail or kind)
        self.kind = kind
        self.provider = provider


@dataclass(frozen=True)
class TranslationRequest:
    lines: list[str]     # 빈 줄이 제거된 가사
    src_lang: str        # language.detect_lyrics_lang 결과
    dest_lang: str       # ko / en / ja
    title: str = ""
    artist: str = ""
    claude_model: str = ""   # claude.MODELS의 키. Claude로 번역할 때만 사용


# 원문 너비의 몇 배까지 그 줄의 번역으로 볼지. 영어는 한자나 가나보다 훨씬 길어짐
_MAX_RATIO = {"en": 3.5}
_DEFAULT_RATIO = 2.0
_EXTRA_WIDTH = 20   # 짧은 줄은 조금만 풀어 써도 몇 배가 되므로 더해 주는 너비


def _width(text: str) -> int:
    """화면에서 차지하는 너비. 한글·한자·가나는 영문자의 두 배"""
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text.strip())


def has_other_lines(line: str, translation: str | None, dest_lang: str) -> bool:
    """원문에 비해 너무 길어, 다른 줄의 번역까지 섞인 것으로 보이는지"""
    limit = _MAX_RATIO.get(dest_lang, _DEFAULT_RATIO) * _width(line) + _EXTRA_WIDTH
    return _width(translation or "") > limit
