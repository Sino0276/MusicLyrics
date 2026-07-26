"""가사 검색 정규화 튜닝 도구.

"실패를 고치되 이미 성공하던 트랙을 깨뜨리지 않는다"는 루프를 지원하는 세 서브커맨드.

  snapshot : 캐시 DB의 성공/실패 트랙 + 현재 정규화 출력을 기준선으로 저장 (오프라인)
  diff     : 기준선 대비 정규화 출력이 달라진 트랙 추출 (오프라인)
  probe    : 실제 온라인 소스에 질의해 가사 획득 등급 확인 (온라인, 앱 캐시 우회)

프로젝트 루트에서 실행한다:
  python .claude/skills/lyrics-search-tuning/scripts/tune.py snapshot --out .tune/baseline.json
"""
import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

# 스크립트가 .claude/skills/<skill>/scripts/ 아래 있으므로 4단계 위가 프로젝트 루트
ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))

# Windows 콘솔에서 한글/일본어가 깨지지 않도록 UTF-8 고정
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

# 가사 획득 품질 등급 — 비교를 위해 순서가 있는 값으로 다룬다
GRADES = {"none": 0, "plain": 1, "synced": 2}


# ── 공통 헬퍼 ────────────────────────────────────────────────────────────────

def _split_id(track_id: str) -> tuple[str, str]:
    """캐시 키 'artist::title'을 (artist, title)로 분리"""
    artist, _, title = track_id.partition("::")
    return artist, title


def _short(text: str, width: int = 52) -> str:
    """표 출력용 축약 (한글 폭까지는 맞추지 않는다 — 가독성 목적)"""
    return text if len(text) <= width else text[: width - 1] + "…"


def _grade_of(has_lrc: bool, has_plain: bool, source: str) -> str:
    """캐시 행에서 획득 등급 산출"""
    if source == "none":
        return "none"
    if has_lrc:
        return "synced"
    if has_plain:
        return "plain"
    return "none"


def _load_json(path: str) -> dict:
    p = Path(path)
    if not p.exists():
        sys.exit(f"파일이 없습니다: {p}\n먼저 snapshot 또는 diff --emit-changed 를 실행하세요.")
    return json.loads(p.read_text(encoding="utf-8"))


def _write_json(path: str, data: dict) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


# ── snapshot ─────────────────────────────────────────────────────────────────

def cmd_snapshot(args) -> int:
    """캐시 DB 전체를 현재 정규화 출력과 함께 기준선 파일로 덤프"""
    from src.lyrics import cache as lyric_cache
    from src.lyrics.normalizer import normalize_artist, normalize_title

    if not lyric_cache.CACHE_PATH.exists():
        sys.exit(f"캐시 DB가 없습니다: {lyric_cache.CACHE_PATH}\n앱을 한 번 실행해 곡을 재생하세요.")

    items = []
    for row in lyric_cache.list_all():
        artist, title = _split_id(row["track_id"])
        items.append({
            "track_id": row["track_id"],
            "artist": artist,
            "title": title,
            "source": row["source"],
            "grade": _grade_of(row["has_lrc"], row["has_plain"], row["source"]),
            "n_artist": normalize_artist(artist),
            "n_title": normalize_title(title),
        })

    n_fail = sum(1 for i in items if i["grade"] == "none")
    data = {
        "version": 1,
        "created": datetime.now().isoformat(timespec="seconds"),
        "counts": {"total": len(items), "ok": len(items) - n_fail, "fail": n_fail},
        "items": items,
    }
    _write_json(args.out, data)

    print(f"기준선 저장: {args.out}")
    print(f"  성공 {data['counts']['ok']}건 / 실패 {n_fail}건 (전체 {len(items)}건)")
    if args.show_failures:
        print("\n실패 트랙:")
        for i in items:
            if i["grade"] == "none":
                print(f"  - {i['track_id']}")
                print(f"      정규화 → 아티스트={i['n_artist']!r} 제목={i['n_title']!r}")
    return 0


# ── diff ─────────────────────────────────────────────────────────────────────

