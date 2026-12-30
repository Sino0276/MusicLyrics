"""Genius API 소스 — API 키 필요, plain 가사만 제공"""
import logging
import re
import requests
from typing import Optional

from src.log import describe
from src.lyrics.availability import raise_if_temporary
from src.lyrics.matching import Candidate, TrackMatcher

log = logging.getLogger(__name__)

_API_BASE = "https://api.genius.com"
_TIMEOUT = 8

# 연결 풀 재사용을 위한 모듈 레벨 세션 싱글톤
_SESSION = requests.Session()
_SESSION.headers["User-Agent"] = "LyricsOverlay/0.1"
_current_api_key: str = ""


def _get_session(api_key: str) -> requests.Session:
    """API 키가 바뀐 경우에만 Authorization 헤더를 갱신하고 동일 세션 반환."""
    global _current_api_key
    if api_key != _current_api_key:
        _SESSION.headers["Authorization"] = f"Bearer {api_key}"
        _current_api_key = api_key
    return _SESSION


def fetch(artist: str, title: str, api_key: str, matcher: TrackMatcher) -> Optional[dict]:
    """
    Genius에서 plain 가사를 검색하고 반환.
    반환값: {"lrc_text": None, "plain_text": str, "source": "genius"}
    """
    if not api_key:
        return None

    session = _get_session(api_key)

    # 1단계: 검색으로 트랙 URL 획득
    try:
        resp = session.get(
            f"{_API_BASE}/search",
            params={"q": f"{artist} {title}"},
            timeout=_TIMEOUT,
        )
        resp.raise_for_status()
        hits = resp.json().get("response", {}).get("hits", [])
    except Exception as e:
        log.warning("genius 검색 실패: %s", describe(e))
        raise_if_temporary(e)
        return None

    chosen = matcher.choose(
        Candidate([r.get("title") or ""], [(r.get("primary_artist") or {}).get("name") or ""], data=r)
        for r in (hit["result"] for hit in hits))
    if chosen is None:
        return None

    song_url = chosen.data.get("url", "")
    if not song_url:
        return None

    # 2단계: 가사 페이지 스크래핑
    plain = _scrape_lyrics(session, song_url)
    if not plain:
        return None

    return {"lrc_text": None, "plain_text": plain, "source": "genius", "verified": matcher.is_verified(chosen)}


def _scrape_lyrics(session: requests.Session, url: str) -> Optional[str]:
    """Genius 페이지에서 가사 텍스트 추출"""
    try:
        from bs4 import BeautifulSoup
        resp = session.get(url, timeout=_TIMEOUT)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")
        containers = soup.find_all("div", attrs={"data-lyrics-container": "true"})
        if not containers:
            return None
        parts = []
        for div in containers:
            for br in div.find_all("br"):
                br.replace_with("\n")
            parts.append(div.get_text())
        return "\n".join(parts).strip()
    except Exception as e:
        log.warning("genius 가사 읽기 실패: %s", describe(e))
        raise_if_temporary(e)
        return None
