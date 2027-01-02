"""가사 패치 오케스트레이터.

온라인 소스를 동시에 병렬 요청하고, 응답들 중 싱크(LRC) 가사를 1순위로 선택한다.
싱크 가사가 여럿이면 source_priority 순서로, 하나도 없으면 plain 가사를 사용한다.
가사가 없는 곡도 캐시에 저장해 재시도를 줄인다. 서버가 답하지 못한 검색은 저장하지 않는다.
"""
import codecs
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QObject, Signal

from src.media.base import TrackInfo
from src.config import LyricsConfig
from src.log import describe
from src.lyrics import cache as lyric_cache
from src.lyrics.availability import SourceUnavailable, first_found
from src.lyrics.language import detect_lyrics_lang
from src.lyrics.language_version import without_mark
from src.lyrics.lrc_parser import LrcLine, parse_lrc, sync_quality, without_tags
from src.lyrics.matching import GuessMatcher, TrackMatcher, romanize_hangul, same_lyrics
from src.lyrics.normalizer import (
    compare_key, compose, is_cover, normalize_artist, normalize_title, extract_artist_from_title, extract_cover_source,
    split_trailing_paren,
)
from src.lyrics.race import SearchRace, run_in_background
from src.lyrics.romaji import is_japanese_version, is_romaji
from src.lyrics.sources import lrclib, netease

log = logging.getLogger(__name__)

# 검색 전에 미리 준비할 수 있는 소스
_WARM_UPS = {"netease": netease.warm_up, "lrclib": lrclib.warm_up}
_RECHECK_SEC = 7 * 24 * 3600   # 저장된 곡에서 더 나은 가사를 찾지 못했을 때 다시 찾아보는 간격
_DURATION_WAIT_SEC = 10        # 저장된 가사를 다시 확인할 때 곡 길이를 기다리는 시간
_RECHECK_DELAY = 5.0   # 저장된 가사를 다시 확인하기 전에, 넘기지 않고 듣는지 지켜보는 시간 (초)
_SKIP_SEC = 3.0        # 이보다 빨리 곡이 바뀌면 넘기는 중으로 봄
_SKIP_WAIT_SEC = 0.5   # 이어서 넘길 때마다 검색을 미루는 시간에 더함. 계속 넘기는 동안 서버에 요청이 몰려 거절당하지 않게 함
_MAX_SKIP_WAIT_SEC = 1.5
_COPY_DELAY = 1.0   # 싱크 없는 가사를 찾았을 때, 같은 가사의 싱크 등록본을 찾기 전에 다른 소스를 기다리는 시간 (초)

# 재검색 결과
CHANGED = "changed"       # 새 가사로 바꿈
SAME = "same"             # 저장된 가사와 같음
NOT_FOUND = "not_found"   # 찾지 못해 저장된 가사를 그대로 둠
UNAVAILABLE = "unavailable"   # 서버가 답하지 못함
SAVE_FAILED = "save_failed"   # 저장 파일을 쓰지 못해 저장된 가사를 그대로 둠


def _is_settled(result: dict) -> bool:
    """다시 확인하지 않아도 되는 결과인지. 답하지 못한 서버가 있었으면 가수까지 확인한 싱크 가사만 인정"""
    return not result.get("interrupted") or bool(result.get("lrc_text") and result.get("verified", True))


def read_text(path: Path) -> str:
    """가사 파일을 읽음. UTF-8이 아니면 옛 Windows 프로그램이 쓰던 한글 형식(CP949)으로 봄"""
    data = path.read_bytes()
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):   # 메모장의 "유니코드"
        return data.decode("utf-16", errors="replace")
    for encoding in ("utf-8-sig", "cp949"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="ignore")   # 몇 글자만 깨진 파일