def cmd_diff(args) -> int:
    """기준선의 정규화 출력과 현재 코드의 출력을 비교"""
    from src.lyrics.normalizer import normalize_artist, normalize_title

    base = _load_json(args.baseline)
    changed_ok, changed_fail = [], []

    for it in base["items"]:
        na, nt = normalize_artist(it["artist"]), normalize_title(it["title"])
        if na == it["n_artist"] and nt == it["n_title"]:
            continue
        rec = {
            "track_id": it["track_id"],
            "grade": it["grade"],
            "source": it["source"],
            "old_artist": it["n_artist"], "old_title": it["n_title"],
            "new_artist": na, "new_title": nt,
        }
        (changed_fail if it["grade"] == "none" else changed_ok).append(rec)

    def _dump(label, recs):
        print(f"\n[{label}: {len(recs)}건]")
        for r in recs:
            print(f"  - {r['track_id']}")
            if r["old_artist"] != r["new_artist"]:
                print(f"      아티스트: {r['old_artist']!r} → {r['new_artist']!r}")
            if r["old_title"] != r["new_title"]:
                print(f"      제목    : {r['old_title']!r} → {r['new_title']!r}")

    n_ok = base["counts"]["ok"]
    n_fail = base["counts"]["fail"]
    _dump("성공 트랙 중 검색어가 바뀐 것 — L2 실검색 검증 필요", changed_ok)
    _dump("실패 트랙 중 검색어가 바뀐 것 — 수정이 반영됐는지 확인", changed_fail)

    print(f"\n요약: 성공 {n_ok}건 중 {len(changed_ok)}건 변화 / 실패 {n_fail}건 중 {len(changed_fail)}건 변화")
    if not changed_ok:
        print("→ 성공 트랙의 검색어가 하나도 바뀌지 않았으므로 회귀 위험이 없습니다 (L2 생략 가능).")
    else:
        print("→ 바뀐 성공 트랙은 probe --pairs 로 실제 검색 결과를 비교하세요.")

    if args.emit_changed:
        _write_json(args.emit_changed, {"items": changed_ok + changed_fail})
        print(f"\n변경 목록 저장: {args.emit_changed}")
    return 0


# ── probe ────────────────────────────────────────────────────────────────────

def _build_fetcher():
    """LyricsFetcher를 headless로 준비하고 (fetcher, lyrics_cfg) 반환"""
    from PySide6.QtCore import QCoreApplication
    from src.config import load_config
    from src.lyrics.fetcher import LyricsFetcher

    # QObject 생성에 필요 — GUI 없이 코어 앱만 띄운다
    QCoreApplication.instance() or QCoreApplication([])
    cfg = load_config().lyrics
    return LyricsFetcher(cfg), cfg


def _bypass_cache() -> None:
    """probe가 실제 앱 캐시를 읽지도 오염시키지도 않도록 무력화.

    fetcher는 모듈 객체를 참조하므로 속성 교체가 그대로 반영된다.
    """
    from src.lyrics import cache as lyric_cache
    lyric_cache.get = lambda *a, **k: None
    lyric_cache.put = lambda *a, **k: None


def _active_sources(cfg):
    """설정된 우선순위에서 실제로 호출 가능한 온라인 소스와 우선순위 함수 반환"""
    prio_list = cfg.source_priority

    def prio(src):
        return prio_list.index(src) if src in prio_list else len(prio_list)

    active = [
        s for s in ("lrclib", "musixmatch", "netease", "genius")
        if s in prio_list and (s != "genius" or bool(cfg.genius_api_key))
    ]
    return active, prio


def _query_sources(fetcher, cfg, artist: str, title: str) -> tuple[str, str]:
    """정규화·폴백 없이 주어진 검색어 그대로 온라인 소스에 질의 → (등급, 소스명).

    old 검색어와 new 검색어를 완전히 같은 조건으로 비교하기 위한 경로다.
    """
    from src.media.base import TrackInfo

    active, prio = _active_sources(cfg)
    if not active:
        return "none", "-"
    track = TrackInfo(title=title, artist=artist)
    if not hasattr(fetcher, "_fetch_online"):
        sys.exit("LyricsFetcher._fetch_online 이 없습니다. fetcher.py 변경에 맞춰 이 스크립트를 갱신하세요.")
    synced, results = fetcher._fetch_online(artist, title, track, active, prio)
    if synced:
        return "synced", synced[0]
    plains = [(s, r) for s, r in results.items() if r and r.get("plain_text")]
    if plains:
        src, _ = min(plains, key=lambda x: prio(x[0]))
        return "plain", src
    return "none", "-"


def _full_pipeline(fetcher, artist: str, title: str) -> tuple[str, str]:
    """원본 제목/아티스트로 정규화+폴백까지 포함한 실제 경로 재현 → (등급, 소스명)"""
    from src.media.base import TrackInfo

    _, lrc, plain, source = fetcher._fetch_blocking(TrackInfo(title=title, artist=artist))
    if lrc:
        return "synced", source
    if plain:
        return "plain", source
    return "none", source or "-"


def _run_parallel(jobs, workers: int):
    """작업 목록을 제한된 동시성으로 실행 (각 작업이 내부적으로 또 병렬이라 낮게 유지)"""
    with ThreadPoolExecutor(max_workers=workers) as ex:
        return list(ex.map(lambda f: f(), jobs))


def _verdict(old: str, new: str) -> str:
    """등급 변화 판정"""
    if GRADES[new] < GRADES[old]:
        return "회귀"
    if GRADES[new] > GRADES[old]:
        return "개선"
    return "동일"


def cmd_probe(args) -> int:
    _bypass_cache()
    fetcher, cfg = _build_fetcher()

    if args.query:
        artist, _, title = args.query.partition("|")
        if not title:
            sys.exit('형식: --query "아티스트|곡명"')
        grade, src = _query_sources(fetcher, cfg, artist.strip(), title.strip())
        print(f"{artist.strip()!r} / {title.strip()!r} → {grade} ({src})")
        return 0

    if args.pairs:
        return _probe_pairs(fetcher, cfg, args)
    return _probe_failures(fetcher, args)


