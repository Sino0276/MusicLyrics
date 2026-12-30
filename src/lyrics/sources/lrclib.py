"""LRCLIB API 소스 (https://lrclib.net) — 무료, 인증 불필요, LRC 제공"""
import logging
import threading
from concurrent.futures import Future
from typing import Optional

import requests

from src.log import describe
from src.lyrics.lrc_parser import parse_lrc, sync_quality
from src.lyrics.matching import Candidate, TrackMatcher
from src.lyrics.race import run_in_background

log = logging.getLogger(__name__)

_BASE = "https://lrclib.net/api"
_SESSION = requests.Session()
_SESSION.headers["User-Agent"] = "LyricsOverlay/0.1 (github.com/example/lyrics-overlay)"
_TIMEOUT = 8


def warm_up() -> None:
    """검색할 때 기다리지 않도록 서버에 미리 접속"""
    _SESSION.head("https://lrclib.net/", timeout=5)


def list_candidates(artist: str, title: str) -> list[Candidate]:
    """사용자가 직접 고를 후보 (가사 포함). 두 방식 모두 실패하면 예외"""
    searches = [{"q": f"{artist} {title}".strip()}]
    if title:
        searches.append({"track_name": title})
    requests_ = [run_in_background(
        lambda params=params: _SESSION.get(f"{_BASE}/search", params=params, timeout=_TIMEOUT))
        for params in searches]
    found, errors = [], []
    for request in requests_:
        try:
            response = request.result()
            response.raise_for_status()
            found += _to_candidates(response.json())
        except Exception as e:
            errors.append(e)
    if len(errors) == len(searches):
        raise errors[0]
    return found


def load_lyrics(candidate: Candidate) -> Optional[dict]:
    """후보의 가사. 검색 응답에 이미 들어 있음"""
    return candidate.data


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
        except Exception as e:
            log.warning("lrclib 조회 실패: %s", describe(e))
            return None

    def search_by_title(self, title: str) -> Optional[dict]:
        """제목만으로 검색 — 가수 표기가 다르거나 커버곡일 때 사용"""
        return self._search({"track_name": title})

    def search_guess(self, artist: str, title: str, by_title: bool, matcher: TrackMatcher) -> Optional[dict]:
        """추정한 가수와 곡명으로 검색. by_title이면 제목만으로도 확인"""
        found = self._search({"artist_name": artist, "track_name": title}, matcher)
        return found or (self._search({"track_name": title}, matcher) if by_title else None)

    def _request(self, path: str, params: dict) -> Future:
        """요청 시작. 이미 보낸 요청이면 그 응답을 사용"""
        key = (path, *sorted(params.items()))
        with self._lock:
            if key not in self._requests:
                self._requests[key] = run_in_background(
                    lambda: _SESSION.get(f"{_BASE}{path}", params=params, timeout=_TIMEOUT))
            return self._requests[key]

    def _search(self, params: dict, matcher: Optional[TrackMatcher] = None) -> Optional[dict]:
        """/api/search 결과 중 재생 중인 곡과 맞는 것을 반환"""
        try:
            resp = self._request("/search", params).result()
            resp.raise_for_status()
            candidates = _to_candidates(resp.json())
        except Exception as e:
            log.warning("lrclib 검색 실패: %s", describe(e))
            return None
        matcher = matcher or self._matcher
        chosen = matcher.choose(candidates)
        if chosen is None:
            return None
        return chosen.data if matcher.accepts_lyrics(chosen, _lines(chosen.data)) else None


def _to_candidates(items: list[dict]) -> list[Candidate]:
    """검색 응답 → 후보. 가사가 없는 등록본은 제외"""
    results = [(item, _to_result(item)) for item in items]
    return [Candidate([item.get("trackName") or ""], [item.get("artistName") or ""],
                      item.get("duration") or 0, sync_quality(result["lrc_text"] or ""), result)
            for item, result in results if result]


def _to_result(item: dict) -> Optional[dict]:
    """등록본 → 결과. 내용이 빈 가사는 없는 것으로 처리"""
    lrc, plain = item.get("syncedLyrics") or "", item.get("plainLyrics") or ""
    if not sync_quality(lrc):
        lrc = ""
    if not lrc and not plain.strip():
        return None
    return {"lrc_text": lrc or None, "plain_text": plain or None, "source": "lrclib"}


def _lines(result: dict) -> list[str]:
    """결과의 가사 줄"""
    if result["lrc_text"]:
        return [line.text for line in parse_lrc(result["lrc_text"])]
    return result["plain_text"].splitlines()
