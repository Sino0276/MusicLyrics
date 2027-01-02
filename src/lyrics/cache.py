"""SQLite 기반 가사 캐시.

트랙 식별자(artist::title)를 키로 LRC 원문과 소스 종류를 저장.
모듈 레벨 연결 싱글톤으로 연결 오버헤드 제거. 파일을 열고 되살리는 일은 cache_file.py가 맡음.
데이터베이스를 쓰는 함수에는 @_locked를 붙일 것 (서로 부르면 멈추므로 안에서 다른 @_locked 함수를 부르지 않음).
검색과 번역 중에 쓰는 함수에는 @_optional도 붙여, 저장 파일을 쓰지 못해도 찾은 가사와 번역을 보여 줄 수 있게 한다.
사용자가 시킨 일(가사 바꾸기, 삭제, 목록, 백업)의 함수는 ERRORS를 일으키므로 부르는 쪽에서 알릴 것.
"""
import json
import logging
import sqlite3
import threading
import time
from functools import wraps
from pathlib import Path
from typing import Callable, Optional

from src.log import describe
from src.lyrics import cache_file
from src.lyrics.lrc_parser import parse_lrc
from src.lyrics.matching import RULES_VERSION

log = logging.getLogger(__name__)

CACHE_PATH = Path.home() / ".lyrics_overlay" / "cache.db"
_FAIL_TTL = 600  # 실패 캐시(source="none") 10분 만료
_PROVISIONAL = -1        # rules 값: 답하지 못한 서버가 있을 때 찾아, 다시 확인해야 하는 가사
_PROVISIONAL_SEC = 600   # 그런 가사를 다시 확인하기까지 기다리는 시간

# _lock 을 보유한 상태에서만 _con 에 접근
_lock = threading.Lock()
_con: Optional[sqlite3.Connection] = None

# 깨진 파일을 되살렸을 때 곡 수를 넘겨 부를 함수. 어느 스레드에서든 부를 수 있음
on_repaired: Optional[Callable[[int], None]] = None

# 저장 파일을 읽거나 쓰지 못했을 때의 오류 (디스크가 가득 참, 다른 프로그램이 잠금, 권한 없음)
ERRORS = (sqlite3.Error, OSError)
# 찾은 가사나 번역을 저장하지 못했을 때, 실행할 때마다 한 번만 부를 함수. 어느 스레드에서든 부를 수 있음
on_save_failed: Optional[Callable[[], None]] = None
_told_save_failure = False


def _get_con() -> sqlite3.Connection:
    """연결 반환. 깨진 파일이면 되살려서 엶. 반드시 _lock 보유 상태에서 호출해야 함."""
    global _con
    if _con is None:
        try:
            _con = cache_file.open_file(CACHE_PATH)
        except sqlite3.DatabaseError as e:
            if not cache_file.is_broken(e):
                raise
            _repair()
    return _con


def _repair():
    """깨진 파일을 되살린 내용으로 바꾸고 알림"""
    global _con
    if _con is not None:
        _con.close()
        _con = None
    _con, count = cache_file.repair(CACHE_PATH)
    if on_repaired:
        on_repaired(count)


def _locked(job):
    """다른 스레드와 겹치지 않게 실행하고 바뀐 내용을 저장. 쓰는 중에 파일이 깨진 것을 알면 되살린 뒤 한 번 더 실행"""
    @wraps(job)
    def run(*args, **kwargs):
        with _lock:
            try:
                with _get_con():
                    return job(*args, **kwargs)
            except sqlite3.DatabaseError as e:
                if not cache_file.is_broken(e):
                    raise
                _repair()
            with _get_con():
                return job(*args, **kwargs)
    return run


def _optional(default=None, saves: bool = False):
    """실패해도 기록만 하고 default를 반환. saves면 찾은 것을 저장하지 못한 것이므로 사용자에게도 알림"""
    def wrap(job):
        @wraps(job)
        def run(*args, **kwargs):
            try:
                return job(*args, **kwargs)
            except ERRORS as e:
                log.warning("저장 파일을 쓰지 못함 (%s): %s", job.__name__, describe(e))
                if saves:
                    tell_save_failure()
                return default
        return run
    return wrap


def tell_save_failure():
    """찾은 가사나 번역을 저장하지 못했음을 한 번만 알림. 곡마다 알리면 방해됨"""
    global _told_save_failure
    if not _told_save_failure and on_save_failed:
        _told_save_failure = True
        on_save_failed()


@_locked
def read(track_id: str) -> Optional[dict]:
    """캐시에서 가사 데이터 조회. 실패 캐시는 _FAIL_TTL이 지나면 없는 것으로 처리"""
    row = _get_con().execute(
        "SELECT source, lrc_text, plain_text, fetched_at, chosen FROM lyrics WHERE track_id = ?",
        (track_id,),
    ).fetchone()
    if row is None:
        return None
    source, lrc_text, plain_text, fetched_at, chosen = row
    # 실패 캐시가 만료됐으면 None 반환해 재시도 허용
    if source == "none" and time.time() - fetched_at > _FAIL_TTL:
        return None
    return {"source": source, "lrc_text": lrc_text, "plain_text": plain_text,
            "chosen": bool(chosen)}


