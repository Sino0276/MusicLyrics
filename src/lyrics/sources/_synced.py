"""syncedlyrics 기반 소스 공통 헬퍼 (Musixmatch, NetEase 등).

syncedlyrics의 곡 선택은 단어 일부만 겹쳐도 합격시켜 가수가 다른 동명이곡을 고르므로,
검색과 가사 받기에만 쓰고 후보 선택은 TrackMatcher에 맡긴다.
자체 timeout이 없는 동기 호출이라 ThreadPoolExecutor로 상한선을 적용한다.
"""
import atexit
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Optional

from src.lyrics.lrc_parser import parse_lrc
from src.lyrics.matching import Candidate, TrackMatcher

_TIMEOUT = 10
_MAX_TRIES = 3   # 고른 곡에 싱크 가사가 없을 때 다음 후보까지 확인할 횟수
# musixmatch + netease 등 여러 소스가 동시에 호출될 수 있어 워커 2개 확보
_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="synced")
atexit.register(_executor.shutdown, wait=False)


def fetch_synced(
    search: Callable[[], list[Candidate]],
    get_lrc: Callable[[Candidate], Optional[str]],
    matcher: TrackMatcher,
    source_name: str,
) -> Optional[dict]:
    """후보 검색 → 선택 → 싱크(LRC) 가사 받기. 타임아웃/실패/맞는 곡 없음은 None."""
    def _run() -> Optional[str]:
        for candidate in matcher.ranked(search())[:_MAX_TRIES]:
            lrc = get_lrc(candidate)
            # 싱크 태그가 없는 일반 가사는 사용하지 않음
            lines = [line.text for line in parse_lrc(lrc)] if lrc else []
            if any(text.strip() for text in lines) and matcher.accepts_lyrics(candidate, lines):
                return lrc
        return None

    try:
        lrc = _executor.submit(_run).result(timeout=_TIMEOUT)
    except Exception:
        return None
    return {"lrc_text": lrc, "plain_text": None, "source": source_name} if lrc else None
