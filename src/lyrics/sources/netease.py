"""NetEase 소스 — syncedlyrics 경유, 싱크(LRC) 가사 제공 (일본/중화권 곡 강점)"""
from typing import Optional

from src.lyrics.matching import Candidate, TrackMatcher

from . import _synced

_LIMIT = 10
_SITE = "https://music.163.com/"


def _to_candidate(song: dict) -> Candidate:
    """검색 결과 → 후보. 원제·번역 제목과 가수 별칭도 비교에 사용"""
    artists = song.get("artists") or []
    return Candidate(
        titles=[song.get("name") or "", *(song.get("alias") or []), *(song.get("transNames") or [])],
        artists=[name for a in artists
                 for name in (a.get("name"), a.get("trans"), *(a.get("alias") or [])) if name],
        duration=(song.get("duration") or 0) / 1000,
        data=song["id"],
    )


def _load():
    """syncedlyrics의 NetEase 제공자 생성"""
    from syncedlyrics.providers.netease import NetEase
    return NetEase()


def warm_up() -> None:
    """검색할 때 기다리지 않도록 라이브러리를 불러오고 서버에 미리 접속"""
    _synced.provider(_load).session.head(_SITE, timeout=5)


def _search(provider, artist: str, title: str) -> list[Candidate]:
    """곡 검색 (가사는 포함되지 않음)"""
    params = {"limit": _LIMIT, "type": 1, "offset": 0, "s": f"{artist} {title}".strip()}
    response = provider.session.get(provider.API_ENDPOINT_METADATA, params=params)
    response.raise_for_status()
    body = response.json()
    if body.get("code", 200) != 200:
        raise PermissionError("NetEase 요청 거부")
    return [_to_candidate(s) for s in (body.get("result") or {}).get("songs") or []]


def list_candidates(artist: str, title: str) -> list[Candidate]:
    """사용자가 직접 고를 후보. 요청할 수 없으면 예외"""
    return _search(_synced.provider(_load), artist, title)


def load_lyrics(candidate: Candidate) -> Optional[dict]:
    """고른 후보의 가사"""
    return _synced.to_result(_synced.provider(_load).get_lrc_by_id(candidate.data), "netease")


def fetch(artist: str, title: str, matcher: TrackMatcher) -> Optional[dict]:
    """NetEase에서 싱크 가사 조회. 미설치이거나 맞는 곡이 없으면 None"""
    try:
        provider = _synced.provider(_load)
    except ImportError:
        return None

    def _get_lrc(chosen: Candidate) -> Optional[str]:
        lyrics = provider.get_lrc_by_id(chosen.data)
        return lyrics.synced if lyrics else None

    return _synced.fetch_synced(
        lambda: _search(provider, artist, title), _get_lrc, matcher, "netease")
