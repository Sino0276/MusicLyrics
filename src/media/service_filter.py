"""재생 중인 미디어가 어느 서비스에서 나왔는지 판별하고 허용 여부를 결정한다.

브라우저(PWA 포함)의 재생 정보는 모두 같은 앱 ID로 잡혀 유튜브와 유튜브 뮤직이
구분되지 않는다. 그래서 브라우저 재생은 곡 제목을 창 제목과 대조해 판별한다.
브라우저/서비스의 표시 방식이 바뀌면 이 파일만 고치면 된다.
"""
import ctypes
import functools
import re
import sys
import time
import unicodedata
from ctypes import wintypes
from enum import Enum
from typing import Callable, Iterable

YOUTUBE_MUSIC = "youtube_music"
SPOTIFY = "spotify"
YOUTUBE = "youtube"
OTHER = "other"
UNKNOWN = "unknown"   # 유튜브 뮤직인지 확인할 수 없음 (설정 항목 아님)

# 설정 화면에 노출되는 순서
SERVICES = [YOUTUBE_MUSIC, SPOTIFY, YOUTUBE, OTHER]
DEFAULT_ALLOWED = [YOUTUBE_MUSIC, SPOTIFY]

# 브라우저 앱 ID — Firefox는 설치 경로 해시(16자리 16진수)라 값 대신 형태로 판별
_BROWSER_APP_ID = re.compile(
    r"^[0-9A-F]{16}$|firefox|chrome|msedge|whale|brave|opera|vivaldi", re.IGNORECASE
)
_BROWSER_WINDOW_CLASSES = {"MozillaWindowClass", "Chrome_WidgetWin_1"}

# 곡명 없이 서비스와 브라우저 이름만 남은 유튜브 뮤직 창 제목 (재생하지 않을 때의 모습)
_IDLE_MUSIC_TITLE = re.compile(
    r"(youtube music|mozilla firefox|google chrome|microsoft edge|naver whale|whale|brave|opera|vivaldi"
    r"|[\W\d_])+")

# 곡 전환 직후에는 창 제목이 늦게 바뀌므로 이 시간만큼 기다린 뒤 실패로 판정
_GRACE_SEC = 3.0
# 기억해 둘 판정 개수 상한
_MAX_REMEMBERED = 500
# 한 번에 확인할 창 개수 상한. 찾는 도중에 창 순서가 계속 바뀌어도 끝나게 함
_MAX_WINDOWS = 500


class Decision(Enum):
    ALLOW = "allow"
    BLOCK = "block"
    PENDING = "pending"   # 아직 판단할 수 없음


@functools.cache
def _user32():
    """창을 찾는 Windows 함수들"""
    dll = ctypes.WinDLL("user32")
    dll.FindWindowExW.restype = wintypes.HWND
    dll.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
    dll.IsWindowVisible.argtypes = [wintypes.HWND]
    dll.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    return dll


def browser_window_titles() -> list[str]:
    """화면에 있는 브라우저 창들의 제목 목록 (최소화된 창 포함)"""
    if sys.platform != "win32":
        return []
    user32 = _user32()
    titles: list[str] = []
    title = ctypes.create_unicode_buffer(1024)
    # 모든 창을 하나씩 확인하지 않고 브라우저 창만 찾음 (0.5초마다 불리므로 가벼워야 함)
    for window_class in _BROWSER_WINDOW_CLASSES:
        window = None
        for _ in range(_MAX_WINDOWS):
            window = user32.FindWindowExW(None, window, window_class, None)
            if not window:
                break
            if user32.IsWindowVisible(window):
                user32.GetWindowTextW(window, title, 1024)
                titles.append(title.value)
    return titles


def _normalize(text: str) -> str:
    """전각/대소문자/공백 차이를 없앤 비교용 문자열"""
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


