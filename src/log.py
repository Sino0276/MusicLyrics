"""오류 기록 파일 (~/.lyrics_overlay/app.log).

앱은 콘솔 없이 실행되므로 문제의 원인을 여기에서 확인한다. 예외 문구에는 가사, API 키,
검색 주소가 섞일 수 있어 남기지 않고, 오류 종류와 코드 위치만 기록한다.
"""
import logging
import sys
import threading
import time
import traceback
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOG_PATH = Path.home() / ".lyrics_overlay" / "app.log"

_MAX_BYTES = 300_000       # 넘으면 app.log.1로 옮기고 새로 시작
_REPEAT_SEC = 600.0        # 같은 오류는 이 간격으로 한 번만 기록 (주기적으로 도는 코드의 오류가 쌓이지 않게 함)

_logger = logging.getLogger("src")   # 앱의 모든 모듈이 속한 기록


def describe(error: BaseException) -> str:
    """오류 종류와 HTTP 상태. 예외 문구는 가사나 키가 들어 있을 수 있어 제외"""
    status = getattr(getattr(error, "response", None), "status_code", None)
    return type(error).__name__ + (f" (HTTP {status})" if status else "")


class _Formatter(logging.Formatter):
    def formatException(self, exc_info) -> str:
        """코드 위치와 오류 종류만 남김"""
        _, error, tb = exc_info
        return "".join(traceback.format_tb(tb)) + describe(error)


class _RepeatFilter(logging.Filter):
    """같은 자리에서 되풀이되는 같은 내용을 걸러냄"""

    def __init__(self):
        super().__init__()
        self._last: dict[tuple, float] = {}

    def filter(self, record: logging.LogRecord) -> bool:
        error = record.exc_info[1] if record.exc_info else None
        # 처리되지 않은 오류는 기록하는 자리가 모두 같으므로, 오류까지 거쳐 온 자리로 구분
        path = frozenset((frame.f_code.co_filename, line)
                         for frame, line in traceback.walk_tb(error.__traceback__ if error else None))
        key = (record.name, record.lineno, record.getMessage(), type(error), path)
        now = time.monotonic()
        if now - self._last.get(key, float("-inf")) < _REPEAT_SEC:
            return False
        if len(self._last) > 500:
            self._last.clear()
        self._last[key] = now
        return True


def setup() -> None:
    """기록 파일을 열고, 처리되지 않은 오류도 기록하도록 연결. 파일을 열 수 없어도 앱은 실행"""
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            LOG_PATH, maxBytes=_MAX_BYTES, backupCount=1, encoding="utf-8")
    except OSError:
        return
    handler.setFormatter(_Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    handler.addFilter(_RepeatFilter())
    _logger.addHandler(handler)
    _logger.setLevel(logging.INFO)

    def _on_error(kind, error, tb):
        """메인 스레드와 Qt 슬롯의 처리되지 않은 오류"""
        _logger.error("처리되지 않은 오류", exc_info=(kind, error, tb))
        sys.__excepthook__(kind, error, tb)

    def _on_thread_error(args):
        if args.exc_value is not None:
            _logger.error("처리되지 않은 오류 (스레드)",
                          exc_info=(args.exc_type, args.exc_value, args.exc_traceback))

    sys.excepthook = _on_error
    threading.excepthook = _on_thread_error
