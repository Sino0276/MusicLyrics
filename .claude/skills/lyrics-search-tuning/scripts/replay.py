"""저장해 둔 서버 응답으로 검색 결과를 비교하는 도구.

검색 규칙을 고칠 때마다 많은 곡을 실제로 검색하면 lrclib과 NetEase가 요청을 거절해, 앱도 한동안
가사를 찾지 못한다. 응답을 한 번만 천천히 받아 두고, 고치기 전과 후의 코드로 되풀이해 검색한다.

  fill    : 부족한 응답만 간격을 두고 받아 저장. 거절당하면 바로 중단 (온라인)
  run     : 저장된 응답만으로 검색해 결과를 저장 (오프라인)
  compare : 두 결과에서 달라진 곡과, 앱에 저장된 가사와 같은 노래인지 표시 (오프라인)

사용자의 소스 순서를 따르되 lrclib과 NetEase만 다룬다. Musixmatch는 요청마다 달라지는 토큰이 필요해 제외한다.
저장된 응답에는 가사가 들어 있으므로 커밋하지 않는 .tune/ 안에 둔다. 프로젝트 루트에서 실행한다.
"""
import argparse
import hashlib
import json
import logging
import random
import sqlite3
import sys
import threading
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
SOURCES = ("lrclib", "netease")
FETCH_SEC = 2.0        # 실제 요청 사이의 간격
MAX_ROUNDS = 15        # 한 곡에서 응답을 받고 다시 검색하는 최대 횟수

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass


class Refused(Exception):
    """서버가 요청을 거절함 — 더 요청하지 말 것"""


class Responses:
    """디스크에 저장한 서버 응답. requests.Session.get을 대신해 저장된 것만 돌려준다"""

    def __init__(self, folder: Path):
        import requests
        self._requests = requests
        self._folder = folder
        folder.mkdir(parents=True, exist_ok=True)
        self.missing: list[tuple] = []   # 저장된 응답이 없는 요청 (세션, 주소, 내용)
        self._real_get = requests.Session.get
        requests.Session.get = lambda session, url, params=None, **_: self._saved(session, url, params)
        requests.Session.head = lambda *_, **__: None   # 미리 접속하지 않음

    def _path(self, url: str, params) -> Path:
        """요청 → 응답 파일"""
        items = params.items() if isinstance(params, dict) else params or []
        key = url + json.dumps(sorted((str(k), str(v)) for k, v in items))
        return self._folder / f"{hashlib.md5(key.encode()).hexdigest()}.json"

    def _saved(self, session, url: str, params):
        """저장된 응답. 없으면 기억해 두고 연결이 끊긴 것으로 처리"""
        path = self._path(url, params)
        if not path.exists():
            self.missing.append((session, url, params))
            raise self._requests.ConnectionError("저장된 응답 없음")
        saved = json.loads(path.read_text(encoding="utf-8"))
        response = self._requests.Response()
        response.status_code, response.url, response.encoding = saved["status"], url, "utf-8"
        response._content = saved["body"].encode()
        return response

    def fetch(self, session, url: str, params) -> None:
        """실제로 요청해 저장. 거절은 저장하지 않음"""
        response = self._real_get(session, url, params=params, timeout=20)
        code = response.status_code
        if code == 200 and "163.com" in url:
            code = response.json().get("code", 200)   # NetEase는 거절도 HTTP 200으로 답함
        if code not in (200, 404):
            raise Refused(f"{url} ({code})")
        self._path(url, params).write_text(
            json.dumps({"status": response.status_code, "body": response.text}, ensure_ascii=False),
            encoding="utf-8")


