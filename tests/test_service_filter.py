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

    def _after_grace(self, title):
        """기다리는 시간이 지난 뒤의 판정"""
        self.assertEqual(self._decide(title)[0], Decision.PENDING)
        self.now += 3.1
        return self._decide(title)

    def test_youtube_hover_preview_is_blocked(self):
        """유튜브 목록에 마우스를 올려 재생된 미리 보기는 창 제목에 이름이 없어 곡으로 잡혔음"""
        for home in ("(11) YouTube — Mozilla Firefox", youtube("검색어")):
            with self.subTest(home):
                self.filter = self._make()
                self.windows = [IDLE, home]
                self.assertEqual(self._after_grace("Preview"), (Decision.BLOCK, sf.YOUTUBE))
                # 유튜브 뮤직에서 곡을 재생하는 중에도 마찬가지
                self.windows = [youtube_music("Song A"), home]
                self._decide("Song A")
                self.assertEqual(self._after_grace("Preview 2"), (Decision.BLOCK, sf.YOUTUBE))
        self.filter = self._make([sf.YOUTUBE_MUSIC, sf.YOUTUBE])   # 유튜브를 허용했으면 표시
        self.windows = [IDLE, home]
        self.assertEqual(self._after_grace("Preview"), (Decision.ALLOW, sf.YOUTUBE))

    def test_background_tab_after_music(self):
        """유튜브 뮤직을 확인한 적이 있으면, 유튜브 뮤직이 쉬는 동안 다른 탭의 재생은 차단"""
        self.windows = [youtube_music("Song A")]
        self._decide("Song A")
        self.windows = [IDLE]
        self.assertEqual(self._after_grace("Bg"), (Decision.BLOCK, sf.OTHER))

    def test_late_window_title_is_corrected(self):
        """창 제목이 늦게 바뀐 곡도 제목이 나오면 바로 허용"""
        self.windows = [youtube_music("Song A"), youtube("Vid")]
        self._decide("Song A")
        self.assertEqual(self._after_grace("Song B")[0], Decision.BLOCK)
        self.windows[0] = youtube_music("Song B")
        self.assertEqual(self._decide("Song B"), (Decision.ALLOW, sf.YOUTUBE_MUSIC))

    def test_unmatched_music_title_is_still_allowed(self):
        """유튜브 뮤직 창에 모르는 제목이 있으면 표기만 다른 같은 곡일 수 있으므로 허용"""
        self.windows = [youtube_music("Song A"), youtube("Vid")]
        self._decide("Song A")
        self.windows[0] = youtube_music("Song B (표기 다름)")
        self.assertEqual(self._after_grace("Song-B"), (Decision.ALLOW, sf.UNKNOWN))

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