class LyricsFetcher(QObject):
    """멀티소스 가사 패처 — 결과를 Qt Signal로 전달"""

    lyrics_ready = Signal(str, list, str)   # track_id, [LrcLine], source
    plain_ready = Signal(str, str, str)     # track_id, plain_text, source
    fetch_failed = Signal(str)              # track_id
    fetch_interrupted = Signal(str, float)  # track_id, 다시 찾기 전에 기다릴 시간(초). 서버가 답하지 못해 가사가 있는지 알 수 없음
    refetched = Signal(str, str)            # track_id, 재검색 결과. 찾은 가사는 위 신호로 이어서 전달

    def __init__(self, cfg: LyricsConfig, parent=None):
        super().__init__(parent)
        self._cfg = cfg
        self._executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="lyrics")
        self._latest: Optional[TrackInfo] = None   # 마지막으로 검색을 요청한 곡
        self._changed_at = float("-inf")           # 그 곡으로 바뀐 시각
        self._skips = 0                            # 이어서 빨리 넘긴 횟수
        self.prepare_next()

    def prepare_next(self) -> None:
        """다음 검색이 바로 시작되도록 라이브러리와 서버 연결을 미리 준비.

        서버가 몇 분 안에 연결을 끊으므로 곡이 끝날 무렵 다시 호출한다.
        """
        for source, warm_up in _WARM_UPS.items():
            if source in self._cfg.source_priority:
                run_in_background(warm_up)

    def fetch_async(self, track: TrackInfo) -> None:
        """재생 중인 곡의 가사를 백그라운드 스레드에서 비동기로 패치. 빨리 넘긴 곡은 검색하지 않음"""
        if track is not self._latest:
            now = time.monotonic()
            self._skips = self._skips + 1 if now - self._changed_at < _SKIP_SEC else 0
            self._latest, self._changed_at = track, now
        wait = min(self._skips * _SKIP_WAIT_SEC, _MAX_SKIP_WAIT_SEC)
        future = self._executor.submit(self._fetch_blocking, track, lambda: self._is_staying(track, wait))
        future.add_done_callback(lambda f: self._on_done(track.track_id(), f))
        future.add_done_callback(lambda _: self._recheck_async(track))

    def _is_staying(self, track: TrackInfo, seconds: float) -> bool:
        """seconds 동안 지켜보고, 아직 이 곡을 듣고 있는지 반환. 그사이 다음 곡으로 넘어가면 바로 끝남"""
        deadline = time.monotonic() + seconds
        while track is self._latest and time.monotonic() < deadline:
            time.sleep(0.05)
        return track is self._latest

    def _recheck_async(self, track: TrackInfo) -> None:
        """저장된 가사를 보여 준 뒤, 더 나은 가사로 바꿔야 하는지 확인"""
        run_in_background(lambda: self._is_staying(track, _RECHECK_DELAY) and self._recheck(track))

    def _recheck(self, track: TrackInfo) -> None:
        """다시 확인할 때가 된 곡을 검색해, 싱크 가사를 찾았을 때만 바꿈.

        싱크 없는 가사: 싱크 가사가 올라왔는지 가끔 확인.
        이전 판정 규칙으로 저장했거나 서버가 거절할 때 찾은 싱크 가사: 다른 노래의 가사였을 때만 바꾸고, 맞으면 다시 확인하지 않음.
        로마자로 적은 일본어 가사: 같은 노래의 일본어 가사가 올라왔는지 가끔 확인.
        """
        track_id = track.track_id()
        before = lyric_cache.get(track_id)
        # 사용자가 정한 가사(직접 선택, 로컬 파일)는 바꾸지 않음
        if not before or before["chosen"] or before["source"] in ("local", "none"):
            return
        old_lrc = before["lrc_text"]
        old = [line.text for line in parse_lrc(old_lrc or "")]
        may_be_wrong = lyric_cache.is_review_due(track_id, _RECHECK_SEC)
        if old_lrc:
            if not may_be_wrong and not (is_romaji(old) and lyric_cache.is_recheck_due(track_id, _RECHECK_SEC)):
                return
            # 길이를 모르면 동명이곡을 잘못 고를 수 있어 확인하지 않음
            if not self._wait_for_duration(track):
                return
        elif not before["plain_text"] or not (may_be_wrong or lyric_cache.is_recheck_due(track_id, _RECHECK_SEC)):
            return
        try:
            found = self.search_online(normalize_artist(track.artist), normalize_title(track.title), track)
        except SourceUnavailable:
            return   # 확인하지 못했으므로 다음에 재생할 때 다시 시도
        is_verified = not found or found[1].get("verified", True)
        is_settled = not found or _is_settled(found[1])
        if is_settled:   # 아니면 다음에 재생할 때 다시 시도
            lyric_cache.mark_checked(track_id)
        lrc_text = found[1].get("lrc_text") if found else None
        if not lrc_text or not sync_quality(lrc_text) or lyric_cache.get(track_id) != before:
            return   # 찾지 못했거나, 검색하는 사이 가사가 바뀜
        new = [line.text for line in parse_lrc(lrc_text)]
        # 제목에 적힌 언어의 가사가 아니면(KR Version에 일본어 가사) 비교하지 않고 바꿈
        in_right_language = TrackMatcher(track).in_right_language(old)
        if old_lrc and in_right_language and not is_japanese_version(new, old):
            if same_lyrics(old, new) or is_japanese_version(old, new):
                lyric_cache.mark_reviewed(track_id)   # 번역과 오프셋을 유지하도록 저장된 가사를 그대로 둠
                return
            if not may_be_wrong:
                return   # 이미 이 곡의 가사로 확인했으므로 다른 가사로 바꾸지 않음
            if detect_lyrics_lang(new) == "en" and (detect_lyrics_lang(old) != "en" or is_romaji(old) != is_romaji(new)):
                return   # 같은 가사를 로마자로 적거나 번역한 것일 수 있어 비교할 수 없음
        saved = old or (before["plain_text"] or "").splitlines()
        if not (is_verified or same_lyrics(saved, new) or is_japanese_version(new, saved)):
            return   # 제목만 같은 다른 노래일 수 있어, 맞을지도 모르는 저장된 가사를 지킴
        source = found[0]
        try:
            lyric_cache.replace(track_id, source, lrc_text, found[1].get("plain_text"), settled=is_settled)
        except lyric_cache.ERRORS as e:
            log.warning("다시 확인한 가사를 저장하지 못함: %s", describe(e))
            return   # 다음에 재생할 때 다시 시도
        self.refetched.emit(track_id, CHANGED)
        self.announce(track_id, source, lrc_text, None)

    @staticmethod
    def _wait_for_duration(track: TrackInfo) -> bool:
        """재생이 시작된 뒤 채워지는 곡 길이를 기다림. 끝내 모르면 False"""
        deadline = time.monotonic() + _DURATION_WAIT_SEC
        while track.duration <= 0 and time.monotonic() < deadline:
            time.sleep(0.2)
        return track.duration > 0

    def refetch_async(self, track: TrackInfo) -> None:
        """저장된 가사를 두고 다시 검색. 새 가사를 찾았을 때만 바꿈"""
        future = self._executor.submit(self._refetch_blocking, track)
        future.add_done_callback(lambda f: self._on_refetched(track.track_id(), f))

    def shutdown(self):
        self._executor.shutdown(wait=False)

    # ------------------------------------------------------------------

    def _fetch_blocking(self, track: TrackInfo,
                        may_search: Callable[[], bool] = lambda: True) -> Optional[tuple]:
        """캐시 → 로컬 → 온라인 순서로 시도. 저장된 가사가 없고 이미 넘긴 곡이면 None"""
        track_id = track.track_id()

        # 캐시 히트 (실패 캐시는 TTL 만료 시 None 반환해 재시도)
        saved, is_readable = self._read_saved(track_id)
        if saved:
            return track_id, saved["lrc_text"], saved["plain_text"], saved["source"]

        if not may_search():
            return None

        # 가사가 없다는 결과도 캐시에 저장 (10분 TTL 후 재시도 허용). 서버가 답하지 못하면 예외로 끝나 저장하지 않음
        source, result = self._search(track) or ("none", {})
        lrc_text, plain_text = result.get("lrc_text"), result.get("plain_text")
        if not is_readable:   # 잠겨 있던 파일이 풀렸으면, 이미 저장된 가사를 덮지 않고 그대로 사용
            saved, is_readable = self._read_saved(track_id)
        if not is_readable:
            if source != "none":
                lyric_cache.tell_save_failure()
        elif not saved or saved["source"] == "none":
            self._save(track_id, source, result)
            # 검색하는 사이 사용자가 가사를 직접 골랐으면 그 가사를 사용
            saved = lyric_cache.get(track_id)
            if saved and not saved["chosen"]:
                saved = None
        if saved:
            source, lrc_text, plain_text = saved["source"], saved["lrc_text"], saved["plain_text"]
        return track_id, lrc_text, plain_text, source

    @staticmethod
    def _read_saved(track_id: str) -> tuple[Optional[dict], bool]:
        """(저장된 가사, 저장 파일을 읽었는지). 읽지 못했을 때 저장하면, 있던 가사를 덮을 수 있음"""
        try:
            saved = lyric_cache.read(track_id)
            if saved and saved["source"] == "local" and not saved["plain_text"] and not sync_quality(saved["lrc_text"] or ""):
                saved = None   # 0.2.1까지는 시각이 없는 .lrc를 그대로 저장해 계속 실패로 나왔음
            return saved, True
        except lyric_cache.ERRORS as e:
            log.warning("저장된 가사를 읽지 못함: %s", describe(e))
            return None, False

    @staticmethod
    def _save(track_id: str, source: str, result: dict):
        """자동 검색의 결과를 저장. source가 "none"이면 찾지 못한 것"""
        if source == "none":
            lyric_cache.put_not_found(track_id)
        else:
            lyric_cache.put(track_id, source, result.get("lrc_text"), result.get("plain_text"),
                            settled=_is_settled(result))

    def _refetch_blocking(self, track: TrackInfo) -> tuple[str, Optional[tuple]]:
        """다시 검색해 저장된 가사를 바꿈. (재검색 결과, 찾은 가사) 반환"""
        track_id = track.track_id()
        before, _ = self._read_saved(track_id)
        try:
            found = self._search(track)
        except SourceUnavailable:
            return UNAVAILABLE, None
        source, result = found or ("none", {})
        lrc_text, plain_text = result.get("lrc_text"), result.get("plain_text")
        if not (sync_quality(lrc_text or "") or (plain_text or "").strip()):
            found = None   # 읽을 수 없는 가사로 바꾸지 않음
        now, is_readable = self._read_saved(track_id)
        if not is_readable:
            return SAVE_FAILED if found else NOT_FOUND, None
        if now and now["chosen"] and now != before:
            return SAME, None   # 검색하는 사이 사용자가 직접 고른 가사를 유지
        if not found:
            if now is None:
                lyric_cache.put_not_found(track_id)
            return NOT_FOUND, None
        is_settled = _is_settled(result)
        if not is_settled and now and now["source"] != "none":
            return UNAVAILABLE, None   # 답하지 못한 서버가 있어, 맞을지도 모르는 저장된 가사를 지킴
        if now is None or now["source"] == "none":   # 처음 찾은 가사는 저장하지 못해도 보여 줌
            self._save(track_id, source, result)
            return CHANGED, (source, lrc_text, plain_text)
        try:
            changed = lyric_cache.replace(track_id, source, lrc_text, plain_text, settled=is_settled)
        except lyric_cache.ERRORS as e:
            log.warning("다시 찾은 가사를 저장하지 못함: %s", describe(e))
            return SAVE_FAILED, None   # 저장된 번역이나 싱크와 어긋나지 않게 바꾸지 않음
        return CHANGED if changed else SAME, (source, lrc_text, plain_text)

    def _search(self, track: TrackInfo) -> Optional[tuple[str, dict]]:
        """로컬 폴더 → 온라인 순서로 검색. (소스, 결과) 또는 None"""
        artist = normalize_artist(track.artist)
        title = normalize_title(track.title)
        if self._cfg.use_local_folder and self._cfg.local_folder:
            local = self._try_local(artist, title)
            if local:
                return "local", {"lrc_text": local[0], "plain_text": local[1]}
        return self.search_online(artist, title, track)

    def search_online(self, artist: str, title: str, track: TrackInfo,
                      fallbacks: bool = True) -> Optional[tuple[str, dict]]:
        """온라인 소스를 동시에 검색해 (소스, 결과) 반환. 없으면 None.

        찾지 못했는데 답하지 못한 서버가 있으면 SourceUnavailable.
        순위: 설정한 소스 순서 → 싱크 없는 가사와 가사가 같은 등록본 → 제목 속 정보로 재검색. 싱크 가사를 우선하고,
        얼마나 기다릴지는 SearchRace가 정한다. fallbacks=False면 주어진 검색어로만 찾는다.
        """
        matcher = TrackMatcher(track)
        lrclib_search = lrclib.LrclibSearch(matcher)
        # 새 소스는 여기에 한 줄만 추가하면 병렬 검색과 선택 규칙이 자동 적용됨
        searches = {
            "lrclib": lambda: lrclib_search.fetch(artist, title, track.album, track.duration),
            "netease": lambda: netease.fetch(artist, title, matcher),
        }
        sources = [s for s in self._cfg.source_priority if s in searches]

        race = SearchRace(track)
        for rank, source in enumerate(sources):
            race.start(source, source, rank, searches[source])
        # 설정한 소스 다음 순위는 가사가 같은 싱크 등록본, 그다음이 제목 속 정보로 재검색한 결과
        copy_rank, next_rank = len(sources), len(sources) + 1
        singer = self._roman_singer(track, artist)
        if singer and fallbacks:
            by_singer = {"lrclib": lambda: lrclib_search.search_guess(singer, title, False, matcher),
                         "netease": lambda: netease.fetch(singer, title, matcher)}
            for rank, source in enumerate(sources):
                if source in by_singer:
                    race.start(("singer", source), source, next_rank + rank, by_singer[source])

        retry_after = ["lrclib"] if "lrclib" in sources else sources
        is_cover = extract_cover_source(track.title) is not None
        retried = copy_asked = not fallbacks
        while True:
            # lrclib에 없으면 다른 소스를 기다리지 않고 바로 재검색.
            # 커버곡은 싱크 없는 가사만 찾았을 때도 원곡의 싱크 가사를 확인
            if (not retried and not race.is_pending(*retry_after) and not race.found_any("lrc_text")
                    and (is_cover or not race.found_any("plain_text"))):
                retried = True
                again = [("lrclib", s) for s in self._fallback_searches(track, artist, title, lrclib_search)]
                again += self._guess_searches(track, artist, title, lrclib_search, "netease" in sources)
                for i, (source, search) in enumerate(again):
                    race.start(("fallback", i), source, next_rank + i, search)

            # 다른 소스에 싱크 가사가 있으면 필요 없으므로 잠시 기다려 봄
            if (not copy_asked and lrclib_search.has_unsynced and not race.has_synced
                    and (race.age >= _COPY_DELAY or not race.is_pending(*sources))):
                copy_asked = True
                race.start("copy", "lrclib", copy_rank,
                           lambda: lrclib_search.search_synced_copy(lambda: race.is_over), is_extra=True)

            choice = race.choice()
            if choice:
                source, result = choice
                # 답하지 못한 서버가 있었으면 더 나은 가사를 놓쳤을 수 있음을 함께 알림
                return source, {**result, "interrupted": True} if race.interrupted else result
            if not race.wait():
                if race.interrupted:
                    raise SourceUnavailable(race.retry_after)
                return None

    @staticmethod
    def _roman_singer(track: TrackInfo, artist: str) -> str:
        """한글로 적힌 외국 가수로 보이면 로마자 표기 (아도 → ado), 아니면 빈 문자열.

        서버는 한글 이름으로 외국 가수를 찾지 못해 제목만 같은 노래를 돌려준다.
        """
        if is_cover(track.title) or re.search(r"[가-힣]", compose(track.title)) or not re.fullmatch(r"[가-힣\s]+", artist):
            return ""
        return romanize_hangul(artist)

    @staticmethod
    def _fallback_searches(track: TrackInfo, artist: str, title: str,
                           search: lrclib.LrclibSearch) -> list[Callable[[], Optional[dict]]]:
        """제목에 적힌 원곡·별칭 정보로 lrclib을 다시 찾는 방법들 (정확한 순서)"""
        cover_src = extract_cover_source(track.title)  # 원본 제목(노이즈 포함)에 적용
        embedded = extract_artist_from_title(title)
        alias_artist_pair = split_trailing_paren(track.artist)  # 원본 아티스트(노이즈 포함)에 적용
        alias_title_pair = split_trailing_paren(without_mark(track.title))   # "(KR Version)"은 별칭이 아님

        def _by_original():
            # 커버곡 제목에 박힌 원곡 정보로 재검색 (버추얼 유튜버 커버 등)
            #   예: "무희 (vaundy) / 아오쿠모 린 cover" → 아티스트=vaundy, 곡명=무희
            # 아티스트가 한글 음차라 불일치할 때는 곡명만으로 검색
            return first_found(
                lambda: search.fetch(normalize_artist(cover_src[0]), cover_src[1], "", track.duration),
                lambda: search.search_by_title(cover_src[1]))

        def _by_embedded_artist():
            # 제목이 "아티스트 - 곡명" 형식 (YouTube 채널명이 artist로 잡히는 경우)
            return search.fetch(normalize_artist(embedded[0]), embedded[1], "", track.duration)

        def _by_alias():
            # 병기된 로마자·한글 별칭으로 재검색 (소스가 별칭 표기로 등록된 경우)
            #   예: "진주 (jinju)" / "난 괜찮아 (i will survive)" → jinju / i will survive
            # 병기 표기가 있는 쪽만 별칭으로 바꾸고, 없는 쪽은 기존 정규화값을 그대로 쓴다.
            alias_artist = normalize_artist(alias_artist_pair[1]) if alias_artist_pair else artist
            alias_title = normalize_title(alias_title_pair[1]) if alias_title_pair else title
            return search.fetch(alias_artist, alias_title, "", track.duration)

        searches = []
        unmarked = without_mark(title)
        if unmarked != title:
            # 버전 표시를 다르게 적었거나(Korean ver.) 적지 않은 등록본. 가사의 언어로 구분함
            searches.append(lambda: search.fetch(artist, unmarked, "", track.duration))
        if cover_src:
            searches.append(_by_original)
        if embedded:
            searches.append(_by_embedded_artist)
        if alias_artist_pair or alias_title_pair:
            searches.append(_by_alias)
        searches.append(lambda: search.search_by_title(title))
        return searches

    @staticmethod
    def _guess_searches(track: TrackInfo, artist: str, title: str, search: lrclib.LrclibSearch,
                        use_netease: bool) -> list[tuple[str, Callable[[], Optional[dict]]]]:
        """영상 제목에서 추정한 곡명으로 다시 찾는 방법들 (소스, 검색)

        예: "이세계아이돌(isegye idol) 'nameless' official performance mv" → nameless
        """
        matcher = GuessMatcher(track)
        searches = []
        asked = {frozenset((compare_key(artist), compare_key(title)))}
        for guess in matcher.guesses:
            singer = guess.artist or artist
            query = frozenset((compare_key(singer), compare_key(guess.title)))
            if not guess.artist and query in asked:
                continue   # 제목에 덧붙은 말이 없어 첫 검색과 같음
            searches.append(("lrclib", lambda g=guess, s=singer: first_found(
                lambda: search.search_guess(s, g.title, g.is_title, matcher),
                lambda: search.search_only_song(g.title, matcher))))
            # NetEase는 가수와 제목을 구분하지 않으므로 순서만 다른 검색은 생략
            if use_netease and query not in asked:
                searches.append(("netease", lambda g=guess, s=singer: netease.fetch(s, g.title, matcher)))
            asked.add(query)
        return searches

    def _try_local(self, artist: str, title: str) -> Optional[tuple]:
        """로컬 폴더에서 LRC/txt 파일 탐색"""
        folder = Path(self._cfg.local_folder)
        if not folder.exists():
            return None
        # "<title>.lrc", "<artist> - <title>.lrc" 패턴 시도
        candidates = [
            folder / f"{title}.lrc",
            folder / f"{artist} - {title}.lrc",
            folder / f"{title}.txt",
        ]
        for path in candidates:
            if path.exists():
                text = read_text(path)
                if path.suffix == ".lrc":
                    if sync_quality(text):
                        return text, None
                    text = without_tags(text)
                if text.strip():   # 비어 있으면 다음 파일이나 온라인에서 찾음
                    return None, text
        return None

    def _on_done(self, track_id: str, future):
        """스레드 풀 콜백 — Qt Signal 발행 (크로스스레드 안전). 어떤 경우든 결과를 알림"""
        try:
            found = future.result()
            if found is None:
                return   # 이미 넘긴 곡
            _, lrc_text, plain_text, source = found
        except SourceUnavailable as e:
            self.fetch_interrupted.emit(track_id, e.retry_after)
            return
        except Exception:
            log.exception("가사 검색 오류")
            # 예상하지 못한 오류 — "검색 중"에 머물지 않도록 실패로 알림
            self.fetch_failed.emit(track_id)
            return
        self.announce(track_id, source, lrc_text, plain_text)

    def _on_refetched(self, track_id: str, future):
        """재검색이 끝났음을 알리고, 찾은 가사가 있으면 이어서 전달"""
        try:
            outcome, found = future.result()
        except Exception:
            log.exception("재검색 오류")
            outcome, found = NOT_FOUND, None
        self.refetched.emit(track_id, outcome)
        if found:
            self.announce(track_id, *found)

    def announce(self, track_id: str, source: str,
                 lrc_text: Optional[str], plain_text: Optional[str]) -> None:
        """가사를 형식에 맞는 신호로 전달. 읽을 수 있는 가사가 없으면 실패로 알림"""
        lines = parse_lrc(lrc_text) if lrc_text else []
        if lines:
            self.lyrics_ready.emit(track_id, lines, source)
        elif plain_text:
            self.plain_ready.emit(track_id, plain_text, source)
        else:
            self.fetch_failed.emit(track_id)
