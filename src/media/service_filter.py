"""재생 중인 미디어가 어느 서비스에서 나왔는지 판별하고 허용 여부를 결정한다.

브라우저(PWA 포함)의 재생 정보는 모두 같은 앱 ID로 잡혀 유튜브와 유튜브 뮤직이
구분되지 않는다. 그래서 브라우저 재생은 곡 제목을 창 제목과 대조해 판별한다.
브라우저/서비스의 표시 방식이 바뀌면 이 파일만 고치면 된다.
"""
import ctypes
import functools
import logging
import re
import sys
import time
import unicodedata
from ctypes import wintypes
from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable, Iterable, NamedTuple

log = logging.getLogger(__name__)

YOUTUBE_MUSIC = "youtube_music"
SPOTIFY = "spotify"
APPLE_MUSIC = "apple_music"
FLO = "flo"
YOUTUBE = "youtube"
OTHER = "other"
UNKNOWN = "unknown"   # 유튜브 뮤직인지 확인할 수 없음 (설정 항목 아님)

# 설정 화면에 노출되는 순서
SERVICES = [YOUTUBE_MUSIC, SPOTIFY, APPLE_MUSIC, FLO, YOUTUBE, OTHER]
DEFAULT_ALLOWED = [YOUTUBE_MUSIC, SPOTIFY, APPLE_MUSIC, FLO]

# 앱 ID만으로 알 수 있는 서비스. Edge의 앱 창은 앱 ID에 사이트 주소가 있음 (MSEdge.music.youtube.com_/watch).
# 플로 앱은 com.music-flo.www이고, 바로가기 없이 실행하면 Electron이나 파일의 이름
_APPS = {
    YOUTUBE_MUSIC: re.compile(r"music\.youtube\.com", re.IGNORECASE),
    SPOTIFY: re.compile(r"spotify", re.IGNORECASE),
    APPLE_MUSIC: re.compile(r"applemusic|music\.apple\.com", re.IGNORECASE),
    FLO: re.compile(r"music-flo|(^|[.\\])flo(\.exe)?$", re.IGNORECASE),
    YOUTUBE: re.compile(r"www\.youtube\.com", re.IGNORECASE),
}
# 음악 서비스의 웹 플레이어 — 창 제목(비교용으로 바꾼 것)으로 판별. 제목에 곡명은 나오지 않음.
# 플로의 Windows 앱도 브라우저와 같은 종류의 창이므로, 뒤에 브라우저 이름이 붙은 제목만 인정
_MUSIC_SITES = {
    APPLE_MUSIC: re.compile(r"^\W*apple music - (web player|웹 플레이어|ウェブプレイヤー)| - apple music\b"),
    FLO: re.compile(r"^flo - .*\bflo\b.*\w"),
}

# 브라우저 앱 ID — Firefox는 설치 경로 해시(16자리 16진수)라 값 대신 형태로 판별
_BROWSER_APP_ID = re.compile(
    r"^[0-9A-F]{16}$|firefox|chrome|msedge|whale|brave|opera|vivaldi|TheBrowserCompany|^(dia|arc)(\.exe)?$",
    re.IGNORECASE
)
# 위 창 종류를 쓰는지 알 수 없어, 창을 띄운 프로세스의 앱 ID로 창을 찾는 브라우저 (Dia, Arc)
_PACKAGED_BROWSER = re.compile(r"TheBrowserCompany|^(dia|arc)(\.exe)?$", re.IGNORECASE)
_BROWSER_WINDOW_CLASSES = {"MozillaWindowClass", "Chrome_WidgetWin_1"}

# 곡명 없이 서비스와 브라우저 이름만 남은 유튜브 뮤직 창 제목 (재생하지 않을 때의 모습)
_IDLE_MUSIC_TITLE = re.compile(
    r"(youtube( music)?|mozilla firefox|google chrome|microsoft edge|naver whale|whale|brave|opera|vivaldi|dia|arc"
    r"|[\W\d_])+")