class Searcher:
    """앱과 같은 경로로 검색 (저장된 가사와 로컬 폴더는 사용하지 않음)"""

    def __init__(self, folder: Path, sources: list[str]):
        from PySide6.QtCore import QCoreApplication
        QCoreApplication.instance() or QCoreApplication([])
        logging.getLogger("src").addHandler(logging.NullHandler())   # 응답이 부족한 요청마다 출력하지 않음
        self.responses = Responses(folder)   # 검색 준비보다 먼저 연결을 가로챔
        from src.config import load_config
        from src.lyrics.fetcher import LyricsFetcher
        cfg = load_config().lyrics
        cfg.source_priority = [s for s in cfg.source_priority if s in sources]
        self._fetcher = LyricsFetcher(cfg)

    def search(self, track_id: str) -> dict | None:
        """{"source", "text", "verified"} 또는 None. 부족한 응답은 responses.missing에 남음"""
        from src.lyrics.normalizer import normalize_artist, normalize_title
        from src.media.base import TrackInfo
        artist, _, title = track_id.partition("::")
        self.responses.missing.clear()
        try:
            found = self._fetcher.search_online(
                normalize_artist(artist), normalize_title(title), TrackInfo(title, artist))
        except OSError:   # SourceUnavailable
            return None
        finally:
            self._finish_searches()
        if not found:
            return None
        source, result = found
        return {"source": source, "text": result.get("lrc_text") or result.get("plain_text"),
                "synced": bool(result.get("lrc_text")), "verified": result.get("verified", True)}


    @staticmethod
    def _finish_searches() -> None:
        """결과를 고른 뒤에도 남은 검색이 끝나기를 기다림. 부족한 응답이 다음 곡의 것으로 기록되지 않게 함"""
        for thread in threading.enumerate():
            if thread.daemon and thread is not threading.current_thread():
                thread.join(5)


