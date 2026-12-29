"""LRCLIB API 소스 (https://lrclib.net) — 무료, 인증 불필요, LRC 제공"""
import threading
from concurrent.futures import Future
from typing import Optional

import requests

from src.lyrics.lrc_parser import parse_lrc
from src.lyrics.matching import Candidate, TrackMatcher
from src.lyrics.race import run_in_background

_BASE = "https://lrclib.net/api"
_SESSION = requests.Session()
_SESSION.headers["User-Agent"] = "LyricsOverlay/0.1 (github.com/example/lyrics-overlay)"
_TIMEOUT = 8


def warm_up() -> None:
    """검색할 때 기다리지 않도록 서버에 미리 접속"""
    _SESSION.head("https://lrclib.net/", timeout=5)


class LrclibSearch:
    """한 곡에 대한 LRCLIB 검색. 여러 폴백이 같은 요청을 하면 응답을 공유"""

    def __init__(self, matcher: TrackMatcher):
        self._matcher = matcher
        self._requests: dict[tuple, Future] = {}
        self._lock = threading.Lock()

    def fetch(self, artist: str, title: str, album: str = "", duration: float = 0) -> Optional[dict]:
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
            resp = self._request("/get", params).result()
            if resp.status_code == 404:
                # 아티스트 메타 불일치 대비 제목만으로도 검색. 대부분 필요하므로 함께 요청해 둠
                self._request("/search", {"track_name": title})
                return (self._search({"artist_name": artist, "track_name": title})
                        or self.search_by_title(title))
            resp.raise_for_status()
            return _to_result(resp.json())
        except Exception:
            return None

    def search_by_title(self, title: str) -> Optional[dict]:
        """제목만으로 검색 — 가수 표기가 다르거나 커버곡일 때 사용"""
        return self._search({"track_name": title})

    def _request(self, path: str, params: dict) -> Future:
        """요청 시작. 이미 보낸 요청이면 그 응답을 사용"""
        key = (path, *sorted(params.items()))
        with self._lock:
            if key not in self._requests:
                self._requests[key] = run_in_background(
                    lambda: _SESSION.get(f"{_BASE}{path}", params=params, timeout=_TIMEOUT))
            return self._requests[key]

    def _search(self, params: dict) -> Optional[dict]:
        """/api/search 결과 중 재생 중인 곡과 맞는 것을 반환"""
        try:
            resp = self._request("/search", params).result()
            resp.raise_for_status()
            items = resp.json()
        except Exception:
            return None
        candidates = []
        for item in items:
            result = _to_result(item)
            if result:
                candidates.append(Candidate(
                    [item.get("trackName") or ""], [item.get("artistName") or ""],
                    item.get("duration") or 0, bool(result["lrc_text"]), result))
        chosen = self._matcher.choose(candidates)
        if chosen is None:
            return None
        return chosen.data if self._matcher.accepts_lyrics(chosen, _lines(chosen.data)) else None


def _to_result(item: dict) -> Optional[dict]:
    """등록본 → 결과. 내용이 빈 가사는 없는 것으로 처리"""
    lrc, plain = item.get("syncedLyrics") or "", item.get("plainLyrics") or ""
    if not any(line.text.strip() for line in parse_lrc(lrc)):
        lrc = ""
    if not lrc and not plain.strip():
        return None
    return {"lrc_text": lrc or None, "plain_text": plain or None, "source": "lrclib"}


def _lines(result: dict) -> list[str]:
    """결과의 가사 줄"""
    if result["lrc_text"]:
        return [line.text for line in parse_lrc(result["lrc_text"])]
    return result["plain_text"].splitlines()