# 곡 전환 직후에는 창 제목이 늦게 바뀌므로 이 시간만큼 기다린 뒤 실패로 판정
_GRACE_SEC = 3.0
# 쉰 시간이 이보다 짧으면 이어진 재생으로 봄. 유튜브가 다음 영상을 자동으로 틀기까지 걸리는 시간보다 길어야 함
_BREAK_SEC = 12.0
# 기억해 둘 판정 개수 상한
_MAX_REMEMBERED = 500
# 한 번에 확인할 창 개수 상한. 찾는 도중에 창 순서가 계속 바뀌어도 끝나게 함
_MAX_WINDOWS = 500


class BrowserWindow(NamedTuple):
    """브라우저 창 하나"""
    title: str
    process: int


@dataclass
class _MusicSession:
    """유튜브 뮤직의 재생 세션과 마지막으로 확인한 곡"""
    session: Any          # 사라지면 None
    key: tuple
    playing: bool
    lost_at: float = 0.0  # 세션이 사라진 시각


class _LastPlayed(NamedTuple):
    """브라우저에서 마지막으로 확인한 재생 (유튜브나 웹 플레이어)"""
    service: str
    key: tuple
    at: float   # 마지막으로 재생 중이던 시각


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
    dll.GetWindowThreadProcessId.argtypes = [wintypes.HWND, wintypes.LPDWORD]
    return dll


@functools.cache
def _kernel32():
    """프로세스의 앱 ID를 읽는 Windows 함수들"""
    dll = ctypes.WinDLL("kernel32")
    dll.OpenProcess.restype = wintypes.HANDLE
    dll.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    dll.CloseHandle.argtypes = [wintypes.HANDLE]
    dll.GetApplicationUserModelId.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(ctypes.c_uint32), wintypes.LPWSTR]
    return dll


def _visible_windows(window_class: str | None) -> list[BrowserWindow]:
    """화면에 있는 창 목록. window_class가 None이면 모든 종류"""
    user32 = _user32()
    windows: list[BrowserWindow] = []
    process = wintypes.DWORD()
    title = ctypes.create_unicode_buffer(1024)
    window = None
    for _ in range(_MAX_WINDOWS):
        window = user32.FindWindowExW(None, window, window_class, None)
        if not window:
            break
        if user32.IsWindowVisible(window):
            user32.GetWindowTextW(window, title, 1024)
            user32.GetWindowThreadProcessId(window, ctypes.byref(process))
            windows.append(BrowserWindow(title.value, process.value))
    return windows


def _process_app_id(process: int) -> str:
    """스토어 형식(MSIX)으로 설치된 앱의 앱 ID. 그 밖의 프로그램이면 빈 문자열"""
    kernel32 = _kernel32()
    handle = kernel32.OpenProcess(0x1000, False, process)   # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        name = ctypes.create_unicode_buffer(256)
        length = ctypes.c_uint32(len(name))
        failed = kernel32.GetApplicationUserModelId(handle, ctypes.byref(length), name)
        return "" if failed else name.value
    finally:
        kernel32.CloseHandle(handle)


def _packaged_windows() -> list[BrowserWindow]:
    """창 종류를 알 수 없는 브라우저(_PACKAGED_BROWSER)의 창 목록"""
    windows = [w for w in _visible_windows(None) if w.title]
    browsers = {process for process in {w.process for w in windows}
                if _PACKAGED_BROWSER.search(_process_app_id(process))}
    return [w for w in windows if w.process in browsers]


def browser_windows(app_id: str = "") -> list[BrowserWindow]:
    """화면에 있는 브라우저 창 목록 (최소화된 창 포함). app_id는 재생 중인 앱"""
    if sys.platform != "win32":
        return []
    # 모든 창을 하나씩 확인하지 않고 브라우저 창만 찾음 (0.5초마다 불리므로 가벼워야 함)
    windows = [w for window_class in _BROWSER_WINDOW_CLASSES for w in _visible_windows(window_class)]
    if _PACKAGED_BROWSER.search(app_id):
        windows += [w for w in _packaged_windows() if w not in windows]
    return windows


def _normalize(text: str) -> str:
    """전각/대소문자/공백 차이를 없앤 비교용 문자열"""
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _music_song(window_title: str) -> str:
    """유튜브 뮤직 창에 표시된 곡명 ("곡명 | YouTube Music — …")"""
    return window_title.partition(" | youtube music")[0]


