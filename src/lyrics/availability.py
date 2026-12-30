"""서버가 답하지 못한 검색과 "가사 없음"의 구분.

연결이 끊기거나 서버가 요청을 거절했을 때 가사가 없다고 저장하면 잠시 동안 다시 찾지 않게 된다.
소스는 이런 경우 None 대신 SourceUnavailable을 일으킨다.
"""
from typing import Callable, Optional

import requests

_REFUSED = (403, 429)   # 요청이 많거나 접근을 막았을 때의 HTTP 상태. 5xx는 서버 오류


class SourceUnavailable(OSError):
    """서버가 답하지 못해 가사가 있는지 알 수 없음. 잠시 뒤 다시 찾아볼 것"""


def _is_temporary(error: Exception) -> bool:
    """잠시 뒤에는 될 수 있는 오류인지. 응답을 해석하지 못했거나 API 키가 틀린 것은 기다려도 같음"""
    response = getattr(error, "response", None)
    if isinstance(error, requests.RequestException) and response is not None:
        return response.status_code in _REFUSED or response.status_code >= 500
    return isinstance(error, OSError) and not isinstance(error, ValueError)


def raise_if_temporary(error: Exception) -> None:
    """잠시 뒤에는 될 수 있는 오류면 SourceUnavailable로 바꿔 일으킴"""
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
