"""가사 패치 오케스트레이터.

온라인 소스를 동시에 병렬 요청하고, 응답들 중 싱크(LRC) 가사를 1순위로 선택한다.
싱크 가사가 여럿이면 source_priority 순서로, 하나도 없으면 plain 가사를 사용한다.
실패한 검색도 캐시에 저장해 재시도를 줄인다.
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QObject, Signal

from src.media.base import TrackInfo
from src.config import LyricsConfig
from src.lyrics import cache as lyric_cache
from src.lyrics.lrc_parser import LrcLine, parse_lrc
from src.lyrics.matching import TrackMatcher
from src.lyrics.normalizer import (
    normalize_artist, normalize_title, extract_artist_from_title, extract_cover_source,
    split_trailing_paren,
)
from src.lyrics.race import SearchRace, run_in_background
from src.lyrics.sources import lrclib, genius, azlyrics, musixmatch, netease

# 검색 전에 미리 준비할 수 있는 소스
_WARM_UPS = {"netease": netease.warm_up, "lrclib": lrclib.warm_up, "musixmatch": musixmatch.warm_up}
_LAST_RANK = 1000   # 다른 모든 결과보다 뒤에 두는 순위


class LyricsFetcher(QObject):
    """멀티소스 가사 패처 — 결과를 Qt Signal로 전달"""

    lyrics_ready = Signal(str, list, str)   # track_id, [LrcLine], source
    plain_ready = Signal(str, str, str)     # track_id, plain_text, source
    fetch_failed = Signal(str)              # track_id

    def __init__(self, cfg: LyricsConfig, parent=None):
        super().__init__(parent)
        self._cfg = cfg
        self._executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="lyrics")
        self.prepare_next()

    def prepare_next(self) -> None:
        """다음 검색이 바로 시작되도록 라이브러리와 서버 연결을 미리 준비.

        서버가 몇 분 안에 연결을 끊으므로 곡이 끝날 무렵 다시 호출한다.
        """
        for source, warm_up in _WARM_UPS.items():
            if source in self._cfg.source_priority:
                run_in_background(warm_up)

    def fetch_async(self, track: TrackInfo) -> None:
        """가사를 백그라운드 스레드에서 비동기로 패치"""
        future = self._executor.submit(self._fetch_blocking, track)
        future.add_done_callback(lambda f: self._on_done(track.track_id(), f))

    def shutdown(self):
        self._executor.shutdown(wait=False)

    # ------------------------------------------------------------------

    def _fetch_blocking(self, track: TrackInfo) -> tuple:
        """캐시 → 로컬 → 온라인 순서로 시도"""
        track_id = track.track_id()
        artist = normalize_artist(track.artist)
        title = normalize_title(track.title)

        # 캐시 히트 (실패 캐시는 TTL 만료 시 None 반환해 재시도)
        cached = lyric_cache.get(track_id)
        if cached:
            if cached["source"] == "none":
                return track_id, None, None, "none"
            return track_id, cached.get("lrc_text"), cached.get("plain_text"), cached["source"]

        # 로컬 LRC 파일 탐색
        if self._cfg.use_local_folder and self._cfg.local_folder:
            result = self._try_local(artist, title)
            if result:
                lrc_text, plain_text = result
                lyric_cache.put(track_id, "local", lrc_text, plain_text)
                return track_id, lrc_text, plain_text, "local"

        found = self.search_online(artist, title, track)
        if found:
            source, result = found
            lrc_text, plain_text = result.get("lrc_text"), result.get("plain_text")
            lyric_cache.put(track_id, source, lrc_text, plain_text)
            return track_id, lrc_text, plain_text, source

        # 실패 결과도 캐시에 저장 (10분 TTL 후 재시도 허용)
        lyric_cache.put(track_id, "none", None, None)
        return track_id, None, None, "none"

    def search_online(self, artist: str, title: str, track: TrackInfo,
                      fallbacks: bool = True) -> Optional[tuple[str, dict]]:
        """온라인 소스를 동시에 검색해 (소스, 결과) 반환. 없으면 None.

        순위: 설정한 소스 순서 → 제목 속 정보로 재검색 → azlyrics. 싱크 가사를 우선하고,
        얼마나 기다릴지는 SearchRace가 정한다. fallbacks=False면 주어진 검색어로만 찾는다.
        """
        matcher = TrackMatcher(track)
        lrclib_search = lrclib.LrclibSearch(matcher)
        # 새 소스는 여기에 한 줄만 추가하면 병렬 검색과 선택 규칙이 자동 적용됨
        searches = {
            "lrclib": lambda: lrclib_search.fetch(artist, title, track.album, track.duration),
            "musixmatch": lambda: musixmatch.fetch(artist, title, matcher),
            "netease": lambda: netease.fetch(artist, title, matcher),
            "genius": lambda: genius.fetch(artist, title, self._cfg.genius_api_key, matcher),
        }
        priority = self._cfg.source_priority
        sources = [s for s in priority
                   if s in searches and (s != "genius" or self._cfg.genius_api_key)]

        race = SearchRace()
        for rank, source in enumerate(sources):
            race.start(source, source, rank, searches[source])

        retry_after = ["lrclib"] if "lrclib" in sources else sources
        is_cover = extract_cover_source(track.title) is not None
        retried = tried_azlyrics = not fallbacks
        while True:
            # lrclib에 없으면 다른 소스를 기다리지 않고 바로 재검색.
            # 커버곡은 싱크 없는 가사만 찾았을 때도 원곡의 싱크 가사를 확인
            if (not retried and not race.is_pending(*retry_after) and not race.found_any("lrc_text")
                    and (is_cover or not race.found_any("plain_text"))):
                retried = True
                for i, search in enumerate(self._fallback_searches(track, artist, title, lrclib_search)):
                    race.start(("fallback", i), "lrclib", len(sources) + i, search)
            # azlyrics는 다른 소스가 모두 실패했을 때만 요청
            if (not tried_azlyrics and "azlyrics" in priority and not race.is_pending(*sources)
                    and not race.found_any("lrc_text") and not race.found_any("plain_text")):
                tried_azlyrics = True
                race.start("azlyrics", "azlyrics", _LAST_RANK, lambda: azlyrics.fetch(artist, title))

            choice = race.choice()
            if choice or not race.wait():
                return choice

    @staticmethod
    def _fallback_searches(track: TrackInfo, artist: str, title: str,
                           search: lrclib.LrclibSearch) -> list[Callable[[], Optional[dict]]]:
        """제목에 적힌 원곡·별칭 정보로 lrclib을 다시 찾는 방법들 (정확한 순서)"""
        cover_src = extract_cover_source(track.title)  # 원본 제목(노이즈 포함)에 적용
        embedded = extract_artist_from_title(title)
        alias_artist_pair = split_trailing_paren(track.artist)  # 원본 아티스트(노이즈 포함)에 적용
        alias_title_pair = split_trailing_paren(track.title)    # 원본 제목(노이즈 포함)에 적용

        def _by_original():
            # 커버곡 제목에 박힌 원곡 정보로 재검색 (버추얼 유튜버 커버 등)
            #   예: "무희 (vaundy) / 아오쿠모 린 cover" → 아티스트=vaundy, 곡명=무희
            # 아티스트가 한글 음차라 불일치할 때는 곡명만으로 검색
            return (search.fetch(normalize_artist(cover_src[0]), cover_src[1], "", track.duration)
                    or search.search_by_title(cover_src[1]))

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
        if cover_src:
            searches.append(_by_original)
        if embedded:
            searches.append(_by_embedded_artist)
        if alias_artist_pair or alias_title_pair:
            searches.append(_by_alias)
        searches.append(lambda: search.search_by_title(title))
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
                text = path.read_text(encoding="utf-8", errors="ignore")
                if path.suffix == ".lrc":
                    return text, None
                return None, text
        return None

    def _on_done(self, track_id: str, future):
        """스레드 풀 콜백 — Qt Signal 발행 (크로스스레드 안전). 어떤 경우든 결과를 알림"""
        try:
            _, lrc_text, plain_text, source = future.result()
            lines = parse_lrc(lrc_text) if lrc_text else []
        except Exception:
            # 예상하지 못한 오류 — "검색 중"에 머물지 않도록 실패로 알림
            self.fetch_failed.emit(track_id)
            return

        if lines:
            self.lyrics_ready.emit(track_id, lines, source)
        elif plain_text:
            self.plain_ready.emit(track_id, plain_text, source)
        else:
            self.fetch_failed.emit(track_id)
