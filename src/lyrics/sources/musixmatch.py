"""Musixmatch 소스 — syncedlyrics 경유, 싱크(LRC) 가사 제공 (pip install syncedlyrics)"""
from typing import Optional

from src.lyrics.matching import Candidate, TrackMatcher

from . import _synced


def fetch(artist: str, title: str, matcher: TrackMatcher) -> Optional[dict]:
    """Musixmatch에서 싱크 가사 조회. 미설치/타임아웃/실패 시 None."""
    try:
        from syncedlyrics.providers.musixmatch import Musixmatch
    except ImportError:
        return None
    provider = Musixmatch()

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
