"""NetEase 소스 — syncedlyrics 경유, 싱크(LRC) 가사 제공 (일본/중화권 곡 강점)"""
from typing import Optional

from src.lyrics.availability import Server
from src.lyrics.matching import Candidate, TrackMatcher

from . import _synced

_LIMIT = 10
_SITE = "https://music.163.com/"
_OK, _MISSING = 200, 404   # 응답 본문에 적힌 상태

SERVER = Server("netease")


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
    provider = _synced.provider(_load)
    SERVER.check()
    provider.session.head(_SITE, timeout=5)


def _ask(provider, url: str, params: dict, by_user: bool) -> dict:
    """API 요청 → 응답 본문. 요청이 많으면 HTTP 200으로 답하면서 본문에만 거절했다고 적음"""
    def _request() -> dict:
        response = provider.session.get(url, params=params)
        response.raise_for_status()
        body = response.json()
        if body.get("code", _OK) not in (_OK, _MISSING):
            raise PermissionError("NetEase 요청 거부")
        return body
    return SERVER.ask(_request, by_user)


def _search(provider, artist: str, title: str, by_user: bool = False) -> list[Candidate]:
    """곡 검색 (가사는 포함되지 않음)"""
    params = {"limit": _LIMIT, "type": 1, "offset": 0, "s": f"{artist} {title}".strip()}
    body = _ask(provider, provider.API_ENDPOINT_METADATA, params, by_user)
    return [_to_candidate(s) for s in (body.get("result") or {}).get("songs") or []]


def _lyrics(provider, song_id: int, by_user: bool = False):
    """곡의 가사 (syncedlyrics의 Lyrics). 라이브러리의 함수는 거절을 가사 없음으로 처리하므로 직접 요청"""
    from syncedlyrics.utils import Lyrics
    body = _ask(provider, provider.API_ENDPOINT_LYRICS, {"id": song_id, "lv": 1}, by_user)
    lyrics = Lyrics()
    lyrics.add_unknown((body.get("lrc") or {}).get("lyric"))
    return lyrics


def list_candidates(artist: str, title: str) -> list[Candidate]:
    """사용자가 직접 고를 후보. 요청할 수 없으면 예외"""
    return _search(_synced.provider(_load), artist, title, by_user=True)


def load_lyrics(candidate: Candidate) -> Optional[dict]:
    """고른 후보의 가사"""
    return _synced.to_result(_lyrics(_synced.provider(_load), candidate.data, by_user=True), "netease")


def fetch(artist: str, title: str, matcher: TrackMatcher) -> Optional[dict]:
    """NetEase에서 싱크 가사 조회. 미설치이거나 맞는 곡이 없으면 None"""
    try:
        provider = _synced.provider(_load)
    except ImportError:
        return None

    return _synced.fetch_synced(
        lambda: _search(provider, artist, title), lambda chosen: _lyrics(provider, chosen.data).synced,
        matcher, "netease")
