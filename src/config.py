"""앱 전체 설정을 dataclass로 관리하고 JSON으로 영속화"""
from dataclasses import dataclass, field, asdict
from pathlib import Path
import json
import sys

from src.media.service_filter import DEFAULT_ALLOWED

CONFIG_PATH = Path.home() / ".lyrics_overlay" / "config.json"


@dataclass
class HotkeyConfig:
    toggle_overlay: str = "ctrl+alt+l"
    lock_position: str = "ctrl+alt+k"
    increase_size: str = "ctrl+alt+="
    decrease_size: str = "ctrl+alt+-"
    offset_plus: str = "ctrl+alt+]"
    offset_minus: str = "ctrl+alt+["


@dataclass
class OverlayConfig:
    x: int = 100
    y: int = 80
    width: int = 620
    height: int = 130
    font_size: int = 18
    opacity: float = 0.88
    click_through: bool = True
    locked: bool = False
    monitor: int = 0
    # (레거시) 더 이상 사용하지 않음 — 기존 config.json 호환을 위해 필드만 유지
    show_prev_next: bool = True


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
    # 가사를 표시할 서비스 (service_filter.SERVICES 중 선택)
    allowed_services: list = field(default_factory=lambda: list(DEFAULT_ALLOWED))
    overlay: OverlayConfig = field(default_factory=OverlayConfig)
    lyrics: LyricsConfig = field(default_factory=LyricsConfig)
    translation: TranslationConfig = field(default_factory=TranslationConfig)
    hotkeys: HotkeyConfig = field(default_factory=HotkeyConfig)
    # 트랙별 오프셋 캐시: {"artist::title": offset_ms}
    track_offsets: dict = field(default_factory=dict)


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


def load_config() -> AppConfig:
    """저장된 설정을 불러오고, 없으면 기본값 반환"""
    if not CONFIG_PATH.exists():
        return AppConfig()
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        cfg = AppConfig()
        if "overlay" in data:
            cfg.overlay = OverlayConfig(**data.pop("overlay"))
        if "lyrics" in data:
            cfg.lyrics = LyricsConfig(**data.pop("lyrics"))
        if "translation" in data:
            cfg.translation = TranslationConfig(**data.pop("translation"))
        if "hotkeys" in data:
            cfg.hotkeys = HotkeyConfig(**data.pop("hotkeys"))
        for k, v in data.items():
            if hasattr(cfg, k):
                setattr(cfg, k, v)
        # 신규 소스가 기존 저장 config에 없을 경우 적절한 위치에 삽입
        _migrate_source_priority(cfg.lyrics.source_priority)
        return cfg
    except Exception:
        return AppConfig()


def save_config(cfg: AppConfig) -> None:
    """현재 설정을 JSON으로 저장"""
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(
        json.dumps(asdict(cfg), indent=2, ensure_ascii=False), encoding="utf-8"
    )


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
            exe = str(Path(sys.executable).parent / "pythonw.exe")
            script = str(Path(__file__).parent.parent / "main.py")
            winreg.SetValueEx(key, app_name, 0, winreg.REG_SZ, f'"{exe}" "{script}"')
        else:
            try:
                winreg.DeleteValue(key, app_name)
            except FileNotFoundError:
                pass
        winreg.CloseKey(key)
    except Exception:
        pass
