"""번역 서비스 공통 타입"""
from dataclasses import dataclass

# 오류 종류 — locales의 translation_error_<종류> 문구와 대응
NO_KEY = "no_key"            # API 키 미입력
AUTH = "auth"                # 키가 잘못됨
QUOTA = "quota"              # 사용량/잔액 소진
BUSY = "busy"                # 일시적 오류, 연결 실패
REFUSED = "refused"          # 서비스가 이 가사의 번역을 거절
NOT_INSTALLED = "not_installed"


class TranslationError(Exception):
    """번역 실패. kind로 사용자에게 보여 줄 이유를 구분"""

    def __init__(self, kind: str, detail: str = ""):
        super().__init__(detail or kind)
        self.kind = kind


@dataclass(frozen=True)
class TranslationRequest:
    lines: list[str]     # 빈 줄이 제거된 가사
    src_lang: str        # language.detect_lyrics_lang 결과
    dest_lang: str       # ko / en / ja
    title: str = ""
    artist: str = ""
