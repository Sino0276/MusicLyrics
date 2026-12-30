"""자동 테스트. 프로젝트 루트에서 `python -m unittest`로 실행.

어떤 테스트도 사용자의 설정·가사 캐시를 건드리거나 인터넷에 접속하지 않도록,
테스트 모듈을 불러오기 전에 여기에서 경로를 임시 폴더로 바꾸고 접속을 막는다.
"""
import logging
import os
import socket
import tempfile
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")

from src import config, log
from src.lyrics import cache

_temp_dir = tempfile.TemporaryDirectory(prefix="musiclyrics-test-", ignore_cleanup_errors=True)
TEMP = Path(_temp_dir.name)
config.CONFIG_PATH = TEMP / "config.json"
cache.CACHE_PATH = TEMP / "cache.db"
log.LOG_PATH = TEMP / "app.log"
os.environ["LOCALAPPDATA"] = str(TEMP)   # syncedlyrics가 받은 토큰을 저장하는 곳. 가짜 토큰이 앱에서 쓰이지 않게 함
logging.getLogger("src").addHandler(logging.NullHandler())   # 일부러 낸 오류를 화면에 출력하지 않음


def _blocked(host, *_args, **_kwargs):
    raise OSError(f"테스트 중 인터넷 접속 시도: {host}")


socket.getaddrinfo = _blocked
