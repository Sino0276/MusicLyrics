"""Musixmatch 소스 — syncedlyrics 경유, 싱크(LRC) 가사 제공 (pip install syncedlyrics)"""
from typing import Optional

from src.lyrics.availability import Server
from src.lyrics.matching import Candidate, TrackMatcher

from . import _synced

_REFUSED = (401, 402, 403, 429)   # 응답 본문에 적힌 상태: 토큰 만료, 사용량 초과, 접근 거부
_GET_LYRICS = "track.subtitle.get"

SERVER = Server("musixmatch")


def _load():
    """syncedlyrics의 Musixmatch 제공자 생성"""
    from syncedlyrics.providers.musixmatch import Musixmatch

    class _Client(Musixmatch):
        def _get(self, action, query):
            """거절당하면 바로 실패시킴. 원본은 토큰 발급이 거부되면 10초씩 끝없이 재시도하고,
            가사를 받을 때의 거절은 가사 없음으로 처리함"""
            response = super()._get(action, query)
            if response.status_code == 404:   # 가사가 없다는 뜻
                return response
            response.raise_for_status()
            status = response.json()["message"]["header"].get("status_code")
            # 가사의 403은 이 곡만 제공하지 않는 것일 수 있어 거절로 보지 않음
            if status in _REFUSED and not (status == 403 and action == _GET_LYRICS):
                raise PermissionError("Musixmatch 요청 거부")
            return response

    return _Client()


def warm_up() -> None:
    """검색할 때 기다리지 않도록 라이브러리를 미리 불러옴"""
    _synced.provider(_load)


def _search(provider, artist: str, title: str, by_user: bool = False) -> list[Candidate]:
    """곡 검색 (가사는 포함되지 않음)"""
    query = [("q", f"{artist} {title}".strip()), ("page_size", "5"), ("page", "1")]
    body = SERVER.ask(lambda: provider._get("track.search", query), by_user).json()["message"]["body"]
    tracks = [item["track"] for item in body["track_list"]] if isinstance(body, dict) else []
    return [Candidate([t["track_name"]], [t["artist_name"]], t.get("track_length") or 0, data=t["track_id"])
            for t in tracks]


def _lyrics(provider, track_id: int, by_user: bool = False):
    """곡의 가사 (syncedlyrics의 Lyrics). 없으면 None"""
    return SERVER.ask(lambda: provider.get_lrc_by_id(track_id), by_user)


def list_candidates(artist: str, title: str) -> list[Candidate]:
    """사용자가 직접 고를 후보. 요청할 수 없으면 예외"""
    return _search(_synced.provider(_load), artist, title, by_user=True)


def load_lyrics(candidate: Candidate) -> Optional[dict]:
    """고른 후보의 가사"""
    return _synced.to_result(_lyrics(_synced.provider(_load), candidate.data, by_user=True), "musixmatch")


def fetch(artist: str, title: str, matcher: TrackMatcher) -> Optional[dict]:
    """Musixmatch에서 싱크 가사 조회. 미설치이거나 맞는 곡이 없으면 None"""
    try:
        provider = _synced.provider(_load)
    except ImportError:
        return None

    def _get_lrc(chosen: Candidate) -> Optional[str]:
        lyrics = _lyrics(provider, chosen.data)
        return lyrics.synced if lyrics else None

    return _synced.fetch_synced(
        lambda: _search(provider, artist, title), _get_lrc, matcher, "musixmatch")