@_optional()
def get(track_id: str) -> Optional[dict]:
    """read와 같지만, 저장 파일을 읽지 못하면 저장된 가사가 없는 것으로 봄"""
    return read(track_id)


@_optional(default=False)
@_locked
def is_recheck_due(track_id: str, interval_sec: float) -> bool:
    """저장하거나 마지막으로 확인한 지 오래됐는지"""
    row = _get_con().execute(
        "SELECT MAX(fetched_at, checked_at) FROM lyrics WHERE track_id = ?", (track_id,)).fetchone()
    return row is not None and time.time() - row[0] > interval_sec


@_optional()
@_locked
def mark_checked(track_id: str) -> None:
    """더 좋은 가사가 있는지 모든 서버에서 확인했음을 기록 (목록의 저장 날짜는 그대로 둠)"""
    con = _get_con()
    con.execute("UPDATE lyrics SET checked_at = ?, rules = MAX(rules, 0) WHERE track_id = ?",
                (int(time.time()), track_id))


@_optional(default=False)
@_locked
def is_review_due(track_id: str, interval_sec: float) -> bool:
    """다른 노래의 가사일 수 있어 확인할 때가 됐는지.

    이전 판정 규칙으로 저장한 가사는 확인을 시도한 지 오래됐을 때, 답하지 못한 서버가 있을 때
    찾은 가사는 서버가 다시 답할 만큼 지났을 때 확인한다.
    """
    row = _get_con().execute(
        "SELECT rules, checked_at, fetched_at FROM lyrics WHERE track_id = ?", (track_id,)).fetchone()
    if row is None:
        return False
    rules, checked_at, fetched_at = row
    if rules == _PROVISIONAL:
        return time.time() - fetched_at > _PROVISIONAL_SEC
    return rules < RULES_VERSION and time.time() - checked_at > interval_sec


@_optional()
@_locked
def mark_reviewed(track_id: str) -> None:
    """저장된 가사가 이 곡의 가사임을 지금 규칙으로 확인했다고 기록"""
    con = _get_con()
    con.execute("UPDATE lyrics SET rules = ? WHERE track_id = ?", (RULES_VERSION, track_id))


def _rules(settled: bool) -> int:
    """새로 저장하는 가사의 rules 값"""
    return RULES_VERSION if settled else _PROVISIONAL


@_optional(saves=True)
def put(track_id: str, source: str, lrc_text: Optional[str], plain_text: Optional[str],
        settled: bool = True) -> None:
    """자동으로 찾은 가사를 저장/갱신. 사용자가 고른 가사는 덮어쓰지 않음.

    settled=False면 나중에 재생할 때 다시 확인한다.
    """
    _store(track_id, source, lrc_text, plain_text, settled)


@_optional()
def put_not_found(track_id: str) -> None:
    """가사를 찾지 못했다고 저장 (source="none"). 저장하지 못해도 잃는 가사가 없으므로 알리지 않음"""
    _store(track_id, "none", None, None, True)


@_locked
def _store(track_id: str, source: str, lrc_text: Optional[str], plain_text: Optional[str], settled: bool):
    """자동 검색의 결과를 저장"""
    con = _get_con()
    con.execute(
        """
        INSERT INTO lyrics (track_id, source, lrc_text, plain_text, fetched_at, rules)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(track_id) DO UPDATE SET
            source=excluded.source,
            lrc_text=excluded.lrc_text,
            plain_text=excluded.plain_text,
            fetched_at=excluded.fetched_at,
            rules=excluded.rules
        WHERE lyrics.chosen = 0
        """,
        (track_id, source, lrc_text, plain_text, int(time.time()), _rules(settled)),
    )


@_locked
def replace(track_id: str, source: str, lrc_text: Optional[str], plain_text: Optional[str],
            chosen: bool = False, settled: bool = True) -> bool:
    """가사를 새것으로 바꿈 (직접 선택, 재검색). 내용이 달라졌으면 이전 가사의 번역을 지우고 True 반환"""
    con = _get_con()
    before = con.execute(
        "SELECT lrc_text, plain_text FROM lyrics WHERE track_id = ?", (track_id,)).fetchone()
    changed = before != (lrc_text, plain_text)
    if changed:
        con.execute("DELETE FROM translations WHERE track_id = ?", (track_id,))
    con.execute(
        "INSERT OR REPLACE INTO lyrics (track_id, source, lrc_text, plain_text, fetched_at, chosen, rules)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (track_id, source, lrc_text, plain_text, int(time.time()), int(chosen), _rules(settled)),
    )
    return changed


@_locked
def delete(track_id: str) -> None:
    """특정 트랙 캐시 삭제 (가사 + 번역 모두)"""
    con = _get_con()
    con.execute("DELETE FROM lyrics WHERE track_id = ?", (track_id,))
    con.execute("DELETE FROM translations WHERE track_id = ?", (track_id,))


