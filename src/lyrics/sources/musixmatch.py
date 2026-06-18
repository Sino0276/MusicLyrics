"""Musixmatch 소스 — syncedlyrics 경유, 싱크(LRC) 가사 제공 (pip install syncedlyrics)"""
from typing import Optional

from . import _synced


def fetch(artist: str, title: str) -> Optional[dict]:
    """Musixmatch에서 싱크 가사 조회. 미설치/타임아웃/실패 시 None."""
    return _synced.fetch_synced(artist, title, "Musixmatch", "musixmatch")