def _probe_pairs(fetcher, cfg, args) -> int:
    """diff가 뽑은 변경 목록에 대해 old/new 검색어를 각각 질의해 비교"""
    items = _load_json(args.pairs)["items"]
    if args.only_ok:
        items = [i for i in items if i["grade"] != "none"]
    if not items:
        print("비교할 항목이 없습니다.")
        return 0

    print(f"{len(items)}건을 old/new 검색어로 각각 질의합니다 (동시 {args.workers})...\n")
    jobs = [
        (lambda it=it: (
            it,
            _query_sources(fetcher, cfg, it["old_artist"], it["old_title"]),
            _query_sources(fetcher, cfg, it["new_artist"], it["new_title"]),
        ))
        for it in items
    ]
    results = _run_parallel(jobs, args.workers)

    print(f"{'판정':<5} {'old':<7} {'new':<7} track_id")
    print("-" * 90)
    counts = {"회귀": 0, "개선": 0, "동일": 0}
    regressions = []
    for it, (og, _osrc), (ng, _nsrc) in results:
        v = _verdict(og, ng)
        counts[v] += 1
        if v == "회귀":
            regressions.append((it, og, ng))
        print(f"{v:<5} {og:<7} {ng:<7} {_short(it['track_id'], 60)}")

    print(f"\n회귀 {counts['회귀']}건 / 개선 {counts['개선']}건 / 동일 {counts['동일']}건")
    if regressions:
        print("\n회귀 상세 — 규칙이 너무 넓습니다. 조건을 좁히세요:")
        for it, og, ng in regressions:
            print(f"  - {it['track_id']}  ({og} → {ng})")
            print(f"      old: {it['old_artist']!r} / {it['old_title']!r}")
            print(f"      new: {it['new_artist']!r} / {it['new_title']!r}")
        return 1
    return 0


def _probe_failures(fetcher, args) -> int:
    """실패 트랙을 폴백까지 포함한 전체 파이프라인으로 재현"""
    base = _load_json(args.baseline)
    items = [i for i in base["items"] if i["grade"] == "none"]
    if args.ids:
        wanted = set(args.ids)
        items = [i for i in base["items"] if i["track_id"] in wanted]
    if not items:
        print("대상 트랙이 없습니다.")
        return 0

    print(f"{len(items)}건을 전체 파이프라인으로 재현합니다 (동시 {args.workers})...\n")
    jobs = [(lambda it=it: (it, _full_pipeline(fetcher, it["artist"], it["title"]))) for it in items]
    results = _run_parallel(jobs, args.workers)

    print(f"{'결과':<7} {'소스':<11} track_id")
    print("-" * 90)
    solved = 0
    for it, (grade, src) in results:
        if grade != "none":
            solved += 1
        print(f"{grade:<7} {src:<11} {_short(it['track_id'], 60)}")

    print(f"\n해결 {solved}건 / 미해결 {len(items) - solved}건")
    print("미해결 중 소스에 가사 자체가 없는 곡(C유형)은 정규화로 고칠 수 없습니다.")
    return 0


# ── CLI ──────────────────────────────────────────────────────────────────────

def main() -> int:
    ap = argparse.ArgumentParser(description="가사 검색 정규화 튜닝 도구")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_snap = sub.add_parser("snapshot", help="현재 정규화 출력을 기준선으로 저장")
    p_snap.add_argument("--out", default=".tune/baseline.json")
    p_snap.add_argument("--show-failures", action="store_true", help="실패 트랙 상세 출력")
    p_snap.set_defaults(func=cmd_snapshot)

    p_diff = sub.add_parser("diff", help="기준선 대비 정규화 출력 변화 비교")
    p_diff.add_argument("--baseline", default=".tune/baseline.json")
    p_diff.add_argument("--emit-changed", help="변경 목록을 저장할 경로 (probe --pairs 입력)")
    p_diff.set_defaults(func=cmd_diff)

    p_probe = sub.add_parser("probe", help="실제 온라인 소스에 질의 (앱 캐시 우회)")
    g = p_probe.add_mutually_exclusive_group(required=True)
    g.add_argument("--pairs", help="diff --emit-changed 결과 파일로 old/new 비교")
    g.add_argument("--failures", action="store_true", help="실패 트랙을 전체 파이프라인으로 재현")
    g.add_argument("--query", help='단건 조회: "아티스트|곡명"')
    p_probe.add_argument("--baseline", default=".tune/baseline.json")
    p_probe.add_argument("--ids", nargs="*", help="--failures 대신 특정 track_id만")
    p_probe.add_argument("--only-ok", action="store_true", help="--pairs에서 성공 트랙만 검사")
    p_probe.add_argument("--workers", type=int, default=3,
                         help="동시 실행 수 (각 작업이 내부적으로 또 병렬이므로 낮게 유지)")
    p_probe.set_defaults(func=cmd_probe)

    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