class ServiceFilter:
    """재생 정보 → 서비스 판별 → 허용 목록 적용"""

    def __init__(
        self,
        allowed: Iterable[str] = DEFAULT_ALLOWED,
        window_titles: Callable[[], list[str]] = browser_window_titles,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._allowed = frozenset(allowed)
        self._window_titles = window_titles
        self._clock = clock
        # 확인된 판정: 일시정지/탭 전환으로 창 제목에서 곡명이 사라져도 유지
        self._remembered: dict[tuple, str] = {}
        # 판별되지 않은 곡을 처음 본 시각
        self._unknown_since: dict[tuple, float] = {}

    def set_allowed(self, allowed: Iterable[str]) -> None:
        """허용 목록 교체 (다른 스레드에서 호출 가능 — 참조 교체만 수행)"""
        self._allowed = frozenset(allowed)

    def decide(self, app_id: str, title: str, artist: str,
               playing: bool) -> tuple[Decision, str]:
        """(허용 여부, 서비스) 반환"""
        if not title:
            return Decision.PENDING, UNKNOWN
        service = self._identify(app_id, title, artist)
        if service != UNKNOWN:
            allowed = service in self._allowed
            return (Decision.ALLOW if allowed else Decision.BLOCK), service

        # 후보가 전부 허용/차단이면 구분할 필요가 없음
        candidates = {YOUTUBE_MUSIC, YOUTUBE, OTHER}
        if candidates <= self._allowed:
            return Decision.ALLOW, OTHER
        if not candidates & self._allowed:
            return Decision.BLOCK, OTHER

        key = (app_id, title, artist)
        if not playing:
            # 일시정지 중에는 창 제목에 곡명이 없어 실패로 단정할 수 없음
            self._unknown_since.pop(key, None)
            return Decision.PENDING, UNKNOWN
        now = self._clock()
        if key not in self._unknown_since:
            self._unknown_since = {key: now}
        if now - self._unknown_since[key] < _GRACE_SEC:
            return Decision.PENDING, UNKNOWN
        service = self._other_than_music()
        if service != UNKNOWN:
            # 창 제목이 늦게 바뀐 경우에 바로잡을 수 있도록 이 판정은 기억하지 않음
            return (Decision.ALLOW if service in self._allowed else Decision.BLOCK), service
        # 구분 실패 → 가사가 안 나오는 것보다 보여 주는 쪽을 택함
        return Decision.ALLOW, UNKNOWN

    def _identify(self, app_id: str, title: str, artist: str) -> str:
        """서비스 판별. 유튜브 뮤직 여부를 알 수 없으면 UNKNOWN"""
        if "spotify" in app_id.lower():
            return SPOTIFY
        if not _BROWSER_APP_ID.search(app_id):
            return OTHER

        key = (app_id, title, artist)
        song = _normalize(title)
        windows = [_normalize(t) for t in self._window_titles()]
        music_windows = [w for w in windows if "youtube music" in w]

        # 1) 창 제목에서 곡명이 확인되면 이전 판정보다 우선
        if any(song in w for w in music_windows):
            return self._remember(key, YOUTUBE_MUSIC)
        if any(song in w for w in windows
               if "youtube" in w and w not in music_windows):
            return self._remember(key, YOUTUBE)
        # 2) 이전에 확인한 곡
        if key in self._remembered:
            return self._remembered[key]
        # 3) 유튜브 뮤직 창이 아예 없으면 다른 사이트의 재생
        if not music_windows:
            return self._remember(key, OTHER)
        return UNKNOWN

    def _other_than_music(self) -> str:
        """확인되지 않은 재생이 유튜브 뮤직이 아닌 것이 분명하면 그 서비스, 아니면 UNKNOWN.

        유튜브의 미리 보기(목록에서 마우스를 올리면 재생)나 다른 탭의 영상은 창 제목에 이름이 없다.
        유튜브 뮤직 창이 비어 있거나 다른 곡을 표시 중이면 유튜브 뮤직의 재생이 아니라고 본다.
        다만 유튜브 뮤직의 창 제목 형식이 바뀌어도 비어 보일 수 있으므로, 이번 실행에서
        곡명을 확인한 적이 있거나 유튜브 창이 떠 있을 때만 그렇게 판단한다.
        """
        windows = [_normalize(t) for t in self._window_titles()]
        songs = [_normalize(title) for (_, title, _), service in self._remembered.items()
                 if service == YOUTUBE_MUSIC]
        for window in windows:
            if ("youtube music" in window and not _IDLE_MUSIC_TITLE.fullmatch(window)
                    and not any(song in window for song in songs)):
                return UNKNOWN   # 모르는 곡을 재생 중 — 지금 판별하려는 곡일 수 있음
        if any("youtube" in w and "youtube music" not in w for w in windows):
            return YOUTUBE
        return OTHER if songs else UNKNOWN

    def _remember(self, key: tuple, service: str) -> str:
        """판정을 저장 (오래된 것부터 제거)"""
        self._remembered.pop(key, None)
        self._remembered[key] = service
        if len(self._remembered) > _MAX_REMEMBERED:
            self._remembered.pop(next(iter(self._remembered)))
        return service
