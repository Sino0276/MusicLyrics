"""가사 저장 파일(cache.db)을 열고 지킴.

- 열 때마다 파일이 온전한지 확인하고, 하루에 한 번 사본(cache.backup.db)을 만듦
- 깨진 파일은 cache.broken.db로 옮기고, 읽을 수 있는 내용에 사본의 내용을 더해 새로 만듦
"""
import logging
import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from src.log import describe

log = logging.getLogger(__name__)

_DDL = """
CREATE TABLE IF NOT EXISTS lyrics (
    track_id    TEXT PRIMARY KEY,
    source      TEXT NOT NULL,
    lrc_text    TEXT,
    plain_text  TEXT,
    fetched_at  INTEGER NOT NULL,
    chosen      INTEGER NOT NULL DEFAULT 0,  -- 1이면 사용자가 직접 고른 가사
    checked_at  INTEGER NOT NULL DEFAULT 0,  -- 더 좋은 가사가 있는지 마지막으로 확인한 시각
    rules       INTEGER NOT NULL DEFAULT 0   -- 이 곡의 가사가 맞는지 확인한 판정 규칙 (matching.RULES_VERSION)
)
"""

# 이전 버전이 만든 파일에 없는 열
_ADDED_COLUMNS = ("chosen", "checked_at", "rules")

# 번역/발음 영속 캐시 — UI 언어별로 분리 저장 (data 는 JSON 직렬화한 [[pron, trans], …])
_DDL_TRANS = """
CREATE TABLE IF NOT EXISTS translations (
    track_id    TEXT NOT NULL,
    ui_lang     TEXT NOT NULL,
    data        TEXT NOT NULL,
    fetched_at  INTEGER NOT NULL,
    provider    TEXT,   -- 번역한 서비스 (translators.PROVIDERS의 키). 모르면 NULL
    PRIMARY KEY (track_id, ui_lang)
)
"""

# 이 시각(2026-12-30)보다 먼저 저장한 번역은 모두 Google 번역. 그때까지 다른 서비스를 지원하지 않았음
_ONLY_GOOGLE_BEFORE = 1798556400

_BACKUP_SEC = 24 * 3600   # 사본을 새로 만드는 간격


def backup_path(path: Path) -> Path:
    return path.with_suffix(".backup.db")


def is_broken(error: sqlite3.Error) -> bool:
    """파일이 깨져서 난 오류인지. 디스크가 가득 찼거나 잠긴 것은 파일을 새로 만들어도 해결되지 않으므로 제외"""
    code = getattr(error, "sqlite_errorcode", None)
    return code is not None and code & 0xFF in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB)


def _broken_error() -> sqlite3.DatabaseError:
    """파일이 깨진 것을 직접 알아냈을 때의 오류"""
    error = sqlite3.DatabaseError()
    error.sqlite_errorcode = sqlite3.SQLITE_CORRUPT
    return error


def open_file(path: Path) -> sqlite3.Connection:
    """저장 파일을 엶. 깨졌으면 is_broken인 오류를 일으킴"""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.stat().st_size == 0 and backup_path(path).exists():
        raise _broken_error()   # 갑자기 꺼져 내용이 모두 사라진 파일
    con = _connect(path)
    try:
        if con.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok":
            raise _broken_error()
        _back_up(con, backup_path(path))
    except BaseException:
        con.close()
        raise
    return con


def repair(path: Path) -> tuple[sqlite3.Connection, int]:
    """되살린 내용으로 새 파일을 만들어 깨진 파일과 바꿈. (연결, 되살린 곡 수) 반환. 기존 연결은 닫은 뒤에 호출할 것.

    디스크가 가득 차는 등으로 실패하면 깨진 파일과 사본을 그대로 두어 다음에 다시 시도하게 한다.
    """
    broken, temp = path.with_suffix(".broken.db"), path.with_suffix(".repair.db")
    try:
        _remove(temp)
        with closing(_connect(temp)) as con:
            for source in (path, backup_path(path)):
                _restore_rows(con, source)
            count = con.execute("SELECT COUNT(*) FROM lyrics WHERE source != 'none'").fetchone()[0]
        _swap(path, temp, broken)
    except BaseException:
        _remove(temp)
        raise
    log.warning("저장된 가사 파일이 깨져 새로 만듦 (되살린 곡 %d개, 이전 파일은 %s)", count, broken.name)
    return _connect(path), count


def _with_journal(path: Path) -> tuple[Path, Path]:
    """저장 파일과, 쓰다 만 기록(-journal). 기록이 남으면 새 파일에 적용되어 또 깨지므로 늘 함께 다룸"""
    return Path(f"{path}-journal"), path


def _remove(path: Path):
    for file in _with_journal(path):
        file.unlink(missing_ok=True)


