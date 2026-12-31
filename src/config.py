"""앱 전체 설정을 dataclass로 관리하고 JSON으로 영속화"""
from dataclasses import dataclass, field, fields, asdict
from pathlib import Path
import json
import logging
import os
import sys

from src import protect
from src.i18n import system_language
from src.media.service_filter import DEFAULT_ALLOWED

log = logging.getLogger(__name__)

CONFIG_PATH = Path.home() / ".lyrics_overlay" / "config.json"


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
    height: int = 128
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
    saved_themes: dict = field(default_factory=dict)   # 이름 → SavedTheme의 내용 (read_saved_theme로 읽음)


@dataclass
class LyricsConfig:
    # 소스 우선순위 (높은 것부터)
    source_priority: list = field(
        default_factory=lambda: ["lrclib", "local", "musixmatch", "netease", "genius", "azlyrics"]
    )
    local_folder: str = ""
    use_local_folder: bool = False
    default_offset_ms: int = 0
    genius_api_key: str = ""


@dataclass
class TranslationConfig:
    provider: str = "deepl"      # lyrics.translators.PROVIDERS의 키
    deepl_api_key: str = ""
    claude_api_key: str = ""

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
    overlay: OverlayConfig = field(default_factory=OverlayConfig)
    lyrics: LyricsConfig = field(default_factory=LyricsConfig)
    translation: TranslationConfig = field(default_factory=TranslationConfig)
    hotkeys: HotkeyConfig = field(default_factory=HotkeyConfig)
    # 트랙별 오프셋 캐시: {"artist::title": offset_ms}
    track_offsets: dict = field(default_factory=dict)
    # 플레이어가 이름을 바꿔 보낸 같은 곡: {"다른 이름의 식별자": 가사와 오프셋을 저장한 식별자}
    track_names: dict = field(default_factory=dict)


def _migrate_source_priority(priority: list) -> None:
    """기존 저장 config에 없는 신규 소스를 적절한 위치에 삽입"""
    # musixmatch: genius 앞에 삽입 (없으면 리스트 끝에)
    if "musixmatch" not in priority:
        idx = priority.index("genius") if "genius" in priority else len(priority)
        priority.insert(idx, "musixmatch")
    # netease: musixmatch 뒤에 삽입 (싱크 소스끼리 모음). musixmatch 없으면 genius 앞, 그것도 없으면 끝
    if "netease" not in priority:
        if "musixmatch" in priority:
            idx = priority.index("musixmatch") + 1
        elif "genius" in priority:
            idx = priority.index("genius")
        else:
            idx = len(priority)
        priority.insert(idx, "netease")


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


def load_config() -> AppConfig:
    """저장된 설정을 불러오고, 없으면(처음 실행) 기본값과 Windows의 언어"""
    cfg = AppConfig()
    if not CONFIG_PATH.exists():
        cfg.language = system_language()
        return cfg
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("설정 파일의 형식이 다름")
    except ValueError:
        log.warning("설정 파일을 읽을 수 없어 기본값으로 시작 (이전 파일은 config.broken.json)")
        # 읽을 수 없는 파일은 기본값으로 덮어쓰지 않도록 따로 보관
        os.replace(CONFIG_PATH, CONFIG_PATH.with_suffix(".broken.json"))
        return cfg
    found_plain = _decrypt_keys(data)
    cfg.welcome_done = True   # 이 항목이 없는 파일은 안내가 생기기 전부터 쓰던 것
    _apply(cfg, data)
    # 신규 소스가 기존 저장 config에 없을 경우 적절한 위치에 삽입
    _migrate_source_priority(cfg.lyrics.source_priority)
    if found_plain:
        # 예전 버전이 그대로 저장한 키가 파일에 남지 않도록 바로 암호화해 저장
        try:
            save_config(cfg)
        except OSError:
            log.exception("API 키를 암호화해 저장하지 못함")
    return cfg


def save_config(cfg: AppConfig) -> None:
    """현재 설정을 JSON으로 저장 (API 키는 암호화). 쓰는 도중 꺼져도 기존 파일이 깨지지 않도록 다 쓴 뒤 교체"""
    data = asdict(cfg)
    for section, name in _api_keys(data):
        section[name] = protect.encrypt(section[name])
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    temp = CONFIG_PATH.with_suffix(".tmp")
    temp.write_text(
        json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    os.replace(temp, CONFIG_PATH)


def _startup_command() -> str:
    """Windows가 켜질 때 앱을 실행할 명령. 배포한 실행 파일이면 그 파일을, 아니면 main.py를 실행"""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    exe = Path(sys.executable).parent / "pythonw.exe"
    return f'"{exe}" "{Path(__file__).parent.parent / "main.py"}"'


def set_startup_registry(enabled: bool) -> None:
    """Windows 시작 프로그램 레지스트리 등록/해제"""
    if sys.platform != "win32":
        return
    import winreg
    key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
    app_name = "LyricsOverlay"
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE)
        if enabled:
            winreg.SetValueEx(key, app_name, 0, winreg.REG_SZ, _startup_command())
        else:
            try:
                winreg.DeleteValue(key, app_name)
            except FileNotFoundError:
                pass
        winreg.CloseKey(key)
    except Exception:
        log.exception("시작 시 자동 실행 설정 실패")
