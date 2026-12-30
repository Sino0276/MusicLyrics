"""서버가 답하지 못한 검색과 "가사 없음"의 구분, 요청을 거절한 서버를 쉬게 하기.

연결이 끊기거나 서버가 요청을 거절했을 때 가사가 없다고 저장하면 잠시 동안 다시 찾지 않게 된다.
소스는 이런 경우 None 대신 SourceUnavailable을 일으킨다.
서버로 보내는 요청은 소스마다 하나씩 둔 Server.ask를 거친다. 거절당한 뒤에도 계속 요청하면
거절이 길어지므로, 쉬는 동안에는 요청하지 않고 바로 SourceUnavailable을 일으킨다.
"""
import logging
import threading
import time
from typing import Callable, Optional, TypeVar

import requests

from src.log import describe

log = logging.getLogger(__name__)

_REFUSED = (403, 429)   # 요청이 많거나 접근을 막았을 때의 HTTP 상태. 5xx는 서버 오류
_REST_SEC = (300, 600, 1200, 1800)   # 거절당한 뒤 쉬는 시간. 다시 요청해도 거절당하면 늘리고, 마지막 값을 되풀이
_MAX_REST_SEC = 3600.0  # 서버가 더 오래 기다리라고 해도 이만큼까지만 쉼

T = TypeVar("T")


class SourceUnavailable(OSError):
    """서버가 답하지 못해 가사가 있는지 알 수 없음. 잠시 뒤 다시 찾아볼 것"""

    def __init__(self, retry_after: float = 0.0):
        super().__init__()
        self.retry_after = retry_after   # 이 시간(초)이 지나기 전에는 다시 찾아도 소용없음


class Server:
    """요청을 거절하면 한동안 요청하지 않는 서버"""

    def __init__(self, name: str):
        self._name = name
        self._lock = threading.Lock()
        self._refusals = 0          # 연달아 거절당한 횟수
        self._refused_at = 0.0
        self._rest_until = 0.0

    def ask(self, request: Callable[[], T], by_user: bool = False) -> T:
        """요청을 보내고 결과를 반환. 쉬는 중이거나 거절당하면 SourceUnavailable, 다른 오류는 그대로 일으킴.

        by_user면 사용자가 직접 시킨 요청이므로 쉬는 중에도 보낸다.
        """
        if not by_user:
            self.check()
        asked_at = time.monotonic()
        try:
            answer = request()
            if isinstance(answer, requests.Response) and answer.status_code in _REFUSED:
                answer.raise_for_status()
        except Exception as e:
            if not _is_refusal(e):
                raise
            self._rest(e)
            raise SourceUnavailable(self._rest_left()) from e
        if asked_at >= self._refused_at:   # 거절당하기 전에 보낸 요청의 답은 지금 상태를 알려 주지 않음
            self.wake()
        return answer

    def check(self) -> None:
        """쉬는 중이면 SourceUnavailable"""
        left = self._rest_left()
        if left > 0:
            raise SourceUnavailable(left)

    def wake(self) -> None:
        """거절당한 기록을 지우고 다시 요청할 수 있게 함"""
        with self._lock:
            self._refusals, self._rest_until = 0, 0.0

    def _rest_left(self) -> float:
        """남은 쉬는 시간 (초)"""
        return max(0.0, self._rest_until - time.monotonic())

    def _rest(self, error: Exception) -> None:
        """거절당함 — 쉬기 시작. 동시에 보낸 요청들이 함께 거절당하면 한 번으로 봄"""
        with self._lock:
            if self._rest_left() > 0:
                return
            seconds = float(_REST_SEC[min(self._refusals, len(_REST_SEC) - 1)])
            asked = getattr(getattr(error, "response", None), "headers", {}).get("Retry-After") or ""
            if asked.isdecimal():
                seconds = max(seconds, min(float(asked), _MAX_REST_SEC))
            self._refusals += 1
            self._refused_at = time.monotonic()
            self._rest_until = self._refused_at + seconds
        log.warning("%s가 요청을 거절해 %d분 동안 요청하지 않음: %s", self._name, seconds // 60, describe(error))


def _is_refusal(error: Exception) -> bool:
    """서버가 요청을 거절한 오류인지. 응답 본문으로 거절한 경우는 소스가 PermissionError로 알림"""
    status = getattr(getattr(error, "response", None), "status_code", None)
    return isinstance(error, PermissionError) or status in _REFUSED


def _is_temporary(error: Exception) -> bool:
    """잠시 뒤에는 될 수 있는 오류인지. 응답을 해석하지 못했거나 API 키가 틀린 것은 기다려도 같음"""
    response = getattr(error, "response", None)
    if isinstance(error, requests.RequestException) and response is not None:
        return response.status_code in _REFUSED or response.status_code >= 500
    return isinstance(error, OSError) and not isinstance(error, ValueError)


def handle_failure(source_log: logging.Logger, action: str, error: Exception) -> None:
    """실패한 요청을 기록하고, 잠시 뒤에는 될 수 있는 오류면 SourceUnavailable을 일으킴"""
    if isinstance(error, SourceUnavailable):
        raise error   # 거절은 Server가, 나머지는 처음 실패한 자리에서 이미 기록함
    source_log.warning("%s 실패: %s", action, describe(error))
    if _is_temporary(error):
        raise SourceUnavailable() from error


def first_found(*searches: Callable[[], Optional[dict]]) -> Optional[dict]:
    """차례로 검색해 처음 찾은 결과. 하나가 답하지 못해도 나머지를 확인하고, 끝내 찾지 못했을 때만 알림"""
    unavailable = None
    for search in searches:
        try:
            if found := search():
                return found
        except SourceUnavailable as e:
            unavailable = e
    if unavailable:
        raise unavailable
    return None
