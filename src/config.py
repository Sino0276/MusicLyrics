"""앱 전체 설정을 dataclass로 관리하고 JSON으로 영속화"""
from dataclasses import dataclass, field, fields, asdict
from pathlib import Path
import json
import logging
import os
import shutil
import sys
import time

from src import protect
from src.i18n import system_language
from src.log import describe
from src.media.service_filter import DEFAULT_ALLOWED, SERVICES

log = logging.getLogger(__name__)

CONFIG_PATH = Path.home() / ".lyrics_overlay" / "config.json"

# 설정 파일이 깨졌을 때 한 일 (load_config가 정함). 앱이 뜬 뒤 사용자에게 알리는 데 사용
RESTORED = "restored"   # 사본으로 되살림
RESET = "reset"         # 사본도 없어 기본값으로 시작
recovery = ""
_unread_original = False   # 읽지 못한 설정 파일이 아직 제자리에 있는지


@dataclass
class HotkeyConfig:
    toggle_overlay: str = "ctrl+alt+l"
    lock_position: str = "ctrl+alt+k"
    increase_size: str = "ctrl+alt+="
    decrease_size: str = "ctrl+alt+-"
    offset_plus: str = "ctrl+alt+]"
    offset_minus: str = "ctrl+alt+["
    offset_reset: str = "ctrl+alt+\\"
    choose_lyrics: str = "ctrl+alt+p"


@dataclass
class ThemeConfig:
    """오버레이 색 (#rrggbb)"""
    highlight: str = "#00e676"      # 현재 줄
    text: str = "#e6edf3"           # 나머지 글자
    background: str = "#0d1117"
    background_opacity: int = 82    # 배경만의 불투명도(%). 창 전체는 OverlayConfig.opacity


@dataclass
class SavedTheme:
    """이름을 붙여 저장한 오버레이 모양"""
    theme: ThemeConfig = field(default_factory=ThemeConfig)
    font_family: str = ""
    font_weight: str = "current"


@dataclass
class OverlayConfig:
    x: int = 100
    y: int = 80
    width: int = 624
    height: int = 168               # 가사에 발음과 번역이 붙고 싱크 표시가 있어도 잘리지 않는 높이
    font_size: int = 18
    opacity: float = 0.88
    click_through: bool = True
    hide_when_paused: bool = False  # 일시정지하면 숨기고, 다시 재생하면 표시
    locked: bool = False
    # (레거시) 더 이상 사용하지 않음 — 기존 config.json 호환을 위해 필드만 유지. 모니터는 x, y로 정해짐
    monitor: int = 0
    show_prev_next: bool = True
    theme: ThemeConfig = field(default_factory=ThemeConfig)
    font_family: str = ""           # 비어 있으면 기본 글꼴
    font_weight: str = "current"    # regular: 모두 보통, current: 현재 줄만 굵게, bold: 모두 굵게
    line_animation: bool = True     # 줄이 바뀔 때 부드럽게 움직임
    animation_strength: int = 50    # 움직임의 강도 (1~100)
    edge_fade: bool = True          # 가사 위아래 끝을 흐리게
    line_gap: int = 24              # 줄과 줄 사이의 간격
    row_gap: int = 4                # 한 줄의 가사, 발음, 번역 사이의 간격
    emphasis: str = "tinted"        # 현재 줄의 색. tinted: 발음은 옅게, text: 가사만, all: 발음과 번역까지
    saved_themes: dict = field(default_factory=dict)   # 이름 → SavedTheme의 내용 (read_saved_theme로 읽음)


LYRICS_SOURCES = ("lrclib", "local", "netease")   # 가사를 찾는 곳 (기본 순서)


@dataclass
class LyricsConfig:
    # 소스 우선순위 (높은 것부터)
    source_priority: list = field(
        default_factory=lambda: list(LYRICS_SOURCES)
    )
    local_folder: str = ""
    use_local_folder: bool = False
    default_offset_ms: int = 0


@dataclass
class TranslationConfig:
    provider: str = "deepl"      # lyrics.translators.PROVIDERS의 키
    deepl_api_key: str = ""
    claude_api_key: str = ""
    claude_model: str = "sonnet"   # lyrics.translators.claude.MODELS의 키

    def api_key(self, provider: str) -> str:
        """서비스의 API 키. 키가 필요 없는 서비스는 빈 문자열"""
        return getattr(self, f"{provider}_api_key", "").strip()


