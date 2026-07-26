#!/usr/bin/env python3
"""자동 커밋 Stop 훅.

Claude가 한 턴의 작업을 마칠 때(Stop 이벤트) 실행된다.
'일정 크기 이상의 실제 작업'이 쌓였고 '프로젝트가 오류 없는 완벽한 상태'일 때만
Git에 자동 커밋한다.

절대규칙 구현:
  A. 작업 이외에는 실행되면 안 된다  → 변경 없음/사소한 변경/작업 아닌 Stop은 커밋 금지
  B. 오류 없는 완벽한 상태일 때만 커밋 → 구문·임포트·리소스 검증을 통과해야만 커밋

어떤 경우에도 turn을 막지(block) 않으며 항상 exit 0으로 끝난다(재기동 유발 없음).
"""

import json
import subprocess
import sys
from pathlib import Path

# ── 튜닝 상수 ────────────────────────────────────────────────
# "일정 크기 이상"의 기준: 변경(추가+삭제) 라인 수 합계가 이 값 이상일 때만 커밋 대상
THRESHOLD_LINES = 40
# 커밋 메시지 접두어 — 사람이 만든 커밋과 구분
COMMIT_PREFIX = "[auto]"
# 검증 대상 로케일
LOCALES = ("ko", "en", "ja")


