"""syncedlyrics 기반 소스 공통 헬퍼 (Musixmatch, NetEase 등).

syncedlyrics는 동기 blocking 호출이고 자체 timeout이 없어 ThreadPoolExecutor로 상한선을 적용한다.
provider만 다른 소스(musixmatch/netease)가 이 헬퍼를 공유한다.
"""
import atexit
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from typing import Optional

_TIMEOUT = 10
# musixmatch + netease 등 여러 소스가 동시에 호출될 수 있어 워커 2개 확보
_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="synced")
atexit.register(_executor.shutdown, wait=False)


def fetch_synced(artist: str, title: str, provider: str, source_name: str) -> Optional[dict]:
    """syncedlyrics provider로 싱크(LRC) 가사 조회. 미설치/타임아웃/실패 시 None."""
    try:
        import syncedlyrics
    except ImportError:
        return None

    query = f"{artist} {title}".strip()
    # synced_only=True: 싱크 가사만 받아 plain 혼입 방지
    try:
        future = _executor.submit(
            syncedlyrics.search, query, providers=[provider], synced_only=True
        )
        lrc = future.result(timeout=_TIMEOUT)
    except (FuturesTimeoutError, Exception):
        return None

    if not lrc:
        return None
    return {"lrc_text": lrc, "plain_text": None, "source": source_name}