@dataclass
class AppConfig:
    launch_on_startup: bool = False
    minimize_to_tray: bool = True
    language: str = "ko"
    welcome_done: bool = False   # 처음 실행 안내를 보았는지
    check_updates: bool = True   # 하루에 한 번 새 버전을 확인해 알림
    update_notified: str = ""    # 마지막으로 알린 새 버전. 같은 버전을 다시 알리지 않게 함
    # 가사를 표시할 서비스 (service_filter.SERVICES 중 선택)
    allowed_services: list = field(default_factory=lambda: list(DEFAULT_ALLOWED))
    # 저장할 때 있던 서비스. 그 뒤에 생긴 서비스만 켜고, 사용자가 끈 서비스는 그대로 두기 위함
    known_services: list = field(default_factory=lambda: list(SERVICES))
    overlay: OverlayConfig = field(default_factory=OverlayConfig)
    lyrics: LyricsConfig = field(default_factory=LyricsConfig)
    translation: TranslationConfig = field(default_factory=TranslationConfig)
    hotkeys: HotkeyConfig = field(default_factory=HotkeyConfig)
    # 트랙별 오프셋 캐시: {"artist::title": offset_ms}
    track_offsets: dict = field(default_factory=dict)
    # 플레이어가 이름을 바꿔 보낸 같은 곡: {"다른 이름의 식별자": 가사와 오프셋을 저장한 식별자}
    track_names: dict = field(default_factory=dict)


def _update_sources(priority: list) -> None:
    """저장된 소스 순서에서 이제 없는 소스를 빼고, 저장한 뒤에 생긴 소스를 끝에 넣음"""
    kept = [source for source in priority if source in LYRICS_SOURCES]
    priority[:] = kept + [source for source in LYRICS_SOURCES if source not in kept]


def _update_services(cfg: AppConfig) -> None:
    """저장한 뒤에 생긴 음악 서비스를 켬"""
    cfg.allowed_services += [service for service in DEFAULT_ALLOWED
                             if service not in cfg.known_services + cfg.allowed_services]
    cfg.known_services = list(SERVICES)


def _apply(target, data: dict) -> None:
    """저장된 값을 dataclass에 채움. 모르는 항목과 형식이 다른 값은 건너뛰고 기본값 유지"""
    for f in fields(target):
        if f.name not in data:
            continue
        value, default = data[f.name], getattr(target, f.name)
        if hasattr(default, "__dataclass_fields__"):
            if isinstance(value, dict):
                _apply(default, value)
        elif _same_kind(value, default):
            setattr(target, f.name, value)


def read_saved_theme(data) -> SavedTheme:
    """저장된 내 테마를 읽음. 잘못된 항목은 기본값"""
    saved = SavedTheme()
    if isinstance(data, dict):
        _apply(saved, data)
    return saved


def _same_kind(value, default) -> bool:
    """저장된 값을 기본값 자리에 넣을 수 있는지 (정수와 실수는 서로 허용)"""
    if isinstance(default, bool) or isinstance(value, bool):
        return isinstance(default, bool) and isinstance(value, bool)
    if isinstance(default, (int, float)):
        return isinstance(value, (int, float))
    return isinstance(value, type(default))


def _api_keys(data: dict):
    """저장할 데이터에서 비어 있지 않은 API 키의 (구역, 항목 이름)을 찾음"""
    for section in data.values():
        if isinstance(section, dict):
            for name, value in section.items():
                if name.endswith("_api_key") and value and isinstance(value, str):
                    yield section, name


def _decrypt_keys(data: dict) -> bool:
    """암호화된 API 키를 풀고, 암호화하지 않은 키가 있었는지 반환"""
    found_plain = False
    for section, name in _api_keys(data):
        if not protect.is_encrypted(section[name]):
            found_plain = True
            continue
        try:
            section[name] = protect.decrypt(section[name])
        except OSError:
            log.warning("저장된 %s를 풀 수 없어 비움 (다른 PC나 계정의 설정이면 다시 입력해야 함)", name)
            section[name] = ""
    return found_plain


def _backup_path() -> Path:
    """설정 파일의 사본. 저장할 때마다 함께 씀"""
    return CONFIG_PATH.with_suffix(".backup.json")


def _read(path: Path) -> dict:
    """설정 파일의 내용. 깨졌으면 ValueError, 다른 프로그램이 잠그는 등으로 끝내 읽지 못하면 OSError"""
    for wait in (0.1, 0.3, 0.6, None):
        try:
            text = path.read_text(encoding="utf-8")
            break
        except FileNotFoundError:
            raise
        except OSError:
            if wait is None:
                raise
            time.sleep(wait)   # 백신 등이 잠깐 잠근 것일 수 있음
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("설정 파일의 형식이 다름")
    return data


def _recover() -> dict | None:
    """읽을 수 없는 설정 파일을 따로 보관하고 사본의 내용으로 되살림. 사본도 읽을 수 없으면 None"""
    global recovery, _unread_original
    try:
        data = _read(_backup_path())
    except (OSError, ValueError):
        recovery = RESET
        log.warning("설정 파일을 읽을 수 없어 기본값으로 시작")
        _unread_original = True
        try:
            _keep_original()
        except OSError as e:
            log.warning("읽을 수 없는 설정 파일을 옮기지 못함: %s", describe(e))   # 저장하기 전에 다시 시도
        return None
    recovery = RESTORED
    log.warning("설정 파일을 읽을 수 없어 사본으로 되살림 (이전 파일은 config.broken.json)")
    try:
        # 도중에 꺼져도 처음 실행으로 보이지 않도록, 깨진 파일을 치우지 않고 바로 교체
        shutil.copyfile(CONFIG_PATH, CONFIG_PATH.with_suffix(".broken.json"))
        _write(CONFIG_PATH, _backup_path().read_text(encoding="utf-8"))
    except OSError:
        log.exception("되살린 설정을 저장하지 못함")   # 읽은 값으로 실행하고 다음에 저장할 때 다시 씀
    return data