def _swap(path: Path, new: Path, old: Path):
    """path의 파일을 old로 옮기고 new를 그 자리에 둠. 도중에 실패하면 되돌림"""
    _remove(old)
    moved = []
    try:
        for source, target in zip(_with_journal(path), _with_journal(old)):
            if source.exists():
                os.replace(source, target)
                moved.append((target, source))
        os.replace(new, path)
    except OSError:
        for target, source in moved:
            os.replace(target, source)
        raise


def _connect(path: Path) -> sqlite3.Connection:
    """파일을 열고, 없는 표와 열을 추가"""
    con = sqlite3.connect(str(path), check_same_thread=False)
    try:
        con.execute(_DDL)
        con.execute(_DDL_TRANS)
        existing = _columns(con, "lyrics")
        for column in _ADDED_COLUMNS:
            if column not in existing:
                con.execute(f"ALTER TABLE lyrics ADD COLUMN {column} INTEGER NOT NULL DEFAULT 0")
        if "provider" not in _columns(con, "translations"):
            con.execute("ALTER TABLE translations ADD COLUMN provider TEXT")
            con.execute("UPDATE translations SET provider = 'google' WHERE fetched_at < ?", (_ONLY_GOOGLE_BEFORE,))
        con.commit()
    except BaseException:
        con.close()
        raise
    return con


def _columns(con: sqlite3.Connection, table: str) -> list[str]:
    return [row[1] for row in con.execute(f"PRAGMA table_info({table})")]


def _back_up(con: sqlite3.Connection, path: Path):
    """하루에 한 번 사본을 만듦. 실패해도 앱은 그대로 사용"""
    try:
        if path.exists() and 0 <= time.time() - path.stat().st_mtime < _BACKUP_SEC:
            return
        if path.exists() and not con.execute("SELECT 1 FROM lyrics LIMIT 1").fetchone():
            return   # 내용이 사라진 파일로 사본까지 덮지 않음
        temp = path.with_suffix(".tmp")   # 만드는 도중 꺼져도 이전 사본이 남게 함
        temp.unlink(missing_ok=True)
        with closing(sqlite3.connect(str(temp))) as copy:
            con.backup(copy)
        os.replace(temp, path)
    except (OSError, sqlite3.OperationalError) as e:
        log.warning("가사 저장 파일의 사본을 만들지 못함: %s", describe(e))


def _restore_rows(con: sqlite3.Connection, source: Path):
    """다른 파일의 내용 중 con에 없는 것을 넣음. 가사가 달라진 곡의 번역은 줄이 맞지 않으므로 넣지 않음"""
    if not source.exists():
        return
    lyrics, translations = _read_rows(source, "lyrics"), _read_rows(source, "translations")
    _insert_rows(con, "lyrics", lyrics)
    texts = {row["track_id"]: (row.get("lrc_text"), row.get("plain_text")) for row in lyrics if "track_id" in row}
    now = {track_id: tuple(text) for track_id, *text in con.execute(
        "SELECT track_id, lrc_text, plain_text FROM lyrics")}
    # 깨진 파일에서 번역만 읽힌 곡은 어느 가사의 번역인지 알 수 없어 제외
    _insert_rows(con, "translations", [
        row for row in translations
        if row.get("track_id") in texts and texts[row["track_id"]] == now.get(row["track_id"])])
    con.commit()


def _insert_rows(con: sqlite3.Connection, table: str, rows: list[dict]):
    """이미 있거나 필요한 값이 빠진 줄은 건너뜀"""
    known = _columns(con, table)
    for row in rows:
        names = [name for name in row if name in known]
        con.execute(f"INSERT OR IGNORE INTO {table} ({', '.join(names)}) VALUES ({', '.join('?' * len(names))})",
                    [row[name] for name in names])


def _read_rows(path: Path, table: str) -> list[dict]:
    """읽을 수 있는 줄을 모두 읽음. 깨진 곳에서 멈추므로 앞에서부터와 뒤에서부터 한 번씩 읽음"""
    rows = {}
    for order in ("ASC", "DESC"):
        try:
            with closing(sqlite3.connect(str(path))) as con:
                con.text_factory = bytes   # 글자가 깨진 줄에서 멈추지 않고 그 줄만 건너뜀
                cursor = con.execute(f"SELECT rowid AS row_number, * FROM {table} ORDER BY rowid {order}")
                names = [column[0] for column in cursor.description][1:]
                for number, *values in cursor:
                    if number in rows:
                        break   # 앞에서부터 읽은 곳까지 옴
                    try:
                        rows[number] = {name: value.decode() if isinstance(value, bytes) else value
                                        for name, value in zip(names, values)}
                    except UnicodeDecodeError:
                        continue
        except sqlite3.Error:
            continue
    return list(rows.values())