def service_of_app(app_id: str) -> str | None:
    """앱 ID로 알 수 있는 서비스. 브라우저의 보통 창이나 모르는 앱이면 None"""
    return next((service for service, pattern in _APPS.items() if pattern.search(app_id)), None)


def _music_site(windows: list[BrowserWindow]) -> str | None:
    """창에 보이는 웹 플레이어의 서비스. 곡명으로 확인할 수 없으므로 _site_of로 판단할 것"""
    return next((service for service, pattern in _MUSIC_SITES.items()
                 if any(pattern.search(w.title) for w in windows)), None)


def _youtube_video(window_title: str) -> str:
    """유튜브 창에 표시된 영상 제목 ("(알림 수) 제목 - YouTube — …")"""
    return re.sub(r"^\(\d+\) ", "", window_title.rpartition(" - youtube")[0])


class ServiceFilter:
    """재생 정보 → 서비스 판별 → 허용 목록 적용"""

    def __init__(
        self,
        allowed: Iterable[str] = DEFAULT_ALLOWED,
        windows: Callable[[str], list[BrowserWindow]] = browser_windows,
        clock: Callable[[], float] = time.monotonic,
        is_known_song: Callable[[str, str], bool] = lambda _title, _artist: False,
    ):
        self._allowed = frozenset(allowed)
        self._list_windows = windows
        self._clock = clock
        # 확인된 판정: 일시정지/탭 전환으로 창 제목에서 곡명이 사라져도 유지
        self._remembered: dict[tuple, str] = {}
        # 유튜브 뮤직 창의 프로세스 → 그 프로세스의 재생 세션. 브라우저는 프로세스마다 세션이 하나
        self._music_sessions: dict[int, _MusicSession] = {}
        # 판별되지 않은 곡을 처음 본 시각
        self._unknown_since: dict[tuple, float] = {}
        self._is_known_song = is_known_song   # (제목, 아티스트)의 가사를 전에 저장했는지
        self._paused_music: dict[tuple, bool] = {}   # 멈춘 채로 발견한 곡 → 저장한 곡인지
        self._last_played: dict[str, _LastPlayed] = {}   # 브라우저의 앱 ID → 마지막으로 확인한 재생
        self._has_played = False   # 앱을 켠 뒤 무엇이든 재생된 적이 있는지
        self._logged: set[tuple[str, str]] = set()   # 오류 기록에 남긴 (앱 ID, 서비스)

    def set_allowed(self, allowed: Iterable[str]) -> None:
        """허용 목록 교체 (다른 스레드에서 호출 가능 — 참조 교체만 수행)"""
        self._allowed = frozenset(allowed)

    def forget_session(self, session: Any) -> None:
        """더는 쓰지 않는 세션 객체. 세션 목록을 다시 읽으면 객체가 바뀌므로, 같은 곡을 재생하는 새 객체가 이어받음"""
        for owner in self._music_sessions.values():
            if owner.session is session:
                owner.session, owner.lost_at = None, self._clock()

    def decide(self, app_id: str, title: str, artist: str,
               playing: bool, session: Any = None) -> tuple[Decision, str]:
        """(허용 여부, 서비스) 반환. session은 재생 세션을 구분하는 객체"""
        self._has_played = self._has_played or playing
        if not title:
            return Decision.PENDING, UNKNOWN
        key = (app_id, title, artist)
        last = self._last_played.get(app_id)
        if playing and last and last.key == key:
            self._extend_last(app_id)   # 창이 가려져도 계속 재생 중
        service = self._identify(app_id, title, artist, playing, session)
        if service != UNKNOWN:
            self._log_once(app_id, service)
            allowed = service in self._allowed
            return (Decision.ALLOW if allowed else Decision.BLOCK), service

        # 후보가 전부 허용/차단이면 구분할 필요가 없음
        candidates = {YOUTUBE_MUSIC, YOUTUBE, OTHER, *_MUSIC_SITES}
        if candidates <= self._allowed:
            return Decision.ALLOW, OTHER
        if not candidates & self._allowed:
            return Decision.BLOCK, OTHER

        if not playing:
            # 일시정지 중에는 창 제목에 곡명이 없어 실패로 단정할 수 없음
            self._unknown_since.pop(key, None)
            if YOUTUBE_MUSIC in self._allowed and self._was_playing_music(key):
                return Decision.ALLOW, YOUTUBE_MUSIC
            return Decision.PENDING, UNKNOWN
        now = self._clock()
        if key not in self._unknown_since:
            self._unknown_since = {key: now}
        if now - self._unknown_since[key] < _GRACE_SEC:
            self._extend_last(app_id)   # 창 제목을 기다리는 동안은 쉰 것이 아님
            return Decision.PENDING, UNKNOWN
        service = self._other_than_music(key)
        self._log_once(app_id, service)
        if service != UNKNOWN:
            # 창 제목이 늦게 바뀐 경우에 바로잡을 수 있도록 이 판정은 기억하지 않음
            return (Decision.ALLOW if service in self._allowed else Decision.BLOCK), service
        # 구분 실패 → 가사가 안 나오는 것보다 보여 주는 쪽을 택함. 웹 플레이어는 창 제목에 보였을 때만 인정
        if not self._allowed & {YOUTUBE_MUSIC, YOUTUBE, OTHER}:
            return Decision.BLOCK, OTHER
        return Decision.ALLOW, UNKNOWN

    def _identify(self, app_id: str, title: str, artist: str, playing: bool, session: Any) -> str:
        """서비스 판별. 유튜브 뮤직 여부를 알 수 없으면 UNKNOWN"""
        key = (app_id, title, artist)
        if service := service_of_app(app_id):
            # 다른 창의 재생이 유튜브 뮤직이 아닌지 판단할 때 확인한 곡이 필요함 (_other_than_music)
            return self._remember(key, service) if service == YOUTUBE_MUSIC else service
        song = _normalize(title)
        windows = self._normalized_windows(app_id)
        if not _BROWSER_APP_ID.search(app_id):
            return self._identify_unknown_app(key, song, windows)

        music_windows = [w for w in windows if "youtube music" in w.title]
        youtube_titles = [w.title for w in windows if "youtube" in w.title and w not in music_windows]

        # 1) 창 제목에서 곡명이 확인되면 이전 판정보다 우선
        showing = [w for w in music_windows if _music_song(w.title) == song]
        # 영상 제목이 나오기 전의 "YouTube"처럼 서비스 이름뿐인 제목은 창 제목에 들어 있어도 근거가 되지 않음
        if showing or not _IDLE_MUSIC_TITLE.fullmatch(song) and any(song in w.title for w in music_windows):
            self._trust_session(session, key, playing, showing)
            return self._remember(key, YOUTUBE_MUSIC)
        if song in map(_youtube_video, youtube_titles):
            if playing:
                self._note_played(key, YOUTUBE)
            return self._remember(key, YOUTUBE)
        # 2) 유튜브 뮤직 앱의 재생은 창 제목과 곡명이 달라도 유튜브 뮤직
        remembered = self._remembered.get(key)
        process = self._music_process(session, key, playing, windows)
        if process is not None and (remembered == YOUTUBE_MUSIC or self._shows_only_music(process, windows)):
            self._music_sessions[process].key = key
            return self._remember(key, YOUTUBE_MUSIC)
        # 3) 유튜브 창 제목에 곡명이 들어 있거나 이전에 확인한 재생
        if any(song in title for title in youtube_titles):
            return self._remember(key, YOUTUBE)
        # 4) 다른 음악 사이트. 유튜브 뮤직 창도 있으면 창 제목이 늦게 바뀌는 중일 수 있어 나중에 판단 (_other_than_music)
        # 파이어폭스는 다음 곡을 0.5초쯤 멈춘 상태로 먼저 알리므로, 멈춘 곡도 확인해야 가사가 깜박이지 않음
        if not music_windows and remembered in ((None, OTHER) if playing else (None,)):
            if site := self._site_of(key, windows, playing):
                # 이어진 재생으로 짐작한 것과 멈춘 곡은 기억하지 않아, 재생하면 다시 판단
                return self._remember(key, site) if playing and site == _music_site(windows) else site
        # 유튜브 뮤직에서 들은 곡과 제목, 가수가 같은 영상일 수 있으므로 다른 세션이면 기억을 믿지 않음
        if remembered and (remembered != YOUTUBE_MUSIC or session is None):
            if playing and remembered in _MUSIC_SITES:
                self._note_played(key, remembered)
            return remembered
        # 5) 유튜브 뮤직 창이 아예 없으면 다른 사이트의 재생
        if not music_windows:
            return self._remember(key, OTHER)
        return UNKNOWN

    def _note_played(self, key: tuple, service: str) -> None:
        """재생 중인 곡의 서비스를 확인했음을 기록"""
        self._last_played[key[0]] = _LastPlayed(service, key, self._clock())

    def _extend_last(self, app_id: str) -> None:
        """마지막으로 확인한 재생이 아직 이어지고 있음을 기록. 이미 오래 쉬었으면 그대로 둠"""
        last, now = self._last_played.get(app_id), self._clock()
        if last and now - last.at < _BREAK_SEC:
            self._last_played[app_id] = last._replace(at=now)

    def _site_of(self, key: tuple, windows: list[BrowserWindow], playing: bool = True) -> str | None:
        """창 제목으로 곡을 확인하지 못한 재생의 서비스, 알 수 없으면 None. 멈춘 곡은 재생으로 기록하지 않음.

        웹 플레이어의 창 제목에는 곡명이 없어 그 창의 재생인지 확인할 수 없다. 유튜브를 튼 채 플로 탭으로
        옮기면 가려진 유튜브의 다음 영상이 플로로 보이므로, 확인한 재생에서 쉬지 않고 이어졌으면 창이
        바뀌어도 같은 서비스로 본다. 유튜브 창이 보이면 미리 보기일 수 있어 새 곡을 웹 플레이어로 인정하지 않는다.
        """
        last = self._last_played.get(key[0])
        shows_youtube = any("youtube" in w.title and "youtube music" not in w.title for w in windows)
        is_same_song = last is not None and last.key == key
        service = None
        # 탭을 가려 둔 채 오래 멈췄다가 다시 들어도 그대로. 유튜브로 본 곡은 웹 플레이어 창만 보이면 다시 판단
        if is_same_song and (last.service != YOUTUBE or shows_youtube or not _music_site(windows)):
            service = last.service
        elif last and self._clock() - last.at < _BREAK_SEC and (
                is_same_song or last.service == YOUTUBE or not shows_youtube):
            service = last.service
        elif not shows_youtube:
            service = _music_site(windows)
        if service and playing:
            self._note_played(key, service)
        return service

    def _identify_unknown_app(self, key: tuple, song: str, windows: list[BrowserWindow]) -> str:
        """목록에 없는 앱. 처음 보는 브라우저일 수 있으므로 유튜브 창의 제목이 재생 제목과 같은지만 확인"""
        for window in windows:
            if "youtube music" in window.title:
                if _music_song(window.title) == song:
                    return self._remember(key, YOUTUBE_MUSIC)
            elif _youtube_video(window.title) == song:
                return self._remember(key, YOUTUBE)
        return self._remembered.get(key, OTHER)

    def _log_once(self, app_id: str, service: str) -> None:
        """다른 PC에서 잘못 판별했을 때 원인을 찾을 수 있도록 앱 ID와 결과를 기록 (제목은 남기지 않음).

        일시정지 중이거나 창 제목이 바뀌기를 기다리는 동안은 실패가 아니므로 부르지 않는다.
        """
        if (app_id, service) in self._logged:
            return
        self._logged.add((app_id, service))
        windows = self._normalized_windows(app_id)
        log.info("재생 서비스: %s → %s (브라우저 창 %d개, 유튜브 창 %d개)", app_id, service,
                 len(windows), sum("youtube" in w.title for w in windows))

    def _normalized_windows(self, app_id: str) -> list[BrowserWindow]:
        """브라우저 창 목록 (제목은 비교용으로 바꿈)"""
        return [w._replace(title=_normalize(w.title)) for w in self._list_windows(app_id)]

    def _trust_session(self, session: Any, key: tuple, playing: bool, showing: list[BrowserWindow]) -> None:
        """지금 창 제목에 표시된 곡을 재생하는 세션을 그 유튜브 뮤직의 세션으로 기록"""
        if session is None or not showing:
            return
        owner = self._music_sessions.get(showing[0].process)
        # 유튜브에서 같은 곡을 재생해도 먼저 확인한 세션을 유지. 잘못 골랐으면 유튜브 뮤직의 곡이 바뀔 때 바로잡힘
        if owner is None or owner.session is None or owner.key != key:
            self._music_sessions[showing[0].process] = _MusicSession(session, key, playing)

    def _music_process(self, session: Any, key: tuple, playing: bool, windows: list[BrowserWindow]) -> int | None:
        """유튜브 뮤직의 재생 세션이면 그 창의 프로세스, 아니면 None"""
        if session is None:
            return None
        for process in {w.process for w in windows} & self._music_sessions.keys():
            owner = self._music_sessions[process]
            # 목록을 다시 읽어 객체만 바뀐 세션은 이어받음. 유튜브에서 재생하는 같은 곡과 혼동하지 않도록
            # 직후에만, 유튜브 뮤직 창이 비어 있으면 멈춘 세션만 인정
            is_idle = any("youtube music" in w.title and _IDLE_MUSIC_TITLE.fullmatch(w.title)
                          for w in windows if w.process == process)
            if (owner.session is None and (owner.key, owner.playing) == (key, playing)
                    and not (playing and is_idle) and self._clock() - owner.lost_at < _GRACE_SEC):
                owner.session = session
            if owner.session is session:
                owner.playing = playing
                return process
        return None

    @staticmethod
    def _shows_only_music(process: int, windows: list[BrowserWindow]) -> bool:
        """유튜브 뮤직만 띄운 프로세스(PWA)인지.

        유튜브 뮤직은 재생 중에 곡명의 언어를 바꾸기도 해(kaiju → 怪獣) 창 제목과 잠시 다를 수 있다.
        같은 프로세스에 다른 창이 있으면 그 창의 재생일 수 있어 세션만으로 판단하지 않는다.
        """
        return all("youtube music" in w.title for w in windows if w.process == process)

    def _was_playing_music(self, key: tuple) -> bool:
        """앱을 켜기 전부터 멈춰 있던 재생이 유튜브 뮤직의 것인지.

        멈춘 유튜브 뮤직은 창 제목에 곡명이 없어 확인할 수 없으므로, 전에 가사를 저장한 곡이거나
        유튜브 창이 없으면 유튜브 뮤직으로 본다. 재생하면 창 제목으로 다시 판별하도록 기억하지 않는다.
        """
        if self._has_played:
            return False
        app_id, title, artist = key
        windows = [w.title for w in self._normalized_windows(app_id)]
        if not any("youtube music" in w and _IDLE_MUSIC_TITLE.fullmatch(w) for w in windows):
            return False
        if not any("youtube" in w and "youtube music" not in w for w in windows):
            return True
        if key not in self._paused_music:
            self._paused_music[key] = self._is_known_song(title, artist)
        return self._paused_music[key]

    def _other_than_music(self, key: tuple) -> str:
        """확인되지 않은 재생이 유튜브 뮤직이 아닌 것이 분명하면 그 서비스, 아니면 UNKNOWN.

        유튜브의 미리 보기(목록에서 마우스를 올리면 재생)나 다른 탭의 영상은 창 제목에 이름이 없다.
        유튜브 뮤직 창이 비어 있거나 다른 곡을 표시 중이면 유튜브 뮤직의 재생이 아니라고 본다.
        다만 유튜브 뮤직의 창 제목 형식이 바뀌어도 비어 보일 수 있으므로, 이번 실행에서
        곡명을 확인한 적이 있거나 유튜브 창이 떠 있을 때만 그렇게 판단한다.
        """
        shown = self._normalized_windows(key[0])
        windows = [w.title for w in shown]
        songs = {_normalize(title) for (_, title, _), service in self._remembered.items()
                 if service == YOUTUBE_MUSIC}
        for window in windows:
            if ("youtube music" in window and not _IDLE_MUSIC_TITLE.fullmatch(window)
                    and _music_song(window) not in songs):
                return UNKNOWN   # 모르는 곡을 재생 중 — 지금 판별하려는 곡일 수 있음
        if site := self._site_of(key, shown):
            return site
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
