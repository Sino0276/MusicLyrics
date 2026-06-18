"""미디어 감지 계층의 공유 데이터 타입"""
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class TrackInfo:
    title: str
    artist: str
    album: str = ""
    duration: float = 0.0   # 초
    thumbnail_data: Optional[bytes] = field(default=None, repr=False)

    def track_id(self) -> str:
        """캐시 키로 사용하는 정규화된 식별자"""
        return f"{self.artist.lower().strip()}::{self.title.lower().strip()}"

    def is_valid(self) -> bool:
        return bool(self.title and self.artist)
