"""새 버전 확인과 업데이트.

깃허브의 최신 배포를 하루에 한 번 확인한다. 업데이트는 사용자가 누를 때만 시작하고, 받은 설치 파일이
깃허브가 알려 준 확인값과 같을 때만 실행한다. 설치 파일이 앱을 끝내고 파일을 바꾼 뒤 다시 켠다
(packaging/installer.iss). 설치 파일로 설치한 앱에서만 할 수 있고, zip으로 받은 앱에서는 배포 페이지를 연다.
"""
import ctypes
import hashlib
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import requests
from PySide6.QtCore import QObject, QTimer, Signal

from src import config
from src.log import describe
from src.version import VERSION

log = logging.getLogger(__name__)

_REPO = "Sino0276/MusicLyrics"
_API = f"https://api.github.com/repos/{_REPO}/releases/latest"
_PAGES = f"https://github.com/{_REPO}/releases/"   # 이 주소로 시작하는 파일과 페이지만 사용

_FIRST_CHECK_MS = 30_000        # 앱을 켠 직후의 가사 검색을 방해하지 않게 함
_TICK_MS = 3600_000             # 확인할 때가 됐는지 보는 간격. 인터넷이 안 됐으면 이때 다시 확인
_CHECK_SEC = 24 * 3600
_MAX_SIZE = 1024 ** 3           # 이보다 크면 잘못된 파일로 봄
_CHUNK = 256 * 1024

# 앱을 실행한 방법
SOURCE = "source"         # python main.py
PORTABLE = "portable"     # zip을 푼 폴더
INSTALLED = "installed"   # 설치 파일로 설치

# 상태
IDLE = "idle"
CHECKING = "checking"
LATEST = "latest"
CHECK_FAILED = "check_failed"
AVAILABLE = "available"
DOWNLOADING = "downloading"
INSTALLING = "installing"
UPDATE_FAILED = "update_failed"

_BUSY = (CHECKING, DOWNLOADING, INSTALLING)


@dataclass(frozen=True)
class Release:
    """깃허브에 올라온 배포"""
    version: str
    page: str
    setup_url: str = ""   # 설치 파일. 확인값이 없으면 믿을 수 없으므로 비움
    size: int = 0
    sha256: str = ""


def install_kind() -> str:
    """앱을 실행한 방법. 설치한 폴더에는 제거 프로그램이 있음"""
    if not getattr(sys, "frozen", False):
        return SOURCE
    return INSTALLED if any(Path(sys.executable).parent.glob("unins*.exe")) else PORTABLE


def parse_version(text: str) -> tuple[int, ...]:
    """v0.1.10 → (0, 1, 10). 끝의 0은 빼서 0.2와 0.2.0을 같게 봄. 다른 형식이면 ValueError"""
    if not re.fullmatch(r"v?\d+(\.\d+)*", text, re.ASCII):
        raise ValueError("버전 형식이 아님")
    numbers = [int(number) for number in text.removeprefix("v").split(".")]
    while numbers and numbers[-1] == 0:
        numbers.pop()
    return tuple(numbers)


def read_release(data: dict) -> Release:
    """깃허브의 응답에서 버전과 설치 파일을 찾음. 형식이 다르면 ValueError"""
    try:
        version, page = data["tag_name"].removeprefix("v"), data["html_url"]
        parse_version(version)
        if not page.startswith(_PAGES):
            raise ValueError("다른 저장소의 페이지")
        for asset in data["assets"]:
            digest = re.fullmatch(r"sha256:([0-9a-f]{64})", asset.get("digest") or "")
            if (asset["name"] == f"LyricsOverlay-{version}-setup.exe" and digest
                    and asset["browser_download_url"].startswith(f"{_PAGES}download/")
                    and 0 < asset["size"] <= _MAX_SIZE):
                return Release(version, page, asset["browser_download_url"], asset["size"], digest[1])
        return Release(version, page)
    except (AttributeError, KeyError, TypeError) as e:
        raise ValueError("모르는 형식의 응답") from e


def _download_folder() -> Path:
    return config.CONFIG_PATH.parent / "update"


def _remove_downloads():
    """이전에 받은 설치 파일을 지움. 아직 실행 중이면 다음에 지움"""
    shutil.rmtree(_download_folder(), ignore_errors=True)


