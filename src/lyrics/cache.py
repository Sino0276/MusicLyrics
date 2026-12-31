"""SQLite 기반 가사 캐시.

트랙 식별자(artist::title)를 키로 LRC 원문과 소스 종류를 저장.
모듈 레벨 연결 싱글톤으로 연결 오버헤드 제거.
"""
import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Optional

from src.lyrics.lrc_parser import parse_lrc
from src.lyrics.matching import RULES_VERSION

CACHE_PATH = Path.home() / ".lyrics_overlay" / "cache.db"
_FAIL_TTL = 600  # 실패 캐시(source="none") 10분 만료
_PROVISIONAL = -1        # rules 값: 답하지 못한 서버가 있을 때 찾아, 다시 확인해야 하는 가사
_PROVISIONAL_SEC = 600   # 그런 가사를 다시 확인하기까지 기다리는 시간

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

# _lock 을 보유한 상태에서만 _con 에 접근
_lock = threading.Lock()
_con: Optional[sqlite3.Connection] = None


def _get_con() -> sqlite3.Connection:
    """연결 반환. 반드시 _lock 보유 상태에서 호출해야 함."""
    global _con
    if _con is None:
        CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        _con = sqlite3.connect(str(CACHE_PATH), check_same_thread=False)
        _con.execute(_DDL)
        _con.execute(_DDL_TRANS)
        existing = [row[1] for row in _con.execute("PRAGMA table_info(lyrics)")]
        for column in _ADDED_COLUMNS:
            if column not in existing:
                _con.execute(f"ALTER TABLE lyrics ADD COLUMN {column} INTEGER NOT NULL DEFAULT 0")
        if "provider" not in [row[1] for row in _con.execute("PRAGMA table_info(translations)")]:
            _con.execute("ALTER TABLE translations ADD COLUMN provider TEXT")
            _con.execute("UPDATE translations SET provider = 'google' WHERE fetched_at < ?", (_ONLY_GOOGLE_BEFORE,))
        _con.commit()
    return _con


def get(track_id: str) -> Optional[dict]:
    """캐시에서 가사 데이터 조회. 실패 캐시는 _FAIL_TTL이 지나면 없는 것으로 처리"""
    with _lock:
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


def is_recheck_due(track_id: str, interval_sec: float) -> bool:
    """저장하거나 마지막으로 확인한 지 오래됐는지"""
    with _lock:
        row = _get_con().execute(
            "SELECT MAX(fetched_at, checked_at) FROM lyrics WHERE track_id = ?", (track_id,)).fetchone()
    return row is not None and time.time() - row[0] > interval_sec


def mark_checked(track_id: str) -> None:
    """더 좋은 가사가 있는지 모든 서버에서 확인했음을 기록 (목록의 저장 날짜는 그대로 둠)"""
    with _lock:
        con = _get_con()
        con.execute("UPDATE lyrics SET checked_at = ?, rules = MAX(rules, 0) WHERE track_id = ?",
                    (int(time.time()), track_id))
        con.commit()


def is_review_due(track_id: str, interval_sec: float) -> bool:
    """다른 노래의 가사일 수 있어 확인할 때가 됐는지.

    이전 판정 규칙으로 저장한 가사는 확인을 시도한 지 오래됐을 때, 답하지 못한 서버가 있을 때
    찾은 가사는 서버가 다시 답할 만큼 지났을 때 확인한다.
    """
    with _lock:
        row = _get_con().execute(
            "SELECT rules, checked_at, fetched_at FROM lyrics WHERE track_id = ?", (track_id,)).fetchone()
    if row is None:
        return False
    rules, checked_at, fetched_at = row
    if rules == _PROVISIONAL:
        return time.time() - fetched_at > _PROVISIONAL_SEC
    return rules < RULES_VERSION and time.time() - checked_at > interval_sec


def mark_reviewed(track_id: str) -> None:
    """저장된 가사가 이 곡의 가사임을 지금 규칙으로 확인했다고 기록"""
    with _lock:
        con = _get_con()
        con.execute("UPDATE lyrics SET rules = ? WHERE track_id = ?", (RULES_VERSION, track_id))
        con.commit()


def _rules(settled: bool) -> int:
    """새로 저장하는 가사의 rules 값"""
    return RULES_VERSION if settled else _PROVISIONAL


def put(track_id: str, source: str, lrc_text: Optional[str], plain_text: Optional[str],
        settled: bool = True) -> None:
    """자동으로 찾은 가사를 저장/갱신 (실패 시 source="none"). 사용자가 고른 가사는 덮어쓰지 않음.

    settled=False면 나중에 재생할 때 다시 확인한다.
    """
    with _lock:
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
        con.commit()


def replace(track_id: str, source: str, lrc_text: Optional[str], plain_text: Optional[str],
            chosen: bool = False, settled: bool = True) -> bool:
    """가사를 새것으로 바꿈 (직접 선택, 재검색). 내용이 달라졌으면 이전 가사의 번역을 지우고 True 반환"""
    with _lock:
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
        con.commit()
    return changed


def delete(track_id: str) -> None:
    """특정 트랙 캐시 삭제 (가사 + 번역 모두)"""
    with _lock:
        con = _get_con()
        con.execute("DELETE FROM lyrics WHERE track_id = ?", (track_id,))
        con.execute("DELETE FROM translations WHERE track_id = ?", (track_id,))
        con.commit()


def clear_all() -> None:
    """캐시 전체 초기화 (가사 + 번역 모두)"""
    with _lock:
        con = _get_con()
        con.execute("DELETE FROM lyrics")
        con.execute("DELETE FROM translations")
        con.commit()


def clear_failed() -> int:
    """가사 검색 실패(source="none") 캐시만 삭제하고 삭제된 개수 반환"""
    with _lock:
        con = _get_con()
        # 실패 항목의 번역 캐시도 함께 제거
        con.execute(
            "DELETE FROM translations WHERE track_id IN "
            "(SELECT track_id FROM lyrics WHERE source = 'none')"
        )
        cur = con.execute("DELETE FROM lyrics WHERE source = 'none'")
        con.commit()
        return cur.rowcount


def get_translation(track_id: str, ui_lang: str) -> Optional[list]:
    """번역/발음 캐시 조회 → [[pron, trans], …] 또는 None"""
    with _lock:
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


def translation_provider(track_id: str, ui_lang: str) -> Optional[str]:
    """저장된 번역을 만든 서비스. 저장된 번역이 없거나 어디서 번역했는지 모르면 None"""
    with _lock:
        row = _get_con().execute(
            "SELECT provider FROM translations WHERE track_id = ? AND ui_lang = ?", (track_id, ui_lang)).fetchone()
    return row[0] if row else None


def shared_translation(track_id: str, lines: list[str], ui_lang: str,
                       prefer: str) -> Optional[tuple[list, Optional[str]]]:
    """다른 이름으로 저장된 같은 가사의 번역 → (줄마다의 번역, 번역한 서비스). 없으면 None.

    시각과 빈 줄은 달라도 되지만 가사는 모두 같아야 한다. prefer 서비스의 번역, 최근 번역 순으로 고른다.
    """
    wanted = [line.strip() for line in lines if line.strip()]
    if not wanted:
        return None
    with _lock:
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


def put_translation(track_id: str, ui_lang: str, data: list, provider: Optional[str] = None) -> None:
    """번역/발음 결과를 JSON으로 직렬화해, 번역한 서비스와 함께 저장/갱신"""
    payload = json.dumps(data, ensure_ascii=False)
    with _lock:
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
        con.commit()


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
    with _lock:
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