def read_json(path: Path, default=None):
    if not path.exists():
        if default is not None:
            return default
        sys.exit(f"파일이 없습니다: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def saved_lyrics() -> dict[str, str]:
    """앱에 저장된 자동 검색 가사 (읽기만 함)"""
    path = (Path.home() / ".lyrics_overlay" / "cache.db").as_posix()
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return dict(con.execute("SELECT track_id, COALESCE(lrc_text, plain_text) FROM lyrics"
                                " WHERE source NOT IN ('none', 'local') AND chosen = 0 ORDER BY track_id"))
    finally:
        con.close()


def cmd_fill(args) -> int:
    """곡을 비교 대상에 넣고, 검색이 끝까지 진행될 때까지 부족한 응답을 하나씩 받음"""
    index = args.data / "tracks.json"
    tracks: list[str] = read_json(index, [])
    wanted = list(args.ids or [])
    if args.sample:
        others = [t for t in saved_lyrics() if t not in tracks and t not in wanted]
        wanted += random.sample(others, min(args.sample, len(others)))
    tracks += [t for t in dict.fromkeys(wanted) if t not in tracks]
    write_json(index, tracks)

    searcher, asked, incomplete = Searcher(args.data / "responses", args.sources), 0, []
    responses = searcher.responses
    try:
        for track_id in tracks:
            for _ in range(MAX_ROUNDS):
                searcher.search(track_id)
                if not responses.missing:
                    break
                if asked >= args.limit:
                    incomplete.append(track_id)
                    break
                # 뒤의 요청은 앞의 응답에 따라 필요 없을 수 있어 첫 번째만 받음
                responses.fetch(*responses.missing[0])
                asked += 1
                time.sleep(FETCH_SEC)
    except Refused as e:
        print(f"서버가 거절해 중단했습니다: {e}\n거절이 길어지지 않도록 30분쯤 뒤에 이어서 실행하세요.")
        return 1
    except responses._requests.RequestException as e:
        print(f"서버에 연결하지 못해 중단했습니다: {type(e).__name__}")
        return 1
    print(f"대상 {len(tracks)}곡, 새로 받은 응답 {asked}개, 응답이 부족한 곡 {len(incomplete)}개")
    if incomplete:
        print("요청 수 제한(--limit)에 걸렸습니다. 잠시 뒤 다시 실행하면 이어서 받습니다.")
    return 0


def cmd_run(args) -> int:
    """저장된 응답으로 모든 곡을 검색"""
    tracks = read_json(args.data / "tracks.json")
    searcher, results, incomplete = Searcher(args.data / "responses", args.sources), {}, []
    for track_id in tracks:
        found = searcher.search(track_id)
        if searcher.responses.missing:
            incomplete.append(track_id)
        results[track_id] = found
    write_json(args.out, {"results": results, "incomplete": incomplete})
    print(f"{len(tracks)}곡 중 {sum(map(bool, results.values()))}곡을 찾음 → {args.out}")
    if incomplete:
        print(f"응답이 부족해 비교에서 빠질 곡 {len(incomplete)}개 (fill로 받으면 포함됨):")
        print("\n".join(f"  - {t}" for t in incomplete[:10]) + ("\n  …" if len(incomplete) > 10 else ""))
    return 0


def _lines(text: str) -> list[str]:
    from src.lyrics.lrc_parser import parse_lrc
    return [line.text for line in parse_lrc(text)] or text.splitlines()


def _relation(found: dict | None, saved: str | None) -> str:
    """찾은 가사가 앱에 저장된 가사와 같은 노래인지"""
    from src.lyrics.matching import same_lyrics
    from src.lyrics.romaji import is_japanese_version
    if not found:
        return "없음"
    if not saved:
        return "비교 불가"
    a, b = _lines(found["text"]), _lines(saved)
    return "같음" if same_lyrics(a, b) or is_japanese_version(a, b) or is_japanese_version(b, a) else "다름"


def cmd_compare(args) -> int:
    """고치기 전과 후의 결과 비교"""
    old, new = read_json(args.old), read_json(args.new)
    unsure = {*old["incomplete"], *new["incomplete"]}
    saved, counts, changed = saved_lyrics(), Counter(), 0
    for track_id, after in new["results"].items():
        if track_id in unsure or track_id not in old["results"]:
            continue
        before = old["results"][track_id]
        relation = tuple(_relation(found, saved.get(track_id)) for found in (before, after))
        counts[relation] += 1
        if before != after:
            changed += 1
            sources = [f"{f['source']}{'' if f['verified'] else ' (가수 미확인)'}" if f else "-" for f in (before, after)]
            print(f"  {relation[0]} → {relation[1]}   {sources[0]} → {sources[1]}   {track_id}")
    worse = sum(n for (a, b), n in counts.items() if a == "같음" and b != "같음")
    print(f"\n비교한 곡 {sum(counts.values())}개, 결과가 달라진 곡 {changed}개, 응답이 부족해 제외한 곡 {len(unsure)}개")
    print("저장된 가사와의 관계 (전 → 후): " + ", ".join(f"{a} → {b} {n}곡" for (a, b), n in counts.most_common()))
    print(f"나빠진 곡(같음 → 다름/없음): {worse}개")
    return 1 if worse else 0


def _source_list(text: str) -> list[str]:
    """--sources 값 해석"""
    names = text.split(",")
    if not set(names) <= set(SOURCES):
        raise argparse.ArgumentTypeError(f"{', '.join(SOURCES)} 중에서 고르세요")
    return names


def main() -> int:
    ap = argparse.ArgumentParser(description="저장해 둔 서버 응답으로 검색 결과 비교")
    ap.add_argument("--data", type=Path, default=Path(".tune/replay"), help="응답과 곡 목록을 두는 폴더")
    ap.add_argument("--code", type=Path, default=ROOT, help="검색에 쓸 코드가 있는 폴더 (고치기 전 코드의 사본 등)")
    ap.add_argument("--sources", type=_source_list, default=list(SOURCES), help="검색할 서버 (쉼표로 구분)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    fill = sub.add_parser("fill", help="부족한 응답 받기 (온라인)")
    fill.add_argument("--ids", nargs="*", help='비교 대상에 넣을 곡 ("가수::제목")')
    fill.add_argument("--sample", type=int, default=0, help="앱에 저장된 곡에서 무작위로 추가할 수")
    fill.add_argument("--limit", type=int, default=40, help="이번에 보낼 최대 요청 수")
    fill.set_defaults(func=cmd_fill)

    run = sub.add_parser("run", help="저장된 응답으로 검색 (오프라인)")
    run.add_argument("--out", type=Path, required=True)
    run.set_defaults(func=cmd_run)

    compare = sub.add_parser("compare", help="두 결과 비교 (오프라인)")
    compare.add_argument("old", type=Path)
    compare.add_argument("new", type=Path)
    compare.set_defaults(func=cmd_compare)

    args = ap.parse_args()
    if not (args.code / "src" / "lyrics" / "fetcher.py").exists():
        sys.exit(f"코드가 없습니다: {args.code}")
    sys.path.insert(0, str(args.code.resolve()))
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