def _run_setup(setup: Path) -> subprocess.Popen:
    """설치 파일을 진행 상황만 보이게 실행. 이 앱이 끝난 뒤에도 계속 실행됨.

    /NOCANCEL: 파일을 바꾸는 도중에 취소하면 앱의 일부가 사라지므로 취소할 수 없게 함
    """
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.SetDllDirectoryW.argtypes = (ctypes.c_wchar_p,)
    # 실행 파일(PyInstaller)이 정해 둔 라이브러리 폴더와 환경 변수가 설치 파일과 새 앱으로 이어지지 않게 함
    kernel32.SetDllDirectoryW(None)
    try:
        return subprocess.Popen(
            [setup, "/SILENT", "/NOCANCEL", "/NORESTART", "/UPDATE=1", f"/DIR={Path(sys.executable).parent}"],
            cwd=setup.parent, env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"})
    finally:
        kernel32.SetDllDirectoryW(getattr(sys, "_MEIPASS", None))


class Updater(QObject):
    """새 버전을 확인하고 설치 파일을 실행. 오래 걸리는 일은 모두 다른 스레드에서 함"""

    changed = Signal()     # state, progress가 바뀜
    found = Signal(str)    # 스스로 확인하다가 새 버전을 찾음 (버전)
    failed = Signal()      # 업데이트하지 못함

    # 다른 스레드의 결과
    _checked = Signal(object, bool)   # Release 또는 오류, 스스로 확인한 것인지
    _progressed = Signal(int)
    _stopped = Signal()               # 받지 못했거나, 설치 파일이 앱을 끝내지 못하고 끝남
    _started = Signal()               # 설치 파일을 실행함

    def __init__(self, cfg: config.AppConfig, parent=None):
        super().__init__(parent)
        self._cfg = cfg
        self.kind = install_kind()
        self.state = IDLE
        self.release: Release | None = None   # 지금보다 새 버전
        self.progress = 0                     # 내려받은 비율 (%)
        self._checked_at: float | None = None
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._checked.connect(self._on_checked)
        self._progressed.connect(self._on_progressed)
        self._stopped.connect(self._on_stopped)
        self._started.connect(lambda: self._set(INSTALLING))

    def start(self):
        """스스로 확인하기 시작. 직접 실행한 소스 코드는 업데이트할 수 없으므로 확인하지 않음"""
        if self.kind != SOURCE:
            self._timer.start(_FIRST_CHECK_MS)

    def is_busy(self) -> bool:
        return self.state in _BUSY

    def can_install(self) -> bool:
        """앱에서 바로 업데이트할 수 있는지. 아니면 배포 페이지를 열어야 함"""
        return self.kind == INSTALLED and self.release is not None and bool(self.release.setup_url)

    # ── 확인 ─────────────────────────────────────────────────────────────

    def _tick(self):
        """설정에서 켜 두었고 하루가 지났으면 확인"""
        self._timer.setInterval(_TICK_MS)
        if self.is_busy():
            return
        _remove_downloads()
        due = self._checked_at is None or time.monotonic() - self._checked_at >= _CHECK_SEC
        if self._cfg.check_updates and due:
            self.check(by_user=False)

    def check(self, by_user: bool = True):
        """최신 버전을 확인"""
        if self.is_busy():
            return
        self._set(CHECKING)
        threading.Thread(target=self._fetch_latest, args=(not by_user,), daemon=True).start()

    def _fetch_latest(self, automatic: bool):
        try:
            response = requests.get(_API, timeout=10, headers={
                "Accept": "application/vnd.github+json", "User-Agent": "LyricsOverlay"})
            response.raise_for_status()
            result = read_release(response.json())
        except (OSError, ValueError) as e:   # requests의 오류는 OSError
            result = e
        self._checked.emit(result, automatic)

    def _on_checked(self, result: Release | Exception, automatic: bool):
        if isinstance(result, Exception):
            log.warning("새 버전을 확인하지 못함: %s", describe(result))
            self._set(AVAILABLE if self.release else CHECK_FAILED)   # 전에 찾은 새 버전은 그대로 둠
            return
        self._checked_at = time.monotonic()
        is_new = parse_version(result.version) > parse_version(VERSION)
        self.release = result if is_new else None
        self._set(AVAILABLE if is_new else LATEST)
        if is_new and automatic:
            self.found.emit(result.version)

    # ── 업데이트 ─────────────────────────────────────────────────────────

    def install(self):
        """새 버전의 설치 파일을 받아 실행. 잠시 뒤 설치 파일이 이 앱을 끝냄"""
        if self.is_busy() or not self.can_install():
            return
        self.progress = 0
        self._set(DOWNLOADING)
        threading.Thread(target=self._download_and_run, args=(self.release,), daemon=True).start()

    def _download_and_run(self, release: Release):
        try:
            setup = self._download(release)
            process = _run_setup(setup)
        except (OSError, ValueError) as e:   # 백신이 막은 것도 OSError
            log.warning("업데이트하지 못함: %s", describe(e))
            self._stopped.emit()
            return
        log.info("%s 버전 설치 시작", release.version)
        self._started.emit()
        code = process.wait()   # 정상이면 그 전에 이 앱이 끝남
        log.warning("설치가 끝나지 않음 (코드 %d)", code)
        self._stopped.emit()

    def _download(self, release: Release) -> Path:
        """설치 파일을 받음. 크기나 확인값이 다르면 지우고 ValueError"""
        _remove_downloads()
        folder = _download_folder()
        folder.mkdir(parents=True, exist_ok=True)
        setup = folder / f"LyricsOverlay-{release.version}-setup.exe"
        digest, received, percent = hashlib.sha256(), 0, 0
        try:
            with requests.get(release.setup_url, stream=True, timeout=30,
                              headers={"User-Agent": "LyricsOverlay"}) as response, setup.open("wb") as file:
                response.raise_for_status()
                for chunk in response.iter_content(_CHUNK):
                    received += len(chunk)
                    if received > release.size:
                        break
                    file.write(chunk)
                    digest.update(chunk)
                    if received * 100 // release.size > percent:
                        percent = received * 100 // release.size
                        self._progressed.emit(percent)
            if received != release.size or digest.hexdigest() != release.sha256:
                raise ValueError("받은 파일이 배포한 파일과 다름")
        except BaseException:
            _remove_downloads()
            raise
        return setup

    def _on_progressed(self, percent: int):
        self.progress = percent
        self.changed.emit()

    def _on_stopped(self):
        self._set(UPDATE_FAILED)
        self.failed.emit()

    def _set(self, state: str):
        self.state = state
        self.changed.emit()
