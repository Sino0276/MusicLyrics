"""LRC 형식 파싱: 타임스탬프 + 가사 텍스트.

표준은 [mm:ss.xx]지만 소스에 따라 [mm:ss:xx], [mm:ss], 한 줄에 여러 시각을 적은 형식도 온다.
"""
import re
from dataclasses import dataclass
from typing import Optional


@dataclass
class LrcLine:
    time_ms: int
    text: str


# 줄 맨 앞의 시각 하나 — 소수부는 없을 수도 있고 콜론으로 구분되기도 함
_TIMESTAMP_RE = re.compile(r"\s*\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]")
# 표준 형식. 다른 형식은 초 단위로 거칠게 맞춘 가사가 많음
_STANDARD_RE = re.compile(r"\s*\[\d{2}:\d{2}\.\d{2,3}\]")
# 메타데이터 태그: [ar:...], [ti:...] 등
_META_RE = re.compile(r"\[([a-z]+):([^\]]*)\]", re.IGNORECASE)


def parse_lrc(content: str) -> list[LrcLine]:
    """LRC 텍스트를 파싱해 타임스탬프순 LrcLine 리스트 반환"""
    lines = []
    for raw in content.removeprefix("\ufeff").splitlines():
        # 반복되는 가사는 [00:10.00][00:40.00]처럼 시각이 여러 개일 수 있음
        times = []
        while m := _TIMESTAMP_RE.match(raw):
            times.append(_to_ms(*m.groups()))
            raw = raw[m.end():]
        lines += [LrcLine(time_ms=ms, text=raw.strip()) for ms in times]

    return sorted(lines, key=lambda l: l.time_ms)


def _to_ms(minutes: str, seconds: str, fraction: Optional[str]) -> int:
    """시각을 밀리초로 변환. 소수부는 자릿수에 맞게 해석 (5 → 500, 05 → 50, 005 → 5)"""
    ms = int((fraction or "0").ljust(3, "0"))
    return (int(minutes) * 60 + int(seconds)) * 1000 + ms


def sync_quality(content: str) -> int:
    """싱크 가사의 품질: 2 표준 형식, 1 그 외 형식, 0 싱크 가사가 아님"""
    if not any(line.text for line in parse_lrc(content)):
        return 0
    timed = [raw for raw in content.splitlines() if _TIMESTAMP_RE.match(raw)]
    standard = sum(bool(_STANDARD_RE.match(raw)) for raw in timed)
    return 2 if standard * 2 >= len(timed) else 1


def without_tags(content: str) -> str:
    """시각과 [ar:…] 같은 정보를 뺀 글. 시각이 없는 LRC를 싱크 없는 가사로 쓰기 위함"""
    lines = []
    for raw in content.removeprefix("\ufeff").splitlines():
        while m := _TIMESTAMP_RE.match(raw):
            raw = raw[m.end():]
        lines.append("" if _META_RE.fullmatch(raw.strip()) else raw.strip())
    return "\n".join(lines).strip()


def extract_meta(content: str) -> dict:
    """LRC 메타데이터 태그 추출"""
    meta = {}
    for m in _META_RE.finditer(content):
        meta[m.group(1).lower()] = m.group(2).strip()
    return meta
