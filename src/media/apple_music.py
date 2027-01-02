"""Apple Music의 Windows 앱이 곡 정보를 보내는 방식에 맞춤"""
import re

# 가수와 앨범 사이의 긴 줄표. 언어에 따라 짧은 줄표이거나, 글 방향을 정하는 보이지 않는 글자가 붙음
_DASHES = [re.compile(rf"\s[\u200e\u200f]*{dash}[\u200e\u200f]*\s") for dash in ("\u2014", "\u2013")]


def split_album(artist: str, album: str) -> tuple[str, str]:
    """(가수, 앨범). 앱은 가수 칸에 "가수 — 앨범"을 넣고 앨범 칸은 비워 보내므로, 그대로 두면 가사를 찾지 못함"""
    for dash in _DASHES:
        for found in dash.finditer(artist):
            name, rest = artist[:found.start()].strip(), artist[found.end():].strip()
            # 앨범을 따로 알려 왔는데 다르면 이름에 줄표가 들어 있는 가수
            if name and rest and album.strip() in ("", rest):
                return name, rest
    return artist, album
