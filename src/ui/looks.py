"""오버레이 모양 고르기 — 기본 테마와 내 테마의 목록, 적용. 테마 화면과 트레이 메뉴가 함께 사용"""
from dataclasses import dataclass, fields, replace

from src.config import OverlayConfig, SavedTheme, ThemeConfig, read_saved_theme
from src.i18n import tr
from src.ui.overlay_colors import PRESETS


@dataclass
class Choice:
    """고를 수 있는 모양 하나"""
    title: str
    look: SavedTheme
    is_saved: bool   # 내 테마. 기본 테마는 색만 바꾸고 글꼴은 그대로 둠


def choices(cfg: OverlayConfig) -> list[Choice]:
    """기본 테마, 내 테마 순서의 목록"""
    presets = [Choice(tr(f"theme_{name}"), SavedTheme(theme), False) for name, theme in PRESETS.items()]
    return presets + [Choice(name, read_saved_theme(data), True) for name, data in cfg.saved_themes.items()]


def current_look(cfg: OverlayConfig) -> SavedTheme:
    """현재 모양 (색, 글꼴, 굵기)"""
    return SavedTheme(replace(cfg.theme), cfg.font_family, cfg.font_weight)


def selected(cfg: OverlayConfig, items: list[Choice]) -> list[bool]:
    """항목마다 지금 쓰는 모양인지. 내 테마와 같으면 색이 같은 기본 테마는 제외"""
    look = current_look(cfg)
    saved = [item.is_saved and item.look == look for item in items]
    if any(saved):
        return saved
    return [not item.is_saved and item.look.theme == look.theme for item in items]


def use(cfg: OverlayConfig, choice: Choice):
    """고른 모양을 설정에 반영"""
    if choice.is_saved:
        cfg.font_family, cfg.font_weight = choice.look.font_family, choice.look.font_weight
    for f in fields(ThemeConfig):
        setattr(cfg.theme, f.name, getattr(choice.look.theme, f.name))
