"""LRCLIB API 소스 (https://lrclib.net) — 무료, 인증 불필요, LRC 제공"""
import logging
import threading
import time
from concurrent.futures import Future
from typing import Callable, Optional

import requests

from src.log import describe
from src.lyrics.availability import Server, SourceUnavailable, first_found, handle_failure
from src.lyrics.lrc_parser import parse_lrc, sync_quality
from src.lyrics.matching import Candidate, GuessMatcher, TrackMatcher, is_comparable, is_complete_copy, same_lyrics
from src.lyrics.normalizer import compose, split_trailing_paren
from src.lyrics.race import run_in_background
from src.lyrics.romaji import is_japanese_version, is_romaji
from src.version import REPO, VERSION

log = logging.getLogger(__name__)

_BASE = "https://lrclib.net/api"
_SESSION = requests.Session()
# 서버 운영자가 어떤 앱인지 알 수 있게 함
_SESSION.headers["User-Agent"] = f"LyricsOverlay/{VERSION} (https://github.com/{REPO})"
_TIMEOUT = 8
_MIN_SAME_SONGS = 3    # 제목이 같은 노래가 하나뿐이라고 볼 최소 등록 수
_MAX_COPY_SEARCHES = 4  # 가사가 같은 싱크 등록본을 찾을 때 보낼 최대 요청 수
_JAPANESE_WAIT = 2.0   # 로마자 가사를 찾은 뒤 일본어 가사를 더 찾아보는 시간 (초)

SERVER = Server("lrclib")


def warm_up() -> None:
    """검색할 때 기다리지 않도록 서버에 미리 접속"""
    SERVER.check()
    _SESSION.head("https://lrclib.net/", timeout=5)


def _get(path: str, params: dict, by_user: bool = False) -> requests.Response:
    """API 요청"""
    return SERVER.ask(lambda: _SESSION.get(f"{_BASE}{path}", params=params, timeout=_TIMEOUT), by_user)


