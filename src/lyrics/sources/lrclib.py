"""LRCLIB API 소스 (https://lrclib.net) — 무료, 인증 불필요, LRC 제공"""
from typing import Optional

import requests

from src.lyrics.matching import Candidate, TrackMatcher

_BASE = "https://lrclib.net/api"
_SESSION = requests.Session()
_SESSION.headers["User-Agent"] = "LyricsOverlay/0.1 (github.com/example/lyrics-overlay)"
_TIMEOUT = 8


def fetch(artist: str, title: str, album: str, duration: float,
          matcher: TrackMatcher) -> Optional[dict]:
    """
    싱크 가사(LRC) 우선 반환. 없으면 plain_text.
    반환값: {"lrc_text": str|None, "plain_text": str|None, "source": "lrclib"}
    """
    params = {"artist_name": artist, "track_name": title}
    if album:
        params["album_name"] = album
    if duration > 0:
        params["duration"] = int(duration)

    try:
        resp = _SESSION.get(f"{_BASE}/get", params=params, timeout=_TIMEOUT)
        if resp.status_code == 404:
            # 아티스트 메타 불일치 대비 제목만으로 한 번 더 시도
            return (_search({"artist_name": artist, "track_name": title}, matcher)
                    or search_by_title(title, matcher))
        resp.raise_for_status()
        return _to_result(resp.json())
    except Exception:
        return None


def search_by_title(title: str, matcher: TrackMatcher) -> Optional[dict]:
    """제목만으로 검색 — 가수 표기가 다르거나 커버곡일 때 사용"""
    return _search({"track_name": title}, matcher)


def _search(params: dict, matcher: TrackMatcher) -> Optional[dict]:
    """/api/search 결과 중 재생 중인 곡과 맞는 것을 반환"""
    try:
        resp = _SESSION.get(f"{_BASE}/search", params=params, timeout=_TIMEOUT)
        resp.raise_for_status()
        items = resp.json()
    except Exception:
        return None
    chosen = matcher.choose(
        Candidate([item.get("trackName") or ""], [item.get("artistName") or ""],
                  item.get("duration") or 0, bool(item.get("syncedLyrics")), item)
        for item in items)
    if chosen is None:
        return None
    plain = chosen.data.get("plainLyrics") or ""
    return _to_result(chosen.data) if matcher.accepts_lyrics(chosen, plain.splitlines()) else None


def _to_result(item: dict) -> dict:
    return {
        "lrc_text": item.get("syncedLyrics") or None,
        "plain_text": item.get("plainLyrics") or None,
        "source": "lrclib",
    }
