"""Musixmatch 소스 — syncedlyrics 경유, 싱크(LRC) 가사 제공 (pip install syncedlyrics)"""
from typing import Optional

from src.lyrics.matching import Candidate, TrackMatcher

from . import _synced


def _load():
    """syncedlyrics의 Musixmatch 제공자 생성"""
    from syncedlyrics.providers.musixmatch import Musixmatch

    class _Client(Musixmatch):
        def _get(self, action, query):
            """원본은 토큰 발급이 거부되면 10초씩 끝없이 재시도하므로 바로 실패시킴"""
            response = super()._get(action, query)
            if action == "token.get" and response.json()["message"]["header"]["status_code"] == 401:
                raise PermissionError("Musixmatch 토큰 발급 거부")
            return response

    return _Client()


def warm_up() -> None:
    """검색할 때 기다리지 않도록 라이브러리를 미리 불러옴"""
    _synced.provider(_load)


def fetch(artist: str, title: str, matcher: TrackMatcher) -> Optional[dict]:
    """Musixmatch에서 싱크 가사 조회. 미설치/타임아웃/실패 시 None."""
    try:
        provider = _synced.provider(_load)
    except ImportError:
        return None

    def _search() -> list[Candidate]:
        query = [("q", f"{artist} {title}".strip()), ("page_size", "5"), ("page", "1")]
        body = provider._get("track.search", query).json()["message"]["body"]
        tracks = [item["track"] for item in body["track_list"]] if isinstance(body, dict) else []
        return [Candidate([t["track_name"]], [t["artist_name"]], t.get("track_length") or 0, data=t["track_id"])
                for t in tracks]

    def _get_lrc(chosen: Candidate) -> Optional[str]:
        lyrics = provider.get_lrc_by_id(chosen.data)
        return lyrics.synced if lyrics else None

    return _synced.fetch_synced(_search, _get_lrc, matcher, "musixmatch")