def list_candidates(artist: str, title: str) -> list[Candidate]:
    """사용자가 직접 고를 후보 (가사 포함). 두 방식 모두 실패하면 예외"""
    searches = [{"q": f"{artist} {title}".strip()}]
    if title:
        searches.append({"track_name": title})
    requests_ = [run_in_background(lambda params=params: _get("/search", params, by_user=True))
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
        self._unsynced: list[Candidate] = []   # 찾은 싱크 없는 등록본 (가수까지 확인한 것)

    def fetch(self, artist: str, title: str, album: str = "", duration: float = 0) -> Optional[dict]:
        """
        싱크 가사(LRC) 우선 반환. 없으면 plain_text.
        반환값: {"lrc_text": str|None, "plain_text": str|None, "source": "lrclib", "verified": 가수까지 확인했는지}
        서버가 답하지 못하면 SourceUnavailable (아래 검색들도 같음)
        """
        params = {"artist_name": artist, "track_name": title}
        if album:
            params["album_name"] = album
        if duration > 0:
            params["duration"] = int(duration)

        try:
            resp = self._request("/get", params).result()
            if resp.status_code == 404:
                return self._search_both(artist, title)
            resp.raise_for_status()
            found = _to_candidates([resp.json()])
            # 서버는 제목의 표시(KR Version)와 다른 언어로 부른 가사를 주기도 함
            if found and not self._matcher.in_right_language(_lines(found[0].data)):
                return self._search_both(artist, title)
            return self._to_answer(found[0], found, self._matcher) if found else None
        except Exception as e:
            handle_failure(log, "lrclib 조회", e)
            return None

    def _search_both(self, artist: str, title: str) -> Optional[dict]:
        """가수와 제목으로, 없으면 제목만으로 검색. 가수 표기가 다른 경우가 많아 대부분 둘 다 필요하므로 함께 요청해 둠"""
        self._request("/search", {"track_name": title})
        return first_found(lambda: self._search({"artist_name": artist, "track_name": title}),
                           lambda: self.search_by_title(title))

    def search_by_title(self, title: str) -> Optional[dict]:
        """제목만으로 검색 — 가수 표기가 다르거나 커버곡일 때 사용"""
        return self._search({"track_name": title})

    def search_guess(self, artist: str, title: str, by_title: bool, matcher: TrackMatcher) -> Optional[dict]:
        """추정한 가수와 곡명으로 검색. by_title이면 제목만으로도 확인"""
        queries = [{"artist_name": artist, "track_name": title}]
        if by_title:
            queries.append({"track_name": title})
        return first_found(*(lambda q=query: self._search(q, matcher) for query in queries))

    def search_only_song(self, title: str, matcher: GuessMatcher) -> Optional[dict]:
        """추정한 곡명으로 등록된 노래가 하나뿐이면 가수를 확인하지 못해도 그 가사를 반환.

        번역한 제목(유령도쿄)이나 커버한 사람만 적힌 제목은 원곡 가수를 알 수 없어 이 방법으로만 찾을 수 있다.
        """
        candidates = matcher.same_titled(self._candidates({"track_name": title}))
        if len(candidates) < _MIN_SAME_SONGS:
            return None
        first, *others = [_lines(c.data) for c in candidates]
        if not all(same_lyrics(first, other) or is_japanese_version(first, other)
                   or is_japanese_version(other, first) for other in others):
            return None
        chosen = next(iter(matcher.near_length(candidates)), None)
        if chosen is None or not matcher.accepts_lyrics(chosen, _lines(chosen.data)):
            return None
        return self._to_answer(chosen, candidates, matcher)

    @property
    def has_unsynced(self) -> bool:
        """지금까지의 검색에서 가수까지 확인한 싱크 없는 가사를 찾은 적이 있는지"""
        return bool(self._unsynced)

    def search_synced_copy(self, is_over: Callable[[], bool] = lambda: False) -> Optional[dict]:
        """찾아 둔 싱크 없는 가사와 가사가 같고 싱크도 있는 등록본을 반환. is_over가 True면 더 찾지 않음.

        같은 노래가 다른 언어의 제목으로 따로 등록된 경우가 많다 (여로 = Voyage). 제목 대신 가사로 같은
        노래임을 확인하므로, 등록본에 적힌 제목과 가수, 가사가 같은 등록본의 제목, 추정한 곡명으로 넓게 찾는다.
        덤으로 찾는 것이므로 서버가 답하지 못해도 검색이 실패했다고 알리지 않는다.
        """
        chosen = self._unsynced[0]
        lyrics = _lines(chosen.data)
        first = [("track_name", chosen.titles[0]), ("q", chosen.artists[0])]
        titles = [guess.title for guess in self._matcher.guesses]
        copies: list[Candidate] = []
        asked: set[tuple] = set()
        while (first or titles) and len(asked) < _MAX_COPY_SEARCHES and not is_over():
            field, text = first.pop(0) if first else ("track_name", titles.pop(0))
            text = compose(text)
            if text and (field, text.casefold()) not in asked:
                asked.add((field, text.casefold()))
                try:
                    found = [c for c in self._candidates({field: text}) if _is_copy(_lines(c.data), lyrics)]
                except SourceUnavailable:
                    continue
                copies += found
                # 추정한 곡명보다 확실하므로 먼저 확인. 덧붙인 괄호는 등록본마다 달라 뺌
                titles = [(split_trailing_paren(c.titles[0]) or c.titles)[0] for c in found] + titles
            # 같은 제목의 다른 가수보다 그 가수의 등록본이 잘 맞으므로 둘 다 찾아본 뒤에 고름
            if not first and (synced := self._matcher.fitting_sync(copies, chosen)):
                return {**synced.data, "verified": True}
        return None

    def _request(self, path: str, params: dict) -> Future:
        """요청 시작. 이미 보낸 요청이면 그 응답을 사용"""
        # 서버는 검색어의 대소문자를 구분하지 않음
        key = (path, *sorted((name, str(value).casefold()) for name, value in params.items()))
        with self._lock:
            if key not in self._requests:
                self._requests[key] = run_in_background(lambda: _get(path, params))
            return self._requests[key]

    def _candidates(self, params: dict) -> list[Candidate]:
        """/api/search의 결과 전부. 서버가 답하지 못하면 SourceUnavailable"""
        try:
            resp = self._request("/search", params).result()
            resp.raise_for_status()
            return _to_candidates(resp.json())
        except Exception as e:
            handle_failure(log, "lrclib 검색", e)
            return []

    def _search(self, params: dict, matcher: Optional[TrackMatcher] = None) -> Optional[dict]:
        """/api/search 결과 중 재생 중인 곡과 맞는 것을 반환"""
        candidates = self._candidates(params)
        matcher = matcher or self._matcher
        chosen = next((c for c in matcher.ranked(candidates) if matcher.in_right_language(_lines(c.data))), None)
        if chosen is None:
            return None
        if not matcher.accepts_lyrics(chosen, _lines(chosen.data)):
            return None
        return self._to_answer(chosen, candidates, matcher)

    def _to_answer(self, chosen: Candidate, candidates: list[Candidate], matcher: TrackMatcher) -> dict:
        """고른 후보 → 검색 결과. 일본어 가사로 바꿔도 같은 노래이므로 가수는 처음 고른 후보로 확인"""
        is_verified = matcher.is_verified(chosen)
        chosen = self._in_japanese(chosen, candidates, matcher)
        lines = _lines(chosen.data)
        if is_verified and not chosen.data["lrc_text"] and (is_comparable(lines) or is_romaji(lines)):
            self._unsynced.append(chosen)
        return {**chosen.data, "verified": is_verified}

    def _in_japanese(self, chosen: Candidate, candidates: list[Candidate], matcher: TrackMatcher) -> Candidate:
        """고른 가사가 로마자면 같은 노래를 일본어로 적은 등록본을 찾아 대신 반환. 없으면 그대로 반환"""
        romaji = _lines(chosen.data)
        if not is_romaji(romaji):
            return chosen

        def _best(found: list[Candidate]) -> Optional[Candidate]:
            # 가사로 같은 노래임을 확인하므로 가수와 제목의 표기가 달라도 됨
            same = [c for c in found if (c.data["lrc_text"] or not chosen.data["lrc_text"])
                    and matcher.same_length(c, chosen) and is_japanese_version(_lines(c.data), romaji)]
            return next(iter(matcher.rank_order(same)), None)

        better = _best(candidates)
        if better:
            return better
        # 커버는 원곡의 가수와 제목으로 등록되어 있으므로 고른 등록본에 적힌 정보로 검색
        artist, title = chosen.artists[0], chosen.titles[0]
        deadline = time.monotonic() + _JAPANESE_WAIT
        searches = [self._request("/search", params) for params in (
            {"artist_name": artist, "track_name": title}, {"track_name": title})]
        for search in searches:
            try:
                resp = search.result(timeout=max(0, deadline - time.monotonic()))
                resp.raise_for_status()
                better = _best(_to_candidates(resp.json()))
            except Exception as e:
                log.warning("lrclib 일본어 가사 검색 실패: %s", describe(e))
            if better:
                return better
        return chosen


def _is_copy(copy: list[str], lyrics: list[str]) -> bool:
    """같은 노래의 가사를 빠짐없이 적은 것인지 (로마자 가사를 일본어로 적은 경우 포함)"""
    return is_complete_copy(copy, lyrics) or is_japanese_version(copy, lyrics)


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
