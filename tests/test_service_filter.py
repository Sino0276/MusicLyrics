"""재생 서비스 구분과 허용 목록"""
import unittest

from src.media import service_filter as sf
from src.media.service_filter import Decision, ServiceFilter

FIREFOX = "308046B0AF4A39CB"   # Firefox의 앱 ID는 설치 경로 해시
IDLE = "YouTube Music — YouTube Music — Mozilla Firefox"


def youtube(title: str) -> str:
    return f"{title} - YouTube — Mozilla Firefox"


def youtube_music(title: str) -> str:
    return f"{title} | YouTube Music — YouTube Music — Mozilla Firefox"


class ServiceFilterTest(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.windows: list[str] = []
        self.filter = self._make()

    def _make(self, allowed=sf.DEFAULT_ALLOWED) -> ServiceFilter:
        return ServiceFilter(allowed, lambda: list(self.windows), lambda: self.now)

    def _decide(self, title, playing=True, app_id=FIREFOX):
        return self.filter.decide(app_id, title, "x", playing)

    def test_youtube_music_window(self):
        self.windows = [youtube_music("Song A")]
        self.assertEqual(self._decide("Song A"), (Decision.ALLOW, sf.YOUTUBE_MUSIC))
        # 일시정지하면 창 제목에서 곡명이 사라져도 판정 유지
        self.windows = [IDLE]
        self.assertEqual(self._decide("Song A", False), (Decision.ALLOW, sf.YOUTUBE_MUSIC))

    def test_youtube_is_blocked(self):
        self.windows = [IDLE, youtube("Vid")]
        self.assertEqual(self._decide("Vid"), (Decision.BLOCK, sf.YOUTUBE))
        # 다른 탭으로 옮긴 뒤에도 유지
        self.windows = [IDLE, youtube("Other")]
        self.assertEqual(self._decide("Vid"), (Decision.BLOCK, sf.YOUTUBE))

    def test_unidentified_is_allowed_after_grace(self):
        """구분할 수 없으면 잠시 기다린 뒤 허용하고, 나중에 확인되면 바로잡음"""
        self.windows = [IDLE]
        self.assertEqual(self._decide("New"), (Decision.PENDING, sf.UNKNOWN))
        self.now = 3.1
        self.assertEqual(self._decide("New"), (Decision.ALLOW, sf.UNKNOWN))
        self.windows = [youtube_music("New")]
        self.assertEqual(self._decide("New"), (Decision.ALLOW, sf.YOUTUBE_MUSIC))

    def test_other_apps(self):
        self.assertEqual(self._decide("Bg"), (Decision.BLOCK, sf.OTHER))   # 유튜브 뮤직 창 없음
        self.assertEqual(self._decide("s", app_id="SpotifyAB.SpotifyMusic_z!Spotify"),
                         (Decision.ALLOW, sf.SPOTIFY))
        self.assertEqual(self._decide("s", app_id="vlc.exe"), (Decision.BLOCK, sf.OTHER))

    def test_no_need_to_identify(self):
        """브라우저 서비스를 전부 허용하거나 전부 막으면 기다리지 않음"""
        self.windows = [IDLE]
        self.filter = self._make(sf.SERVICES)
        self.assertEqual(self._decide("q")[0], Decision.ALLOW)
        self.filter = self._make([sf.SPOTIFY])
        self.assertEqual(self._decide("q")[0], Decision.BLOCK)


if __name__ == "__main__":
    unittest.main()
