"""가사 패치 오케스트레이터.

온라인 소스를 동시에 병렬 요청하고, 응답들 중 싱크(LRC) 가사를 1순위로 선택한다.
싱크 가사가 여럿이면 source_priority 순서로, 하나도 없으면 plain 가사를 사용한다.
실패한 검색도 캐시에 저장해 재시도를 줄인다.
"""
import queue
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional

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
from src.lyrics.sources import lrclib, genius, azlyrics, musixmatch, netease


class LyricsFetcher(QObject):
    """멀티소스 가사 패처 — 결과를 Qt Signal로 전달"""

    lyrics_ready = Signal(str, list, str)   # track_id, [LrcLine], source
    plain_ready = Signal(str, str, str)     # track_id, plain_text, source
    fetch_failed = Signal(str)              # track_id

    def __init__(self, cfg: LyricsConfig, parent=None):
        super().__init__(parent)
        self._cfg = cfg
        self._executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="lyrics")

    def fetch_async(self, track: TrackInfo) -> None:
        """가사를 백그라운드 스레드에서 비동기로 패치"""
        future = self._executor.submit(self._fetch_blocking, track)
        future.add_done_callback(self._on_done)

    def shutdown(self):
        self._executor.shutdown(wait=False)

    # ------------------------------------------------------------------

    def _fetch_blocking(self, track: TrackInfo) -> tuple:
        """캐시 → 로컬 → 온라인 병렬(싱크 조기 반환) → azlyrics → 커버곡 폴백 순서로 시도"""
        track_id = track.track_id()
        artist = normalize_artist(track.artist)
        title = normalize_title(track.title)
        matcher = TrackMatcher(track)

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

        priority = self._cfg.source_priority

        def _prio(src):
            # source_priority 인덱스 (작을수록 우선, 목록에 없으면 맨 뒤)
            return priority.index(src) if src in priority else len(priority)

        # 온라인 소스 병렬 요청 (genius는 API 키가 있을 때만)
        active = [
            s for s in ("lrclib", "musixmatch", "netease", "genius")
            if s in priority and (s != "genius" or bool(self._cfg.genius_api_key))
        ]
        # 도착 순으로 평가 — 싱크 가사가 우선순위상 확정되면 즉시 반환(나머지 안 기다림)
        synced_choice, results = self._fetch_online(artist, title, track, active, _prio)
        if synced_choice:
            src, r = synced_choice
            lyric_cache.put(track_id, src, r["lrc_text"], r.get("plain_text"))
            return track_id, r["lrc_text"], r.get("plain_text"), src

        # 싱크 가사가 없으면, 도착한 결과 중 plain 보유분을 source_priority 상위로 선택
        plain_cands = [(s, r) for s, r in results.items() if r and r.get("plain_text")]
        if plain_cands:
            # 커버곡은 원곡 쪽에 싱크 가사가 있을 수 있어 한 번 더 확인
            if extract_cover_source(track.title):
                original = self._search_fallbacks(track, artist, title, matcher)
                if original and original.get("lrc_text"):
                    lyric_cache.put(track_id, "lrclib", original["lrc_text"], original.get("plain_text"))
                    return track_id, original["lrc_text"], original.get("plain_text"), "lrclib"
            src, r = min(plain_cands, key=lambda x: _prio(x[0]))
            lyric_cache.put(track_id, src, None, r["plain_text"])
            return track_id, None, r["plain_text"], src

        # AZLyrics 최후 수단
        if "azlyrics" in priority:
            az_result = azlyrics.fetch(artist, title)
            if az_result and az_result.get("plain_text"):
                plain_text = az_result["plain_text"]
                lyric_cache.put(track_id, "azlyrics", None, plain_text)
                return track_id, None, plain_text, "azlyrics"

        fb = self._search_fallbacks(track, artist, title, matcher)
        if fb:
            lyric_cache.put(track_id, "lrclib", fb.get("lrc_text"), fb.get("plain_text"))
            return track_id, fb.get("lrc_text"), fb.get("plain_text"), "lrclib"

        # 실패 결과도 캐시에 저장 (10분 TTL 후 재시도 허용)
        lyric_cache.put(track_id, "none", None, None)
        return track_id, None, None, "none"

    def _search_fallbacks(self, track: TrackInfo, artist: str, title: str,
                          matcher: TrackMatcher) -> Optional[dict]:
        """제목에 적힌 원곡·별칭 정보로 lrclib을 병렬 재검색"""
        # 폴백 1: 커버곡 제목에 박힌 원곡 정보로 재검색 (버추얼 유튜버 커버 등)
        #         예: "무희 (vaundy) / 아오쿠모 린 cover" → 아티스트=vaundy, 곡명=무희
        # 폴백 2: 제목에 "아티스트 - 곡명" 형식 내장 → 실제 아티스트+곡명으로 재검색
        #         (YouTube 채널명이 GSMTC artist로 잡히는 경우)
        # 폴백 3: 아티스트/제목에 병기된 로마자·한글 별칭(괄호)으로 재검색
        #         예: "진주 (jinju)" / "난 괜찮아 (i will survive)" → jinju / i will survive
        #         (소스가 원어 대신 별칭 표기로 등록된 경우 대응)
        # 폴백 4: title-only 재검색 — 커버곡/채널명 artist 케이스 모두 동일 호출이므로 1회로 통합
        cover_src = extract_cover_source(track.title)  # 원본 제목(노이즈 포함)에 적용
        embedded = extract_artist_from_title(title)
        alias_artist_pair = split_trailing_paren(track.artist)  # 원본 아티스트(노이즈 포함)에 적용
        alias_title_pair = split_trailing_paren(track.title)    # 원본 제목(노이즈 포함)에 적용
        has_alias = bool(alias_artist_pair or alias_title_pair)
        fb_results = [None, None, None, None]  # [cover_src, embedded, alias_swap, title_only]

        def _run_cover_src():
            # 1차: 원곡 아티스트+곡명, 2차: 곡명만(아티스트가 한글 음차라 불일치할 때 대응)
            cs_artist = normalize_artist(cover_src[0])
            r = lrclib.fetch(cs_artist, cover_src[1], "", track.duration, matcher)
            if not (r and (r.get("lrc_text") or r.get("plain_text"))):
                r = lrclib.search_by_title(cover_src[1], matcher)
            fb_results[0] = r

        def _run_embedded():
            emb_artist = normalize_artist(embedded[0])
            fb_results[1] = lrclib.fetch(emb_artist, embedded[1], "", track.duration, matcher)

        def _run_alias_swap():
            # 병기 표기가 있는 쪽만 별칭으로 바꾸고, 없는 쪽은 기존 정규화값을 그대로 쓴다.
            # 아티스트+제목을 짝지어 조회(느슨한 title-only 재시도는 하지 않음) —
            # 별칭만으로 동명이곡에 오매칭되는 위험을 피하기 위함.
            alias_artist = normalize_artist(alias_artist_pair[1]) if alias_artist_pair else artist
            alias_title = normalize_title(alias_title_pair[1]) if alias_title_pair else title
            fb_results[2] = lrclib.fetch(alias_artist, alias_title, "", track.duration, matcher)

        def _run_title_only():
            fb_results[3] = lrclib.search_by_title(title, matcher)

        fb_threads = []
        if cover_src:
            fb_threads.append(threading.Thread(target=_run_cover_src, daemon=True))
        if embedded:
            fb_threads.append(threading.Thread(target=_run_embedded, daemon=True))
        if has_alias:
            fb_threads.append(threading.Thread(target=_run_alias_swap, daemon=True))
        fb_threads.append(threading.Thread(target=_run_title_only, daemon=True))
        for t in fb_threads:
            t.start()
        for t in fb_threads:
            t.join()

        # 우선순위: 원곡추출(가장 정확) → embedded → 별칭 치환 → title-only
        for fb in fb_results:
            if fb and (fb.get("lrc_text") or fb.get("plain_text")):
                return fb
        return None

    def _fetch_online(self, artist: str, title: str, track: TrackInfo, sources: list, prio) -> tuple:
        """소스들을 병렬 요청하되 도착 순서대로 평가해 싱크 가사를 조기 확정한다.

        반환: (synced_choice|None, done)
          synced_choice: (source, result) — 싱크 가사가 우선순위상 확정된 경우
          done: {source: result|None} — 그 시점까지 도착한 결과 (plain 폴백용)

        규칙: 현재까지 도착한 싱크 후보 중 최상위(우선순위 p)가 있고, p보다
        우선순위가 높은 소스가 모두 응답을 끝냈다면 더 기다릴 이유가 없으므로 즉시 확정.
        → 기본 설정처럼 lrclib이 1순위면 lrclib 싱크가 오는 즉시 반환된다.
        버려진 느린 소스(예: 죽은 musixmatch)는 데몬 스레드로 백그라운드에서 조용히 종료.

        새 소스는 _fetchers에 한 줄만 추가하면 병렬 + 조기 반환이 자동 적용된다.
        """
        matcher = TrackMatcher(track)
        # 소스명 → 호출 함수 매핑 (시그니처 차이를 lambda로 흡수)
        _fetchers = {
            "lrclib": lambda: lrclib.fetch(artist, title, track.album, track.duration, matcher),
            "musixmatch": lambda: musixmatch.fetch(artist, title, matcher),
            "netease": lambda: netease.fetch(artist, title, matcher),
            "genius": lambda: genius.fetch(artist, title, self._cfg.genius_api_key, matcher),
        }
        active = [s for s in sources if s in _fetchers]
        if not active:
            return None, {}

        # 결과를 도착 순서대로 수거하기 위한 큐 (join 대신 사용)
        q: queue.Queue = queue.Queue()

        def _run(name, fn):
            try:
                res = fn()
            except Exception:
                res = None
            q.put((name, res))

        for name in active:
            threading.Thread(target=_run, args=(name, _fetchers[name]), daemon=True).start()

        pending = set(active)
        done: dict = {}
        for _ in range(len(active)):
            name, res = q.get()        # 다음 응답이 올 때까지 대기 (도착 순)
            done[name] = res
            pending.discard(name)

            # 현재까지 도착한 싱크 후보 중 우선순위 최상위
            synced = [(s, r) for s, r in done.items() if r and r.get("lrc_text")]
            if synced:
                best_src, best_r = min(synced, key=lambda x: prio(x[0]))
                p = prio(best_src)
                # 더 높은 우선순위 소스가 모두 끝났으면 즉시 확정
                if not any(prio(ps) < p for ps in pending):
                    return (best_src, best_r), done

        return None, done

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

    def _on_done(self, future):
        """스레드 풀 콜백 — Qt Signal 발행 (크로스스레드 안전)"""
        try:
            track_id, lrc_text, plain_text, source = future.result()
        except Exception:
            return

        if lrc_text:
            lines = parse_lrc(lrc_text)
            self.lyrics_ready.emit(track_id, lines, source)
        elif plain_text:
            self.plain_ready.emit(track_id, plain_text, source)
        else:
            self.fetch_failed.emit(track_id)
