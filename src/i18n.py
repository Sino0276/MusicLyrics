"""다국어 지원 — 싱글톤 I18n + 전역 tr() 함수.

언어 변경 시 language_changed 시그널을 발행하고,
각 UI 컴포넌트가 이를 수신해 텍스트를 재설정한다.
"""
import json
import logging
from pathlib import Path
from PySide6.QtCore import QCoreApplication, QLibraryInfo, QLocale, QObject, QTranslator, Signal

log = logging.getLogger(__name__)

_LOCALES_DIR = Path(__file__).parent.parent / "locales"

LANGUAGES = {"ko": "한국어", "en": "English", "ja": "日本語"}


def system_language() -> str:
    """Windows의 표시 언어. 지원하지 않는 언어면 영어"""
    code = QLocale.system().uiLanguages()[0].split("-")[0]
    return code if code in LANGUAGES else "en"


class I18n(QObject):
    language_changed = Signal()

    _instance: "I18n | None" = None

    def __init__(self):
        super().__init__()
        self._lang = "ko"
        self._strings: dict = {}
        self._qt_translator = QTranslator(self)   # 색 고르기, 예/아니요 같은 Qt 기본 창의 문구
        self._load("ko")

    @classmethod
    def instance(cls) -> "I18n":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def set_language(self, lang: str) -> None:
        """언어 코드(ko/en/ja)로 전환하고 UI 갱신 시그널 발행"""
        if lang == self._lang:
            return
        self._lang = lang
        self._load(lang)
        self.language_changed.emit()

    def current_language(self) -> str:
        return self._lang

    def tr(self, key: str, **kwargs) -> str:
        """키로 번역 문자열 반환. 포맷 인자 지원 ({source} 등)"""
        text = self._strings.get(key, key)
        return text.format(**kwargs) if kwargs else text

    def _load(self, lang: str) -> None:
        """앱과 Qt 기본 창의 문구를 불러옴"""
        self._qt_translator.load(f"qtbase_{lang}", QLibraryInfo.path(QLibraryInfo.TranslationsPath))
        if QCoreApplication.instance():
            QCoreApplication.installTranslator(self._qt_translator)
        path = _LOCALES_DIR / f"{lang}.json"
        if not path.exists():
            path = _LOCALES_DIR / "ko.json"
        try:
            self._strings = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            log.exception("문구 파일을 읽을 수 없음")
            self._strings = {}


def tr(key: str, **kwargs) -> str:
    """어디서든 사용 가능한 번역 함수"""
    return I18n.instance().tr(key, **kwargs)
