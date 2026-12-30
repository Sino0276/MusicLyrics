"""syncedlyrics 기반 소스 공통 헬퍼 (Musixmatch, NetEase 등).

syncedlyrics의 곡 선택은 단어 일부만 겹쳐도 합격시켜 가수가 다른 동명이곡을 고르므로,
검색과 가사 받기에만 쓰고 후보 선택은 TrackMatcher에 맡긴다.
"""
import copy
import logging
import threading
from typing import Callable, Optional

from requests.adapters import HTTPAdapter

from src.log import describe
from src.lyrics.availability import raise_if_temporary
from src.lyrics.lrc_parser import parse_lrc, sync_quality
from src.lyrics.matching import Candidate, TrackMatcher

log = logging.getLogger(__name__)

_MAX_TRIES = 3   # 고른 곡에 싱크 가사가 없을 때 다음 후보까지 확인할 횟수

_providers: dict[Callable, object] = {}
_load_lock = threading.Lock()


def provider(load: Callable[[], object]):
    """syncedlyrics 제공자. 곡마다 새로 접속하지 않도록 연결(session)은 계속 공유한다.

    두 소스가 라이브러리를 동시에 처음 불러오면 교착으로 한쪽이 실패하므로 한 번에 하나씩 불러온다.
    """
    with _load_lock:
        if load not in _providers:
            created = _providers[load] = load()
            # 곡 사이에 서버가 끊은 연결을 다시 쓰다 실패하면 새로 접속해 한 번 더 시도
            created.session.mount("https://", HTTPAdapter(max_retries=1))
        return copy.copy(_providers[load])


def to_result(lyrics, source_name: str) -> Optional[dict]:
    """syncedlyrics의 가사 → 결과. 읽을 수 있는 가사가 없으면 None"""
    lrc = lyrics.synced if lyrics and sync_quality(lyrics.synced or "") else None
    plain = lyrics.unsynced if lyrics else None
    if not lrc and not (plain or "").strip():
        return None
    return {"lrc_text": lrc, "plain_text": plain, "source": source_name}


def fetch_synced(
    search: Callable[[], list[Candidate]],
    get_lrc: Callable[[Candidate], Optional[str]],
    matcher: TrackMatcher,
    source_name: str,
) -> Optional[dict]:
    """후보 검색 → 선택 → 싱크(LRC) 가사 받기. 맞는 곡이 없으면 None, 서버가 답하지 못하면 SourceUnavailable"""
    try:
        for candidate in matcher.ranked(search())[:_MAX_TRIES]:
            lrc = get_lrc(candidate)
            # 싱크 태그가 없는 일반 가사는 사용하지 않음
            lines = [line.text for line in parse_lrc(lrc)] if lrc else []
            if any(text.strip() for text in lines) and matcher.accepts_lyrics(candidate, lines):
                return {"lrc_text": lrc, "plain_text": None, "source": source_name,
                        "verified": matcher.is_verified(candidate)}
    except Exception as e:
        log.warning("%s 검색 실패: %s", source_name, describe(e))
        raise_if_temporary(e)
    return None
