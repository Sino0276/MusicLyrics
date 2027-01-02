"""다시 만들기 어려운 것(직접 고른 가사, 곡마다 맞춘 싱크, 내 테마)을 파일 하나로 내보내고 불러옴.

나머지 가사와 번역은 재생할 때 다시 찾을 수 있고, 창 위치 같은 설정은 PC마다 달라 넣지 않는다.
API 키도 넣지 않는다.
"""
import json
import os
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from src.config import AppConfig, read_saved_theme
from src.lyrics import cache

_APP = "LyricsOverlay"
_VERSION = 1
_COLOR = re.compile(r"#[0-9a-fA-F]{6}")


@dataclass
class Backup:
    lyrics: list[dict] = field(default_factory=list)       # track_id, source, lrc_text, plain_text, chosen
    offsets: dict[str, int] = field(default_factory=dict)  # track_id → ms
    themes: dict[str, dict] = field(default_factory=dict)  # 이름 → SavedTheme의 내용

    def is_empty(self) -> bool:
        return not (self.lyrics or self.offsets or self.themes)

    def counts(self) -> dict:
        """화면에 표시할 개수. 싱크를 맞춘 값과 함께 넣은 자동 검색 가사는 세지 않음"""
        return dict(lyrics=sum(item["chosen"] for item in self.lyrics), offsets=len(self.offsets),
                    themes=len(self.themes))


def collect(cfg: AppConfig) -> Backup:
    """지금 저장된 것에서 백업할 내용을 모음. 저장된 가사를 읽지 못하면 cache.ERRORS"""
    backup = Backup(offsets=dict(cfg.track_offsets), themes=dict(cfg.overlay.saved_themes))
    for row in cache.list_all():
        track_id = row["track_id"]
        # 싱크를 맞춘 곡은 다른 PC에서 다른 가사를 찾으면 어긋나므로 가사도 함께 넣음
        if (row["chosen"] or track_id in backup.offsets) and (row["has_lrc"] or row["has_plain"]):
            backup.lyrics.append({"track_id": track_id, **cache.read(track_id)})
    return backup


def write(path: Path, backup: Backup):
    """파일로 저장. 쓰는 도중 실패해도 이전 파일이 깨지지 않도록 다 쓴 뒤 교체"""
    temp = path.with_name(path.name + ".tmp")
    try:
        temp.write_text(json.dumps({"app": _APP, "version": _VERSION, **asdict(backup)}, ensure_ascii=False, indent=1),
                        encoding="utf-8")
        os.replace(temp, path)
    except OSError:
        temp.unlink(missing_ok=True)
        raise


def read(path: Path) -> Backup:
    """파일을 읽음. 잘못된 항목은 건너뛰고, 이 앱의 백업 파일이 아니면 ValueError"""
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict) or data.get("app") != _APP:
        raise ValueError("백업 파일이 아님")
    lyrics, offsets, themes = data.get("lyrics"), data.get("offsets"), data.get("themes")
    return Backup(
        lyrics=[{**{name: item[name] for name in ("track_id", "source", "lrc_text", "plain_text")},
                 "chosen": item.get("chosen") is True}
                for item in (lyrics if isinstance(lyrics, list) else []) if _is_lyrics(item)],
        offsets={track_id: ms for track_id, ms in (offsets if isinstance(offsets, dict) else {}).items()
                 if type(ms) is int},
        themes={name: asdict(theme) for name, theme in (
            (name, read_saved_theme(value)) for name, value in (themes if isinstance(themes, dict) else {}).items())
                if all(_COLOR.fullmatch(color) for color in (
                    theme.theme.highlight, theme.theme.text, theme.theme.background))})


def _is_lyrics(item) -> bool:
    """가사 항목에 필요한 값이 모두 있는지"""
    if not isinstance(item, dict) or not all(isinstance(item.get(name), str) for name in ("track_id", "source")):
        return False
    texts = [item.get("lrc_text", 0), item.get("plain_text", 0)]
    return any(texts) and all(text is None or isinstance(text, str) for text in texts)


def apply(backup: Backup, cfg: AppConfig) -> set[str]:
    """지금 있는 것에 더함. 같은 곡과 같은 이름의 테마는 백업의 것으로 바꿈. 가사나 싱크를 넣은 곡을 반환.
    가사를 저장하지 못하면 cache.ERRORS. 그때까지 넣은 가사는 남음"""
    kept = set()   # 이 PC에서 정한 가사를 그대로 두는 곡
    touched = set()
    for item in backup.lyrics:
        track_id, before = item["track_id"], cache.read(item["track_id"])
        same_text = bool(before) and all(before[name] == item[name] for name in ("lrc_text", "plain_text"))
        if before and not same_text and not item["chosen"] and (before["chosen"] or before["source"] == "local"):
            kept.add(track_id)   # 자동으로 찾은 가사가 직접 정한 가사를 덮지 않게 함
            continue
        if not same_text or item["chosen"] and not before["chosen"]:
            cache.replace(track_id, item["source"], item["lrc_text"], item["plain_text"], chosen=item["chosen"])
            touched.add(track_id)
        if not same_text:
            cfg.track_offsets.pop(track_id, None)   # 이전 가사에 맞춘 값
    for track_id, offset in backup.offsets.items():
        if track_id not in kept:
            cfg.track_offsets[track_id] = offset
            touched.add(track_id)
    cfg.overlay.saved_themes.update(backup.themes)
    return touched
