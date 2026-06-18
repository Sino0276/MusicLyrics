"""LRCLIB API 소스 (https://lrclib.net) — 무료, 인증 불필요, LRC 제공"""
from difflib import SequenceMatcher
from typing import Optional

import requests

_BASE = "https://lrclib.net/api"
_SESSION = requests.Session()
_SESSION.headers["User-Agent"] = "LyricsOverlay/0.1 (github.com/example/lyrics-overlay)"
_TIMEOUT = 8


def fetch(artist: str, title: str, album: str = "", duration: float = 0.0) -> Optional[dict]:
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
            return _search_fallback(artist, title)
        resp.raise_for_status()
        data = resp.json()
    except Exception:
        return None

    return {
        "lrc_text": data.get("syncedLyrics") or None,
        "plain_text": data.get("plainLyrics") or None,
        "source": "lrclib",
    }


def _similarity(a: str, b: str) -> float:
    """두 문자열의 유사도 (0~1)"""
    return SequenceMatcher(None, a.lower(), b.lower()).ratio()


def _best_match(results: list, artist: str, title: str) -> Optional[dict]:
    """아티스트(40%) + 제목(60%) 유사도로 최적 결과 선택. 0.5 미만이면 None.

    같은 곡이 여러 등록본(싱크본/plain-only)으로 존재할 때, 유사도가 동률이면
    syncedLyrics가 있는 등록본을 우선 선택한다 (싱크 가사 우선 표시가 목적).
    """
    def score(item):
        a = _similarity(artist, item.get("artistName") or "")
        t = _similarity(title, item.get("trackName") or "")
        return a * 0.4 + t * 0.6

    # 유사도(0.01 단위 반올림) 우선, 동률이면 synced 보유 여부로 tiebreak
    best = max(results, key=lambda item: (round(score(item), 2), bool(item.get("syncedLyrics"))))
    return best if score(best) >= 0.5 else None


def _do_search(params: dict, ref_artist: str, ref_title: str) -> Optional[dict]:
    """/api/search 호출 후 best_match 반환"""
    try:
        resp = _SESSION.get(f"{_BASE}/search", params=params, timeout=_TIMEOUT)
        resp.raise_for_status()
        results = resp.json()
    except Exception:
        return None
    if not results:
        return None
    item = _best_match(results, ref_artist, ref_title)
    if item is None:
        return None
    return {
        "lrc_text": item.get("syncedLyrics") or None,
        "plain_text": item.get("plainLyrics") or None,
        "source": "lrclib",
    }


def _search_fallback(artist: str, title: str) -> Optional[dict]:
    """GET /api/search 로 재시도. 아티스트+제목 실패 시 제목만으로 한 번 더 시도."""
    result = _do_search({"artist_name": artist, "track_name": title}, artist, title)
    if result:
        return result
    # 아티스트 메타 불일치 대비 title-only 재시도
    return _do_search({"track_name": title}, artist, title)


def search_by_title(title: str) -> Optional[dict]:
    """제목만으로 검색 — 커버곡 폴백 전용. 아티스트 일치 무시."""
    try:
        resp = _SESSION.get(f"{_BASE}/search", params={"track_name": title}, timeout=_TIMEOUT)
        resp.raise_for_status()
        results = resp.json()
    except Exception:
        return None
    if not results:
        return None

    def title_score(item):
        return SequenceMatcher(None, title.lower(), (item.get("trackName") or "").lower()).ratio()

    # 제목 유사도(0.01 단위) 우선, 동률이면 synced 보유 등록본 우선
    best = max(results, key=lambda item: (round(title_score(item), 2), bool(item.get("syncedLyrics"))))
    if title_score(best) < 0.65:
        return None
    return {
        "lrc_text": best.get("syncedLyrics") or None,
        "plain_text": best.get("plainLyrics") or None,
        "source": "lrclib",
    }
