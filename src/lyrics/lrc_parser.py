"""LRC 형식 파싱: [mm:ss.xx] 타임스탬프 + 가사 텍스트"""
import re
from dataclasses import dataclass
from typing import Optional


@dataclass
class LrcLine:
    time_ms: int
    text: str


# [mm:ss.xx] 또는 [mm:ss.xxx] 패턴
_TIMESTAMP_RE = re.compile(r"\[(\d{2}):(\d{2})\.(\d{2,3})\](.*)")
# 메타데이터 태그: [ar:...], [ti:...] 등
_META_RE = re.compile(r"\[([a-z]+):([^\]]*)\]", re.IGNORECASE)


def parse_lrc(content: str) -> list[LrcLine]:
    """LRC 텍스트를 파싱해 타임스탬프순 LrcLine 리스트 반환"""
    lines = []
    for raw in content.splitlines():
        raw = raw.strip()
        m = _TIMESTAMP_RE.match(raw)
        if not m:
            continue
        minutes, seconds, sub, text = m.groups()
        ms = (int(minutes) * 60 + int(seconds)) * 1000
        # 2자리 → 센티초, 3자리 → 밀리초
        ms += int(sub) * 10 if len(sub) == 2 else int(sub)
        text = text.strip()
        lines.append(LrcLine(time_ms=ms, text=text))

    return sorted(lines, key=lambda l: l.time_ms)


def extract_meta(content: str) -> dict:
    """LRC 메타데이터 태그 추출"""
    meta = {}
    for m in _META_RE.finditer(content):
        meta[m.group(1).lower()] = m.group(2).strip()
    return meta