def _keep_original():
    """읽지 못한 설정 파일을 따로 보관. 잠겼을 뿐 내용은 멀쩡할 수 있으므로, 보관하기 전에는 기본값으로 덮지 않음"""
    global _unread_original
    if _unread_original and CONFIG_PATH.exists():
        os.replace(CONFIG_PATH, CONFIG_PATH.with_suffix(".broken.json"))
        log.warning("읽을 수 없는 설정 파일을 config.broken.json으로 옮김")
    _unread_original = False


def load_config() -> AppConfig:
    """저장된 설정을 불러오고, 없으면(처음 실행) 기본값과 Windows의 언어. 깨졌으면 사본을 사용"""
    global recovery, _unread_original
    recovery, _unread_original = "", False
    cfg = AppConfig()
    data = None
    if CONFIG_PATH.exists():
        try:
            data = _read(CONFIG_PATH)
        except (OSError, ValueError):   # 내용이 깨졌거나, 디스크 오류 등으로 읽지 못함
            data = _recover()
    if data is None:
        cfg.language = system_language()
        return cfg
    found_plain = _decrypt_keys(data)
    cfg.welcome_done = True   # 이 항목이 없는 파일은 안내가 생기기 전부터 쓰던 것
    cfg.known_services = ["youtube_music", "spotify", "youtube", "other"]   # 이 항목이 생기기 전의 서비스
    _apply(cfg, data)
    _update_services(cfg)
    _update_sources(cfg.lyrics.source_priority)
    if found_plain:
        # 예전 버전이 그대로 저장한 키가 파일에 남지 않도록 바로 암호화해 저장
        try:
            save_config(cfg)
        except OSError:
            log.exception("API 키를 암호화해 저장하지 못함")
    return cfg


def save_config(cfg: AppConfig) -> None:
    """현재 설정을 JSON으로 저장 (API 키는 암호화). 파일이 깨졌을 때 쓸 사본도 같은 내용으로 저장"""
    _keep_original()
    data = asdict(cfg)
    for section, name in _api_keys(data):
        section[name] = protect.encrypt(section[name])
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, indent=2, ensure_ascii=False)
    _write(CONFIG_PATH, text)
    try:
        _write(_backup_path(), text)
    except OSError as e:
        log.warning("설정 파일의 사본을 저장하지 못함: %s", describe(e))


def _write(path: Path, text: str) -> None:
    """쓰는 도중 꺼져도 기존 파일이 깨지지 않도록, 디스크에 다 쓴 뒤 교체"""
    temp = path.with_suffix(".tmp")
    with open(temp, "w", encoding="utf-8") as file:
        file.write(text)
        file.flush()
        os.fsync(file.fileno())   # 정전이 나면 이름만 바뀌고 내용은 비어 있을 수 있음
    os.replace(temp, path)


def _startup_command() -> str:
    """Windows가 켜질 때 앱을 실행할 명령. 배포한 실행 파일이면 그 파일을, 아니면 main.py를 실행"""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    exe = Path(sys.executable).parent / "pythonw.exe"
    return f'"{exe}" "{Path(__file__).parent.parent / "main.py"}"'


_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_RUN_NAME = "LyricsOverlay"   # packaging/installer.iss의 RunValue와 같은 이름


def set_startup_registry(enabled: bool) -> None:
    """Windows 시작 프로그램 레지스트리 등록/해제"""
    if sys.platform != "win32":
        return
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, _RUN_NAME, 0, winreg.REG_SZ, _startup_command())
            else:
                try:
                    winreg.DeleteValue(key, _RUN_NAME)
                except FileNotFoundError:
                    pass
    except Exception:
        log.exception("시작 시 자동 실행 설정 실패")


def _registered_command() -> str:
    """자동 실행으로 등록된 명령. 없으면 빈 문자열"""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as key:
            return str(winreg.QueryValueEx(key, _RUN_NAME)[0])
    except FileNotFoundError:
        return ""


def repair_startup_registry(enabled: bool, installed: bool) -> None:
    """배포판을 시작할 때 자동 실행을 설정과 맞춤. zip에서 설치 파일로 옮기거나 다시 설치하면 등록이 어긋남.

    함께 쓰는 다른 폴더의 앱이 있으면 설치한 앱(installed)만 등록을 가져오고, main.py 등록은 그대로 둔다.
    """
    try:
        command = _registered_command()
        is_ours = command.lower() == _startup_command().lower()
        target = Path(command[1:].partition('"')[0] if command.startswith('"') else command)
        if not enabled:
            if is_ours:
                set_startup_registry(False)
        elif not command or not target.exists() or (
                installed and not is_ours and target.name.lower() == Path(sys.executable).name.lower()):
            set_startup_registry(True)
    except OSError:
        log.exception("자동 실행 등록을 확인하지 못함")
