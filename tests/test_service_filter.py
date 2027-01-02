"""재생 서비스 구분과 허용 목록"""
import unittest

from src.media import service_filter as sf
from src.media.service_filter import BrowserWindow, Decision, ServiceFilter

FIREFOX = "308046B0AF4A39CB"   # Firefox의 앱 ID는 설치 경로 해시
IDLE = "YouTube Music — YouTube Music — Mozilla Firefox"
FLO_WINDOW = "FLO - 팬이 되는 순간, FLO — Mozilla Firefox"


def browser_windows(titles: list[str], shared_process=False) -> list[BrowserWindow]:
    """창 제목 → 창 목록. 유튜브 뮤직 앱(PWA)은 다른 창과 프로세스가 다름"""
    return [BrowserWindow(t, 1 if shared_process or "YouTube Music" not in t else 2) for t in titles]


class Session:
    """재생 세션을 구분하는 객체"""


def youtube(title: str) -> str:
    return f"{title} - YouTube — Mozilla Firefox"


def youtube_music(title: str) -> str:
    return f"{title} | YouTube Music — YouTube Music — Mozilla Firefox"


class ServiceFilterTest(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.windows: list[str] = []
        self.shared_process = False
        self.filter = self._make()

    def _make(self, allowed=sf.DEFAULT_ALLOWED) -> ServiceFilter:
        return ServiceFilter(
            allowed, lambda _app: browser_windows(self.windows, self.shared_process), lambda: self.now)

    def _decide(self, title, playing=True, app_id=FIREFOX, session=None):
        return self.filter.decide(app_id, title, "x", playing, session)

    def test_youtube_music_window(self):
        self.windows = [youtube_music("Song A")]
        self.assertEqual(self._decide("Song A"), (Decision.ALLOW, sf.YOUTUBE_MUSIC))
        # 일시정지하면 창 제목에서 곡명이 사라져도 판정 유지
        self.windows = [IDLE]
        self.assertEqual(self._decide("Song A", False), (Decision.ALLOW, sf.YOUTUBE_MUSIC))

    def test_dia_browser(self):
        """Dia의 앱 ID를 몰라 유튜브가 모두 기타로 잡혔음"""
        dia = "TheBrowserCompany.Dia_ttt1ap7aakyb4!App"
        self.filter = self._make([sf.YOUTUBE])
        self.windows = ["Vid - YouTube - Dia"]
        self.assertEqual(self._decide("Vid", app_id=dia), (Decision.ALLOW, sf.YOUTUBE))
        self.windows = ["(3) Next - YouTube"]
        self.assertEqual(self._decide("Next", app_id=dia), (Decision.ALLOW, sf.YOUTUBE))
        self.windows = ["다른 사이트 - Dia"]
        self.assertEqual(self._decide("Vid", app_id=dia), (Decision.ALLOW, sf.YOUTUBE))   # 다른 탭으로 옮김
        self.assertEqual(self._decide("Next 2", app_id=dia), (Decision.ALLOW, sf.YOUTUBE))   # 가려진 채 이어진 영상
        self.now += 20.0
        self.assertEqual(self._decide("Clip", app_id=dia), (Decision.BLOCK, sf.OTHER))

    def test_unknown_browser(self):
        """목록에 없는 앱은 창 제목이 정확히 같을 때만 유튜브로 봄"""
        self.windows = [youtube("Vid"), youtube_music("Song")]
        for title, service in (("Vid", sf.YOUTUBE), ("Song", sf.YOUTUBE_MUSIC), ("Vi", sf.OTHER), ("Etc", sf.OTHER)):
            with self.subTest(title):
                self.assertEqual(self._decide(title, app_id="NewBrowser")[1], service)

    def test_music_apps(self):
        """앱 ID로 아는 서비스. 이름에 flo가 들어 있을 뿐인 앱은 기타. Edge의 앱 창은 앱 ID에 주소가 있음"""
        for app_id, service in (
                ("AppleInc.AppleMusicWin_nzyj5cx40ttqa!App", sf.APPLE_MUSIC), ("AppleMusic.exe", sf.APPLE_MUSIC),
                ("com.music-flo.www", sf.FLO), ("FLO.exe", sf.FLO), ("electron.app.FLO", sf.FLO),
                ("MSEdge.music.youtube.com_/watch", sf.YOUTUBE_MUSIC), ("MSEdge.music.apple.com_/kr", sf.APPLE_MUSIC),
                ("MSEdge.www.youtube.com_/", sf.YOUTUBE), ("MSEdge.www.music-flo.com_/", sf.FLO),
                ("Overflow.exe", sf.OTHER), ("FlowMusic.exe", sf.OTHER), ("Floorp-1A2B", sf.OTHER)):
            with self.subTest(app_id):
                self.assertEqual(self._decide("Song", app_id=app_id)[1], service)

    def test_music_sites(self):
        """웹 플레이어는 곡명이 없는 창 제목으로 구분"""
        for title, service in (
                ("FLO - 팬이 되는 순간, FLO — Mozilla Firefox", sf.FLO),
                ("FLO - 팬이 되는 순간, FLO - Chrome", sf.FLO),
                ("FLO - 팬이 되는 순간, FLO", sf.OTHER),   # 플로 앱의 창. 브라우저의 재생과 관계없음
                ("\u200eApple Music - 웹 플레이어 — Mozilla Firefox", sf.APPLE_MUSIC),
                ("\u200e1989 - Album by Taylor Swift - Apple Music - Google Chrome", sf.APPLE_MUSIC),
                ("apple music - Google 검색 — Mozilla Firefox", sf.OTHER)):
            with self.subTest(title):
                self.filter = self._make()
                self.windows = [title]
                self.assertEqual(self._decide("Song")[1], service)

    def test_youtube_is_not_taken_for_music_site(self):
        """유튜브의 미리 보기는 창 제목에 없으므로, 유튜브 창이 있으면 웹 플레이어로 보지 않음"""
        flo = "FLO - 팬이 되는 순간, FLO — Mozilla Firefox"
        self.windows = [flo, "YouTube — Mozilla Firefox"]
        self.assertEqual(self._decide("Preview"), (Decision.BLOCK, sf.OTHER))
        self.windows = [flo, youtube("Vid")]
        self.assertEqual(self._decide("Vid")[1], sf.YOUTUBE)
        self.windows = [flo]   # 영상을 튼 채 같은 창에서 플로 탭으로 옮김
        self.assertEqual(self._decide("Vid")[1], sf.YOUTUBE)

    def test_music_site_next_to_youtube_music(self):
        """유튜브 뮤직 창도 있으면 창 제목이 늦게 바뀌는 중일 수 있어 기다린 뒤 판단"""
        self.windows = ["FLO - 팬이 되는 순간, FLO — Mozilla Firefox", IDLE]
        self.assertEqual(self._decide("Song"), (Decision.PENDING, sf.UNKNOWN))
        self.now = 4.0
        self.assertEqual(self._decide("Song"), (Decision.ALLOW, sf.FLO))
        self.windows[1] = youtube_music("Song")
        self.assertEqual(self._decide("Song"), (Decision.ALLOW, sf.YOUTUBE_MUSIC))

    def _listen(self, title, seconds=5.0, app_id=FIREFOX):
        """seconds초 동안 들은 뒤의 판정"""
        for _ in range(int(seconds * 2)):
            result = self._decide(title, app_id=app_id)
            self.now += .5
        return result

    def test_hidden_youtube_is_not_taken_for_music_site(self):
        """유튜브를 튼 채 플로 탭으로 옮기면, 가려진 유튜브가 자동으로 튼 다음 영상이 플로로 잡혔음"""
        for name, other in (("플로만", []), ("유튜브 뮤직 창도 있음", [IDLE])):
            with self.subTest(name):
                self.filter = self._make()
                self.windows = [youtube("Vid")] + other
                self._listen("Vid", 30)
                self.windows = [FLO_WINDOW] + other
                self.assertEqual(self._listen("Vid", 30), (Decision.BLOCK, sf.YOUTUBE))
                self.now += 8.0   # 다음 영상을 틀기까지 세는 시간
                self.assertEqual(self._listen("Next", 60), (Decision.BLOCK, sf.YOUTUBE))
                self.assertEqual(self._listen("Next 2", 60), (Decision.BLOCK, sf.YOUTUBE))
                self.now += 20.0   # 쉬었다가 재생하면 창에 보이는 플로의 곡
                self.assertEqual(self._listen("Song"), (Decision.ALLOW, sf.FLO))

    def test_music_site_in_hidden_tab(self):
        """플로를 듣다가 다른 탭으로 옮겨도 듣던 곡과 이어지는 곡은 플로"""
        for name, other in (("플로만", []), ("유튜브 뮤직 창도 있음", [IDLE])):
            with self.subTest(name):
                self.filter = self._make()
                self.windows = [FLO_WINDOW] + other
                self._listen("Song", 30)
                self.windows = ["뉴스 — Mozilla Firefox"] + other
                self.assertEqual(self._decide("Song"), (Decision.ALLOW, sf.FLO))
                self.assertEqual(self._listen("Next", 60), (Decision.ALLOW, sf.FLO))
                self.assertEqual(self._listen("Next 2", 60), (Decision.ALLOW, sf.FLO))

    def test_long_pause_in_hidden_tab(self):
        """탭을 가려 둔 뒤에 넘어간 곡에서 오래 멈추면, 다시 재생한 곡과 그다음 곡까지 막혔음"""
        self.windows = [FLO_WINDOW]
        self._listen("S1", 20)
        self.windows = ["뉴스 — Mozilla Firefox"]
        self._listen("S2", 20)
        for _ in range(60):
            self.now += 1.0
            self.assertEqual(self._decide("S2", playing=False), (Decision.ALLOW, sf.FLO))
        self.assertEqual(self._listen("S2", 20), (Decision.ALLOW, sf.FLO))
        self.assertEqual(self._listen("S3"), (Decision.ALLOW, sf.FLO))
        # 유튜브로 본 곡은 쉬고 나면 창을 다시 확인함. 잘못 본 플로가 계속 막히지 않아야 함
        self.filter = self._make()
        self.windows = [youtube("Vid")]
        self._listen("Vid", 20)
        self.windows = [FLO_WINDOW]
        self.assertEqual(self._listen("Song"), (Decision.BLOCK, sf.YOUTUBE))
        self.now += 20.0
        self.assertEqual(self._listen("Song"), (Decision.ALLOW, sf.FLO))

    def test_long_pause_in_hidden_youtube(self):
        """가려 둔 유튜브에서 자동으로 넘어간 영상을 오래 멈추면, 그 뒤로 기타로 잡혀 계속 막혔음"""
        for name, windows in (("다른 탭", ["뉴스 — Mozilla Firefox"]), ("유튜브 첫 화면", ["YouTube — Mozilla Firefox"])):
            with self.subTest(name):
                self.filter = self._make()
                self.windows = [youtube("V1")]
                self._listen("V1", 20)
                self.windows = windows
                self.assertEqual(self._listen("V2", 20), (Decision.BLOCK, sf.YOUTUBE))
                for _ in range(60):
                    self.now += 1.0
                    self.assertEqual(self._decide("V2", playing=False), (Decision.BLOCK, sf.YOUTUBE))
                self.assertEqual(self._listen("V2", 20), (Decision.BLOCK, sf.YOUTUBE))
                self.assertEqual(self._listen("V3"), (Decision.BLOCK, sf.YOUTUBE))

    def test_next_song_reported_as_paused(self):
        """파이어폭스는 다음 곡을 0.5초쯤 멈춘 상태로 먼저 알림. 그동안 기타로 잡혀 플로의 가사가 깜박였음"""
        for name, windows in (("플로 탭이 보임", [FLO_WINDOW]), ("다른 탭이 보임", ["뉴스 — Mozilla Firefox"])):
            with self.subTest(name):
                self.filter = self._make()
                self.windows = [FLO_WINDOW]
                self._listen("S1", 30)
                self.windows = windows
                self.assertEqual(self._decide("S2", playing=False), (Decision.ALLOW, sf.FLO))
                self.assertEqual(self._decide("S2"), (Decision.ALLOW, sf.FLO))
        # 가려진 유튜브의 다음 영상은 멈춘 상태로 알려 와도 플로가 아님
        self.filter = self._make()
        self.windows = [youtube("Vid")]
        self._listen("Vid", 30)
        self.windows = [FLO_WINDOW]
        self.assertEqual(self._decide("Next", playing=False), (Decision.BLOCK, sf.YOUTUBE))
        self.assertEqual(self._decide("Next"), (Decision.BLOCK, sf.YOUTUBE))

    def test_music_site_after_youtube_page(self):
        """플로를 듣는 중에 유튜브 첫 화면을 잠깐 열면, 닫은 뒤에도 플로의 곡이 계속 막혔음"""
        for name, other in (("플로만", []), ("유튜브 뮤직 창도 있음", [IDLE])):
            for seconds in (5, 40):
                with self.subTest(name, seconds=seconds):
                    self.filter = self._make()
                    self.windows = [youtube_music("Song A")]
                    self._decide("Song A")
                    self.windows = [FLO_WINDOW] + other
                    self._listen("S1", 30)
                    self.windows = [FLO_WINDOW, "YouTube — Mozilla Firefox"] + other
                    self._listen("S1")
                    self.assertEqual(self._listen("S2", seconds)[0], Decision.BLOCK)   # 미리 보기일 수 있음
                    self.windows = [FLO_WINDOW] + other
                    self.assertEqual(self._listen("S2"), (Decision.ALLOW, sf.FLO))
                    self.assertEqual(self._listen("S3"), (Decision.ALLOW, sf.FLO))

    def test_same_song_after_long_break(self):
        """전에 들은 플로의 곡을 한참 뒤에 다시 틀면, 그사이에 본 유튜브에서 이어진 재생으로 잘못 봄"""
        self.windows = [FLO_WINDOW, IDLE]
        self.assertEqual(self._listen("F1", 30), (Decision.ALLOW, sf.FLO))
        self.windows = [youtube("Vid"), IDLE]
        self._listen("Vid", 60)
        self.now += 60.0
        self.windows = [FLO_WINDOW, IDLE]
        self.assertEqual(self._listen("F1", 30), (Decision.ALLOW, sf.FLO))

    def test_edge_app_window_counts_as_checked_music(self):
        """Edge의 앱 창은 앱 ID로 바로 구분하지만, 일반 창의 다른 재생을 막으려면 확인한 곡으로 기억해야 함"""
        self._listen("Song", app_id="MSEdge.music.youtube.com_/watch")
        for name, windows, service in (("멈춘 뒤 다른 사이트", ["YouTube Music", "뉴스 - Microsoft Edge"], sf.OTHER),
                                       ("유튜브의 미리 보기", ["Song | YouTube Music", "YouTube - Microsoft Edge"], sf.YOUTUBE)):
            with self.subTest(name):
                self.windows = windows
                self.assertEqual(self._listen(name, app_id="MSEdge"), (Decision.BLOCK, service))

    def test_music_site_hidden_when_app_started(self):
        """플로 탭을 가려 둔 채 앱을 켜면 처음에는 알 수 없지만, 탭으로 돌아오면 바로잡음"""
        self.windows = ["뉴스 — Mozilla Firefox"]
        self.assertEqual(self._listen("S1", 30), (Decision.BLOCK, sf.OTHER))
        self.windows = [FLO_WINDOW]
        self.assertEqual(self._decide("S1"), (Decision.ALLOW, sf.FLO))
        self.assertEqual(self._decide("S2"), (Decision.ALLOW, sf.FLO))

    def test_unknown_is_blocked_without_youtube_music(self):
        """유튜브 뮤직을 끈 사람에게 구분하지 못한 재생을 보여 주고 유튜브 뮤직 안내까지 띄웠음"""
        self.filter = self._make([sf.SPOTIFY, sf.APPLE_MUSIC, sf.FLO])
        self.windows = [youtube_music("Different")]
        self._decide("Song")
        self.now = 4.0
        self.assertEqual(self._decide("Song"), (Decision.BLOCK, sf.OTHER))

    def test_result_is_logged_once_without_title(self):
        self.windows = [youtube("Secret")]
        with self.assertLogs(sf.log, "INFO") as logs:
            for _ in range(3):
                self._decide("Secret")
        self.assertEqual(len(logs.output), 1)
        self.assertIn(FIREFOX, logs.output[0])
        self.assertNotIn("ecret", logs.output[0])

    def test_waiting_is_not_logged_as_unknown(self):
        """멈춘 채로 앱을 켜면 정상인데도 unknown으로 기록됐음. 재생 중에 끝내 구분하지 못했을 때만 기록"""
        self.windows = [IDLE]
        with self.assertNoLogs(sf.log, "INFO"):
            self._decide("Song A", playing=False)
            self.now = 60.0
            self._decide("Song A", playing=False)
            self._decide("Song A")   # 재생 직후에는 창 제목이 아직 바뀌지 않음
        self.windows = [youtube_music("Song A")]
        with self.assertLogs(sf.log, "INFO") as logs:
            self._decide("Song A")
        self.assertIn(sf.YOUTUBE_MUSIC, logs.output[0])
        self.filter = self._make()
        self.windows = [youtube_music("Different")]
        with self.assertLogs(sf.log, "INFO") as logs:
            self._decide("Song A")
            self.now += 3.0
            self.assertEqual(self._decide("Song A"), (Decision.ALLOW, sf.UNKNOWN))
        self.assertEqual((len(logs.output), sf.UNKNOWN in logs.output[0]), (1, True))

    def test_paused_before_app_started(self):
        """멈춘 채로 앱을 켜면 창 제목에 곡명이 없어 다시 재생할 때까지 아무것도 나오지 않았음"""
        paused = lambda title: self._decide(title, playing=False)
        waiting, music = (Decision.PENDING, sf.UNKNOWN), (Decision.ALLOW, sf.YOUTUBE_MUSIC)
        for name, windows, expected in [
            ("유튜브 뮤직뿐", [IDLE], (music, music)),
            ("유튜브 창도 있음 — 저장한 곡만", [IDLE, youtube("Vid")], (music, waiting)),
            ("유튜브 뮤직에 다른 곡이 표시됨", [youtube_music("Song C")], (waiting, waiting)),
        ]:
            with self.subTest(name):
                self.filter = self._make()
                self.filter._is_known_song = lambda title, _artist: title == "Saved"
                self.windows = windows
                self.assertEqual((paused("Saved"), paused("New")), expected)
        self.filter = self._make([sf.SPOTIFY, sf.OTHER])   # 유튜브 뮤직을 허용하지 않음
        self.windows = [IDLE]
        self.assertEqual(paused("Saved"), waiting)

    def test_paused_guess_only_before_first_play(self):
        """무엇이든 재생된 뒤에는 추측하지 않고, 추측한 곡도 재생하면 창 제목으로 다시 확인"""
        self.windows = [IDLE]
        self.assertEqual(self._decide("Clip", False), (Decision.ALLOW, sf.YOUTUBE_MUSIC))
        self.windows = [IDLE, youtube("Clip")]
        self.assertEqual(self._decide("Clip"), (Decision.BLOCK, sf.YOUTUBE))
        self.windows = [IDLE]
        self.assertEqual(self._decide("Other", False), (Decision.PENDING, sf.UNKNOWN))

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

    def test_song_renamed_while_playing(self):
        """유튜브 뮤직이 곡명의 언어를 바꿔 창 제목과 달라진 곡이, 유튜브 창이 떠 있으면 차단되던 문제"""
        music, video = Session(), Session()
        self.windows = [youtube_music("Kaiju"), youtube("영상")]
        self._decide("Kaiju", session=music)
        self.assertEqual(self._decide("怪獣", session=music), (Decision.ALLOW, sf.YOUTUBE_MUSIC))
        # 창 제목에 곡명이 없거나, 유튜브 창에 우연히 같은 글자가 있어도 마찬가지
        self.windows = [IDLE, youtube("다른 노래 모음")]
        self.assertEqual(self._decide("노래", session=music), (Decision.ALLOW, sf.YOUTUBE_MUSIC))
        # 다른 재생이 생겨 세션 목록을 다시 읽어도 유지
        self.windows[0] = youtube_music("Kaiju")
        self.filter.forget_session(music)
        music = Session()
        self._decide("노래", session=music)
        self.assertEqual(self._decide("다음 곡", session=music), (Decision.ALLOW, sf.YOUTUBE_MUSIC))
        # 유튜브의 미리 보기는 세션이 다르므로 그대로 차단
        self.assertEqual(self._decide("Preview", session=video)[0], Decision.PENDING)
        self.now += 3.1
        self.assertEqual(self._decide("Preview", session=video), (Decision.BLOCK, sf.YOUTUBE))

    def _play_on_youtube(self, title, session):
        """유튜브에서 재생한 것이 기다린 뒤에 차단되는지 확인"""
        self.assertEqual(self._decide(title, session=session)[0], Decision.PENDING)
        self.now += 3.1
        self.assertEqual(self._decide(title, session=session), (Decision.BLOCK, sf.YOUTUBE))

    def test_known_song_previewed_on_youtube(self):
        """유튜브 뮤직에서 들은 곡과 제목·가수가 같은 영상이 유튜브에서 재생되면, 그 뒤의 모든 영상이 유튜브 뮤직으로 잡혔음"""
        home = "(82) YouTube — Mozilla Firefox"
        for name, window in (("유튜브 뮤직을 멈춤", IDLE), ("다른 곡을 듣는 중", youtube_music("Song B"))):
            with self.subTest(name):
                self.filter, music, video = self._make(), Session(), Session()
                self.windows = [youtube_music("Song A"), home]
                self._decide("Song A", session=music)
                self.windows[0] = window
                self._decide("Song A" if window == IDLE else "Song B", window != IDLE, session=music)
                self._play_on_youtube("Song A", video)
                self._play_on_youtube("Shorts", video)
                # 유튜브 뮤직은 계속 확인됨
                self.assertEqual(self._decide("Song A", window == IDLE, session=music), (Decision.ALLOW, sf.YOUTUBE_MUSIC))

    def test_same_song_on_both(self):
        """같은 곡을 두 곳에서 재생해도 유튜브의 다음 영상은 차단. 어느 쪽을 먼저 확인해도 마찬가지"""
        for music_first in (True, False):
            with self.subTest(music_first=music_first):
                self.filter, music, video = self._make(), Session(), Session()
                self.windows = [youtube_music("Song A"), "YouTube — Mozilla Firefox"]
                for session in (music, video) if music_first else (video, music):
                    self._decide("Song A", session=session)
                self.windows[0] = youtube_music("Song B")
                self.assertEqual(self._decide("Song B", session=music), (Decision.ALLOW, sf.YOUTUBE_MUSIC))
                self._play_on_youtube("Shorts", video)
                self.assertEqual(self._decide("송 비", session=music), (Decision.ALLOW, sf.YOUTUBE_MUSIC))

    def test_known_song_previewed_after_sessions_are_reread(self):
        """유튜브 재생이 시작되면 세션 목록을 다시 읽음. 이어받는 것은 유튜브 뮤직이 재생하던 곡뿐"""
        music = Session()
        self.windows = [youtube_music("Song A"), "YouTube — Mozilla Firefox"]
        self._decide("Song A", session=music)
        self.windows[0] = youtube_music("Song B")
        self._decide("Song B", session=music)
        self.windows[0] = IDLE
        self._decide("Song B", False, session=music)
        self.filter.forget_session(music)
        self.assertEqual(self._decide("Song A", session=(video := Session()))[0], Decision.PENDING)
        self.assertEqual(self._decide("Song B", False, session=(music := Session())), (Decision.ALLOW, sf.YOUTUBE_MUSIC))
        self._play_on_youtube("Shorts", video)
        # 멈춰 둔 곡과 같은 영상을 유튜브에서 재생하거나, 유튜브 뮤직의 세션이 사라진 뒤에 재생
        self.filter.forget_session(music)
        self._play_on_youtube("Song B", Session())

    def test_title_is_only_the_service_name(self):
        """영상 제목이 아직 없어 "YouTube"로 재생되면, 유튜브 뮤직 창의 이름과 겹쳐 유튜브 뮤직으로 잡혔음"""
        self.windows = [IDLE, "YouTube — Mozilla Firefox"]
        self.assertEqual(self._decide("YouTube", session=Session()), (Decision.BLOCK, sf.YOUTUBE))
        self.windows = [youtube_music("22")]   # 숫자뿐인 곡명은 그대로 확인
        self.assertEqual(self._decide("22"), (Decision.ALLOW, sf.YOUTUBE_MUSIC))

    def test_music_in_hidden_tab(self):
        """유튜브 뮤직을 일반 탭에서 듣다가 다른 탭으로 옮겨도 듣던 곡은 유지"""
        self.shared_process, music = True, Session()
        self.windows = [youtube_music("Song A")]
        self._decide("Song A", session=music)
        self.windows = [youtube("Vid")]
        self.assertEqual(self._decide("Song A", session=music), (Decision.ALLOW, sf.YOUTUBE_MUSIC))

    def test_session_is_not_trusted_in_shared_process(self):
        """유튜브와 유튜브 뮤직이 한 브라우저에 있으면 재생 세션도 하나라, 세션만으로 허용하지 않음"""
        self.shared_process, session = True, Session()
        self.windows = [youtube_music("Song A"), youtube("검색어")]
        self._decide("Song A", session=session)
        self._decide("Preview", session=session)
        self.now += 3.1
        self.assertEqual(self._decide("Preview", session=session), (Decision.BLOCK, sf.YOUTUBE))

    def test_same_title_on_youtube(self):
        """유튜브 뮤직과 제목이 같은 영상 때문에 유튜브를 유튜브 뮤직으로 여겨도, 다음 영상에서 바로잡음"""
        self.windows, session = [youtube_music("Song A"), youtube("Song A")], Session()
        self._decide("Song A", session=session)
        self.windows[1] = "(3) " + youtube("Vid")
        self.assertEqual(self._decide("Vid", session=session), (Decision.BLOCK, sf.YOUTUBE))

    def test_short_song_name_in_another_title(self):
        """이전에 들은 짧은 곡명이 새 곡의 창 제목에 들어 있어도 이전 곡을 표시 중이라고 보지 않음"""
        self.windows = [youtube_music("I"), youtube("Vid")]
        self._decide("I")
        self.windows[0] = youtube_music("Shining (표기 다름)")
        self.assertEqual(self._after_grace("샤이닝"), (Decision.ALLOW, sf.UNKNOWN))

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