@_locked
def clear_all() -> None:
    """캐시 전체 초기화 (가사 + 번역 모두). 지운 것이 되살아나지 않도록 사본도 지움"""
    cache_file.backup_path(CACHE_PATH).unlink(missing_ok=True)
    con = _get_con()
    con.execute("DELETE FROM lyrics")
    con.execute("DELETE FROM translations")


@_locked
def clear_failed() -> int:
    """가사 검색 실패(source="none") 캐시만 삭제하고 삭제된 개수 반환"""
    con = _get_con()
    # 실패 항목의 번역 캐시도 함께 제거
    con.execute(
        "DELETE FROM translations WHERE track_id IN "
        "(SELECT track_id FROM lyrics WHERE source = 'none')"
    )
    cur = con.execute("DELETE FROM lyrics WHERE source = 'none'")
    return cur.rowcount


@_optional()
@_locked
def get_translation(track_id: str, ui_lang: str) -> Optional[list]:
    """번역/발음 캐시 조회 → [[pron, trans], …] 또는 None"""
    row = _get_con().execute(
        "SELECT data FROM translations WHERE track_id = ? AND ui_lang = ?",
        (track_id, ui_lang),
    ).fetchone()
    if row is None:
        return None
    try:
        return json.loads(row[0])
    except (ValueError, TypeError):
        return None


@_optional()
@_locked
def translation_provider(track_id: str, ui_lang: str) -> Optional[str]:
    """저장된 번역을 만든 서비스. 저장된 번역이 없거나 어디서 번역했는지 모르면 None"""
    row = _get_con().execute(
        "SELECT provider FROM translations WHERE track_id = ? AND ui_lang = ?", (track_id, ui_lang)).fetchone()
    return row[0] if row else None


@_optional()
@_locked
def shared_translation(track_id: str, lines: list[str], ui_lang: str,
                       prefer: str) -> Optional[tuple[list, Optional[str]]]:
    """다른 이름으로 저장된 같은 가사의 번역 → (줄마다의 번역, 번역한 서비스). 없으면 None.

    시각과 빈 줄은 달라도 되지만 가사는 모두 같아야 한다. prefer 서비스의 번역, 최근 번역 순으로 고른다.
    """
    wanted = [line.strip() for line in lines if line.strip()]
    if not wanted:
        return None
    rows = _get_con().execute(
        """
        SELECT l.lrc_text, l.plain_text, t.data, t.provider
        FROM translations t JOIN lyrics l ON l.track_id = t.track_id
        WHERE t.ui_lang = ? AND t.track_id != ?
          AND instr(COALESCE(l.lrc_text, '') || COALESCE(l.plain_text, ''), ?) > 0
        ORDER BY t.provider IS ? DESC, t.fetched_at DESC
        """,
        (ui_lang, track_id, max(wanted, key=len), prefer),   # 가장 긴 줄로 먼저 추려 냄
    ).fetchall()
    for lrc_text, plain_text, data, provider in rows:
        texts = [line.text for line in parse_lrc(lrc_text or "")] or [
            line for line in (plain_text or "").splitlines() if line.strip()]
        try:
            saved = [row[1] if row else None for row in json.loads(data)]
        except (ValueError, TypeError, IndexError):
            continue
        translated = [trans for text, trans in zip(texts, saved) if text.strip()]
        if len(saved) == len(texts) and [t.strip() for t in texts if t.strip()] == wanted and any(translated):
            remaining = iter(translated)
            return [next(remaining) if line.strip() else None for line in lines], provider
    return None


@_optional(saves=True)
@_locked
def put_translation(track_id: str, ui_lang: str, data: list, provider: Optional[str] = None) -> None:
    """번역/발음 결과를 JSON으로 직렬화해, 번역한 서비스와 함께 저장/갱신"""
    payload = json.dumps(data, ensure_ascii=False)
    con = _get_con()
    con.execute(
        """
        INSERT INTO translations (track_id, ui_lang, data, fetched_at, provider)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(track_id, ui_lang) DO UPDATE SET
            data=excluded.data,
            fetched_at=excluded.fetched_at,
            provider=excluded.provider
        """,
        (track_id, ui_lang, payload, int(time.time()), provider),
    )


@_locked
def list_all() -> list[dict]:
    """모든 캐시 항목을 최근에 저장한 순서로 반환 (가사 내용은 제외)"""
    sql = """
        SELECT track_id, source,
               lrc_text IS NOT NULL  AS has_lrc,
               plain_text IS NOT NULL AS has_plain,
               fetched_at, chosen
        FROM lyrics
        ORDER BY fetched_at DESC
    """
    rows = _get_con().execute(sql).fetchall()
    return [
        {
            "track_id": r[0],
            "source": r[1],
            "has_lrc": bool(r[2]),
            "has_plain": bool(r[3]),
            "fetched_at": r[4],
            "chosen": bool(r[5]),
        }
        for r in rows
    ]
