"""처음 실행 안내"""
from unittest import mock

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QLabel

from src.config import ThemeConfig
from src.i18n import I18n, system_language, tr
from src.ui import theme
from src.ui.overlay_colors import PRESETS
from tests.support import unnamed_controls
from tests.test_app import AppCase


class WelcomeTest(AppCase):
    OPEN_WINDOW = False

    def setUp(self):
        super().setUp()
        self.addCleanup(I18n.instance().set_language, "ko")
        self.app._save = mock.Mock()
        patcher = mock.patch("src.app.set_startup_registry")
        self.registry = patcher.start()
        self.addCleanup(patcher.stop)
        self.app.set_click_through(True)   # 처음 설치한 상태
        self.app.show_welcome()
        self.dialog = self.app._welcome
        self.addCleanup(lambda: self.app._welcome and self.app._welcome.reject())

    def _next(self, count=1):
        for _ in range(count):
            self.dialog.btn_accept.click()

    def _drag(self, dx, dy):
        """오버레이의 가운데를 끌어 옮김"""
        overlay = self.overlay
        start = QPointF(overlay.rect().center())
        for kind, shift, buttons in ((QEvent.MouseButtonPress, QPointF(), Qt.LeftButton),
                                     (QEvent.MouseMove, QPointF(dx, dy), Qt.LeftButton),
                                     (QEvent.MouseButtonRelease, QPointF(), Qt.NoButton)):
            button = Qt.NoButton if kind == QEvent.MouseMove else Qt.LeftButton
            local = start + shift
            QApplication.sendEvent(overlay, QMouseEvent(
                kind, local, QPointF(overlay.mapToGlobal(local.toPoint())), button, buttons, Qt.NoModifier))

    def test_shown_only_on_first_run(self):
        self.dialog.reject()
        self.assertTrue(self.config.welcome_done)   # 건너뛰어도 다시 묻지 않음
        for done in (True, False):
            self.config.welcome_done = done
            with mock.patch.object(self.app, "show_welcome") as show, \
                    mock.patch.object(self.app, "_gsmtc_thread"), mock.patch.object(self.app, "_hotkeys") as hotkeys:
                hotkeys.unavailable.return_value = []
                self.app.start()
            self.app._tick_timer.stop()
            self.app._tray.hide()
            self.assertEqual(show.called, not done)

    def test_fits_small_screen(self):
        """화면 배율 200%인 1920×1080에서는 작업 표시줄을 빼고 492만 쓸 수 있어, 제목 표시줄이 화면 밖으로 나갔음"""
        for language in ("ko", "en", "ja"):
            with self.subTest(language):
                self.app.set_language(language)
                self.assertLessEqual(self.dialog.height(), 492 - 32)   # 32는 제목 표시줄
                self.dialog.show()
                for label in self.dialog.findChildren(QLabel):
                    if label.isVisible() and not label.wordWrap():
                        self.assertGreaterEqual(label.width(), label.sizeHint().width(), label.text())

    def test_services(self):
        """고르는 즉시 반영하고, 하나도 없으면 넘어갈 수 없음"""
        toggles = self.dialog._toggles
        toggles["youtube_music"].click()
        self.assertEqual(self.config.allowed_services, ["spotify", "apple_music", "flo"])
        for service in ("spotify", "apple_music", "flo"):
            toggles[service].click()
        self.assertFalse(self.dialog.btn_accept.isEnabled())
        toggles["youtube"].click()
        self.assertTrue(self.dialog.btn_accept.isEnabled())
        self.assertEqual(self.config.allowed_services, ["youtube"])

    def test_moving_overlay(self):
        """옮겨 보는 단계에서만 잠금을 풀고, 옮긴 자리를 저장"""
        overlay, cfg = self.overlay, self.config.overlay
        overlay.set_idle()
        self._next()
        self.assertFalse(cfg.click_through)
        self.assertIn(tr("welcome_sample"), overlay.lyrics_view.message())
        self.assertEqual(self.dialog._lbl_move.text(), tr("welcome_move_waiting"))
        x, y, spot = cfg.x, cfg.y, self.dialog._map.overlay_area().topLeft()
        self._drag(120, 60)
        self.assertEqual((cfg.x - x, cfg.y - y), (120, 60))
        self.assertEqual(self.dialog._lbl_move.text(), tr("welcome_move_done"))
        self.assertGreater(self.dialog._map.overlay_area().x(), spot.x())
        self.app.toggle_click_through()   # 배운 단축키를 바로 눌러 봄
        self.assertIn("Ctrl+Alt+K", self.dialog._lbl_move.text())
        self._next()
        self.assertTrue(cfg.click_through)
        self.assertEqual(overlay.lyrics_view.message(), "")
        self.dialog.btn_cancel.click()
        self.assertFalse(cfg.click_through)

    def test_never_left_unlocked(self):
        """옮겨 보던 중에 닫거나 앱을 끝내도 잠긴 상태로 저장"""
        self._next()
        self.dialog.close()
        self.assertTrue(self.config.overlay.click_through)
        self.assertIsNone(self.app._welcome)
        self.app.show_welcome()
        self.app._welcome.btn_accept.click()
        self.app._save.side_effect = lambda: self.assertTrue(self.config.overlay.click_through)
        with mock.patch.object(QApplication, "quit"), mock.patch.object(self.app, "_gsmtc_thread"):
            self.app.quit()

    def test_hidden_overlay_is_hidden_again(self):
        """오버레이를 꺼 둔 채 도움말에서 다시 열었을 때"""
        self.app.set_overlay_visible(False)
        self._next()
        self.assertTrue(self.overlay.isVisible())
        self._next()
        self.assertFalse(self.overlay.isVisible())

    def test_playing_song_is_kept(self):
        """재생 중인 곡이 있으면 견본 대신 그 곡을 그대로 두고, 견본을 보던 중에 재생해도 바뀜"""
        self._next()
        self._play("곡")
        self.assertNotIn(tr("welcome_sample"), self.overlay.lyrics_view.message())
        message = self.overlay.lyrics_view.message()
        self._next()
        self.assertEqual((self.overlay.lyrics_view.message(), self.overlay._idle), (message, False))

    def test_blocked_media_keeps_sample(self):
        """옮겨 보는 동안 허용하지 않은 영상이 재생되어도 오버레이가 사라지지 않음"""
        self._next()
        self.app._on_media_blocked("youtube")
        self.assertFalse(self.overlay._idle)
        self._next()
        self.assertTrue(self.overlay._idle)

    def test_language(self):
        """바꾸는 즉시 안내도 그 언어로 바뀌고, 보던 단계와 고른 값은 그대로"""
        self.dialog._toggles["youtube"].click()
        combo = self.dialog._cmb_language
        combo.setCurrentIndex(combo.findData("ja"))
        combo.activated.emit(combo.currentIndex())
        self.assertEqual((self.config.language, self.dialog.btn_accept.text()), ("ja", "次へ"))
        self.assertTrue(self.dialog._toggles["youtube"].isChecked())
        for name, expected in (("ko-KR", "ko"), ("ja", "ja"), ("fr-FR", "en")):
            with mock.patch("src.i18n.QLocale") as locale:
                locale.system.return_value.uiLanguages.return_value = [name]
                self.assertEqual(system_language(), expected)

    def test_last_step(self):
        """자동 실행을 켜고 끝내면 저장. 쓸 수 없는 단축키는 알려 줌"""
        self.app._hotkeys.unavailable = lambda: ["choose_lyrics"]
        self.dialog._build_pages()
        texts = [label.text() for label in self.dialog.findChildren(type(self.dialog._lbl_move))]
        self.assertEqual(texts.count(tr("welcome_key_taken")), 1)
        self._next(2)
        self.dialog._toggle_startup.click()
        self.registry.assert_called_once_with(True)
        self.assertEqual(self.dialog.btn_accept.text(), tr("welcome_finish"))
        self._next()
        self.assertTrue(self.config.launch_on_startup and self.config.welcome_done)
        self.assertTrue(self.app._save_timer.isActive())

    def test_open_window_follows(self):
        """관리 창이 열려 있으면 안내에서 바꾼 값이 설정 화면에도 보임"""
        page = self.app._main_window.window()._page_settings
        self.dialog._toggles["other"].click()
        self.dialog.reject()
        self.assertTrue(page._chk_services["other"].isChecked())
        self.app._main_window.window()._pages["help"].open_welcome.emit()
        self.assertIsNotNone(self.app._welcome)

    def test_text_is_not_cut(self):
        """모든 언어와 테마에서 글이 잘리지 않고 높이는 8의 배수"""
        self.addCleanup(theme.use_theme, ThemeConfig())
        for language, preset in (("ko", "green"), ("en", "light"), ("ja", "pink")):
            theme.use_theme(PRESETS[preset])
            self.app.set_language(language)
            self.assertEqual(self.dialog.height() % 8, 0)
            for step in range(3):
                self.dialog._pages.setCurrentIndex(step)
                QApplication.processEvents()
                self.assertEqual(unnamed_controls(self.dialog), [])
                for label in self.dialog._pages.currentWidget().findChildren(type(self.dialog._lbl_move)):
                    with self.subTest(language, text=label.text()):
                        needed = label.heightForWidth(label.width()) if label.wordWrap() else label.sizeHint().height()
                        self.assertGreaterEqual(label.height(), needed)
