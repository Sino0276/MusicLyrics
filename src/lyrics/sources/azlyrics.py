"""AZLyrics 스크래퍼 — 마지막 수단, plain 가사만 제공"""
import logging
import re
import time
import threading
import requests
from typing import Optional

from src.log import describe
from src.lyrics.availability import Server, SourceUnavailable
from ..normalizer import to_slug

log = logging.getLogger(__name__)

SERVER = Server("azlyrics")

_TIMEOUT = 10
_MIN_INTERVAL = 1.5  # AZLyrics 요청 간 최소 간격 (초)
_last_call_time: float = 0.0
_rate_lock = threading.Lock()

_SESSION = requests.Session()
_SESSION.headers["User-Agent"] = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)


def _rate_limit() -> None:
    """이전 요청 이후 경과한 시간만큼 차감해 최소 간격만큼만 대기."""
    global _last_call_time
    with _rate_lock:
        elapsed = time.monotonic() - _last_call_time
        wait = _MIN_INTERVAL - elapsed
        if wait > 0:
            time.sleep(wait)
        _last_call_time = time.monotonic()


def fetch(artist: str, title: str) -> Optional[dict]:
    """
    AZLyrics에서 plain 가사를 반환.
    반환값: {"lrc_text": None, "plain_text": str, "source": "azlyrics"}
    """
    # 주소에는 맨 앞의 관사 The가 빠짐 (The Beatles → beatles)
    artist_slug = to_slug(re.sub(r"^the\s+", "", artist.strip(), flags=re.IGNORECASE))
    title_slug = to_slug(title)
    if not artist_slug or not title_slug:
        return None   # 한글 등 로마자가 없는 곡은 주소를 만들 수 없음
    url = f"https://www.azlyrics.com/lyrics/{artist_slug}/{title_slug}.html"

    def _request() -> requests.Response:
        # 요청 간격 준수 (과도한 스크래핑 방지) — 경과 시간만큼만 대기
        _rate_limit()
        return _SESSION.get(url, timeout=_TIMEOUT)

    try:
        resp = SERVER.ask(_request)
        if resp.status_code != 200:
            if resp.status_code != 404:   # 404는 이 곡의 가사가 없다는 뜻
                log.warning("azlyrics 요청 거절: HTTP %s", resp.status_code)
            return None
    except SourceUnavailable:
        return None   # 자주 막히는 최후 수단이라 가사가 없는 것으로 봄
    except Exception as e:
        log.warning("azlyrics 접속 실패: %s", describe(e))
        return None

    plain = _parse_lyrics(resp.text)
    if not plain:
        return None

    return {"lrc_text": None, "plain_text": plain, "source": "azlyrics"}


def _parse_lyrics(html: str) -> Optional[str]:
    """AZLyrics HTML에서 가사 div 추출"""
    try:
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(html, "html.parser")
        # 가사는 라이선스 주석 다음 div에 위치
        divs = soup.find_all("div", class_=False, id=False)
        for div in divs:
            text = div.get_text(separator="\n").strip()
            # 가사 div는 보통 100자 이상
            if len(text) > 100 and "azlyrics" not in text.lower():
                return text
        return None
    except Exception:
        return None
