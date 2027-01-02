"""미디어 감지 계층의 공유 데이터 타입"""
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


class RepeatMode(Enum):
    OFF = "off"
    ALL = "all"     # 재생 목록 전체
    ONE = "one"     # 한 곡


@dataclass(frozen=True)
class PlaybackControls:
    """플레이어가 지금 받아 주는 조작. 곡이나 광고에 따라 달라짐"""
    toggle: bool = False     # 재생과 일시정지
    previous: bool = False
    next: bool = False
    repeat: bool = False     # 한 곡 반복. 플레이어의 반복 기능이나 재생 위치 옮기기가 필요
    repeat_all: bool = False # 전체 반복. 플레이어의 반복 기능이 필요


@dataclass
class TrackInfo:
    title: str
    artist: str
    album: str = ""
    duration: float = 0.0   # 초
    thumbnail_data: Optional[bytes] = field(default=None, repr=False)
    known_id: str = ""      # 다른 이름으로 이미 저장한 곡이면 그 식별자

    def name_id(self) -> str:
        """지금 이름으로 만든 식별자"""
        return f"{self.artist.lower().strip()}::{self.title.lower().strip()}"

    def track_id(self) -> str:
        """캐시 키로 사용하는 정규화된 식별자"""
        return self.known_id or self.name_id()

    @classmethod
    def from_track_id(cls, track_id: str) -> "TrackInfo":
        """저장된 식별자로 곡 정보를 만듦 (재생 중이 아닌 곡 — 길이와 원래 대소문자는 알 수 없음)"""
        artist, _, title = track_id.partition("::")
        return cls(title=title, artist=artist)

    def is_valid(self) -> bool:
        return bool(self.title and self.artist)