def run(args, cwd):
    """git/python 서브프로세스 실행 헬퍼 — (rc, stdout, stderr) 반환."""
    proc = subprocess.run(
        args, cwd=str(cwd), capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    return proc.returncode, (proc.stdout or ""), (proc.stderr or "")


def emit(message, committed=False):
    """Stop 훅 결과를 사용자에게 통지하고 정상 종료.

    turn을 막지 않도록 continue/decision은 건드리지 않는다.
    """
    payload = {"systemMessage": message, "suppressOutput": True}
    # ensure_ascii=True: Windows 콘솔(cp949 등) 인코딩에서도 이모지/한글이
    # UnicodeEncodeError 없이 출력되도록 순수 ASCII(\\uXXXX)로 이스케이프
    print(json.dumps(payload, ensure_ascii=True))
    sys.exit(0)


def repo_root():
    """git 저장소 루트 경로 반환. git 저장소가 아니면 None."""
    rc, out, _ = run(["git", "rev-parse", "--show-toplevel"], cwd=Path.cwd())
    if rc != 0:
        return None
    return Path(out.strip())


def is_safe_state(root):
    """merge/rebase 진행 중이거나 detached HEAD면 자동 커밋 금지."""
    git_dir_rc, git_dir_out, _ = run(["git", "rev-parse", "--git-dir"], cwd=root)
    if git_dir_rc != 0:
        return False
    git_dir = (root / git_dir_out.strip()) if not Path(git_dir_out.strip()).is_absolute() \
        else Path(git_dir_out.strip())
    # 진행 중인 병합/리베이스/체리픽 상태 파일이 있으면 중단
    for marker in ("MERGE_HEAD", "rebase-merge", "rebase-apply", "CHERRY_PICK_HEAD"):
        if (git_dir / marker).exists():
            return False
    # detached HEAD(브랜치 위가 아님)면 중단
    rc, out, _ = run(["git", "symbolic-ref", "--quiet", "HEAD"], cwd=root)
    if rc != 0:
        return False
    return True


def changed_line_count(root):
    """작업 규모 = 추적 변경분 + 신규(untracked) 파일의 변경 라인 수 합계."""
    total = 0
    # 추적 파일의 스테이지/워크트리 변경분(HEAD 기준)
    rc, out, _ = run(["git", "diff", "HEAD", "--numstat"], cwd=root)
    if rc == 0:
        for line in out.splitlines():
            parts = line.split("\t")
            if len(parts) >= 2:
                added, deleted = parts[0], parts[1]
                # 바이너리 파일은 '-'로 표기됨 → 규모 산정에서 제외
                if added.isdigit():
                    total += int(added)
                if deleted.isdigit():
                    total += int(deleted)
    # untracked 신규 파일의 라인 수
    rc, out, _ = run(["git", "ls-files", "--others", "--exclude-standard"], cwd=root)
    if rc == 0:
        for rel in out.splitlines():
            rel = rel.strip()
            if not rel:
                continue
            fpath = root / rel
            try:
                with open(fpath, "r", encoding="utf-8", errors="replace") as fh:
                    total += sum(1 for _ in fh)
            except (OSError, UnicodeError):
                # 읽을 수 없는(바이너리 등) 파일은 규모 산정에서 제외
                continue
    return total


def validate_project(root):
    """오류 없는 '완벽한' 상태인지 검증. 문제 발견 시 (False, 사유) 반환."""
    # (1) 전체 구문 검사 — src/ 와 main.py 바이트컴파일(부작용 없음)
    targets = []
    if (root / "src").is_dir():
        targets.append("src")
    if (root / "main.py").is_file():
        targets.append("main.py")
    if targets:
        rc, _, err = run([sys.executable, "-m", "compileall", "-q", *targets], cwd=root)
        if rc != 0:
            return False, "구문 오류(compileall 실패): " + err.strip().splitlines()[-1] if err.strip() else "구문 오류"

    # (2) 코어 임포트 검사(UI 없이) — 별도 프로세스로 import 레벨 오류 검출
    core_check = "from src.config import load_config; from src.sync.engine import SyncEngine"
    if (root / "src").is_dir():
        rc, _, err = run([sys.executable, "-c", core_check], cwd=root)
        if rc != 0:
            last = err.strip().splitlines()[-1] if err.strip() else "import 오류"
            return False, "코어 임포트 실패: " + last

    # (3) 로케일 JSON 파싱 검사 — 이 프로젝트의 핵심 리소스
    loc_dir = root / "locales"
    if loc_dir.is_dir():
        for lang in LOCALES:
            fpath = loc_dir / f"{lang}.json"
            if fpath.is_file():
                try:
                    with open(fpath, "r", encoding="utf-8") as fh:
                        json.load(fh)
                except (OSError, json.JSONDecodeError) as exc:
                    return False, f"로케일 JSON 손상({lang}.json): {exc}"

    return True, ""


def build_commit_message(root):
    """변경 요약 기반 자동 커밋 메시지 생성."""
    rc, out, _ = run(["git", "diff", "HEAD", "--numstat"], cwd=root)
    files = 0
    added = deleted = 0
    if rc == 0:
        for line in out.splitlines():
            parts = line.split("\t")
            if len(parts) >= 2:
                files += 1
                if parts[0].isdigit():
                    added += int(parts[0])
                if parts[1].isdigit():
                    deleted += int(parts[1])
    # untracked 파일도 파일 수에 반영
    rc, out, _ = run(["git", "ls-files", "--others", "--exclude-standard"], cwd=root)
    if rc == 0:
        files += len([l for l in out.splitlines() if l.strip()])
    return f"{COMMIT_PREFIX} 작업 자동 커밋: {files}개 파일 변경 (+{added}/-{deleted})"


def main():
    # 훅 입력(stdin JSON)은 사용하지 않지만, 파이프가 열려 있으면 소비해 둔다
    try:
        sys.stdin.read()
    except Exception:
        pass

    root = repo_root()
    if root is None:
        sys.exit(0)  # git 저장소 아님 → 조용히 종료

    # ── 게이트 A: 실제 작업이 있는가 ──────────────────────────
    rc, status, _ = run(["git", "status", "--porcelain"], cwd=root)
    if rc != 0 or not status.strip():
        sys.exit(0)  # 변경 없음 = 작업 아님 → 커밋 금지

    # ── 안전 상태 확인(병합/리베이스/detached 중이면 금지) ─────
    if not is_safe_state(root):
        sys.exit(0)

    # ── 게이트 A(규모): '일정 크기 이상'인가 ──────────────────
    lines = changed_line_count(root)
    if lines < THRESHOLD_LINES:
        sys.exit(0)  # 사소한 변경 → 커밋 금지(조용히)

    # ── 게이트 B: 프로젝트가 완벽한(오류 없는) 상태인가 ───────
    ok, reason = validate_project(root)
    if not ok:
        emit(f"⛔ 자동 커밋 건너뜀 — 프로젝트에 문제가 있어 커밋하지 않았습니다.\n사유: {reason}")

    # ── 모든 게이트 통과 → 커밋 ───────────────────────────────
    rc, _, err = run(["git", "add", "-A"], cwd=root)
    if rc != 0:
        emit(f"⛔ 자동 커밋 실패(git add): {err.strip()}")

    msg = build_commit_message(root)
    rc, out, err = run(["git", "commit", "-m", msg], cwd=root)
    if rc != 0:
        emit(f"⛔ 자동 커밋 실패(git commit): {(err or out).strip()}")

    # 짧은 커밋 해시 조회
    _, short, _ = run(["git", "rev-parse", "--short", "HEAD"], cwd=root)
    emit(f"✅ 자동 커밋 완료 [{short.strip()}] — {msg} (변경 {lines}줄)", committed=True)


if __name__ == "__main__":
    main()
