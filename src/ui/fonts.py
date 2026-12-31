"""앱의 글꼴 — 프리텐다드(src/ui/fonts)를 앱에 넣어 어느 PC에서나 같은 모양으로 표시.

프리텐다드에는 한자가 없다. 가나와 한자의 글꼴이 한 줄에서 섞이지 않도록 일본어는 Windows의
일본어 글꼴로 표시한다 (for_text, 스타일시트에서는 script="ja").
"""
import logging
import re
from pathlib import Path

from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication

from src.i18n import I18n

DEFAULT = "Pretendard"
_FILES = Path(__file__).parent / "fonts"
_KANA = re.compile("[\u3041-\u30ff]")
# 앞의 글꼴에 없는 글자는 뒤의 글꼴로 표시. 한자는 언어마다 모양이 달라 순서가 중요함
_FAMILIES = (DEFAULT, "Malgun Gothic", "Yu Gothic UI")
_JAPANESE_FAMILIES = ("Yu Gothic UI", DEFAULT, "Malgun Gothic")

log = logging.getLogger(__name__)


def install(app: QApplication):
    """글꼴 파일을 읽어 앱의 기본 글꼴로 정함. 화면 언어를 바꾸면 그 언어에 맞춤"""
    for file in sorted(_FILES.glob("*.otf")):
        if QFontDatabase.addApplicationFont(str(file)) < 0:
            log.warning("글꼴을 읽지 못함: %s", file.name)   # Windows 글꼴로 표시됨

    def _apply():
        font = app.font()
        font.setFamilies(families(I18n.instance().current_language()))
        # 힌팅을 켜면 작은 글자에서 'ㅡ'가 사라져 '크'가 'ㅋ'처럼 보임
        font.setHintingPreference(QFont.PreferNoHinting)
        app.setFont(font)
    _apply()
    I18n.instance().language_changed.connect(_apply)


def families(language: str) -> list[str]:
    """화면 언어에 맞는 글꼴 순서"""
    return list(_JAPANESE_FAMILIES if language == "ja" else _FAMILIES)


def has_kana(text: str) -> bool:
    """일본어 글꼴로 표시할 글인지"""
    return bool(_KANA.search(text))


def chosen(font: QFont, family: str) -> QFont:
    """사용자가 고른 글꼴. 없는 글자는 기본 글꼴로 표시"""
    font = QFont(font)
    font.setFamilies([family, *font.families()])
    font.setHintingPreference(QFont.PreferDefaultHinting)
    return font


def for_text(font: QFont, text: str) -> QFont:
    """글에 맞는 글꼴. 가나가 있으면 크기와 굵기는 그대로 두고 일본어 글꼴로 바꿈"""
    if not has_kana(text):
        return font
    font = QFont(font)
    font.setFamilies(families("ja"))
    return font
