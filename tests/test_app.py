"""AppController와 설정 창의 연결. 감지 스레드와 전역 단축키는 시작하지 않음"""
import unittest
from dataclasses import asdict, replace
from unittest import mock

from PySide6.QtCore import QBuffer, QCoreApplication, QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QAccessible, QAccessibleActionInterface, QGuiApplication, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QComboBox, QLabel, QPushButton, QScrollArea, QSlider, QSpinBox,
)

from src.app import AppController
from src.config import AppConfig, SavedTheme, ThemeConfig
from src.i18n import I18n, tr
from src.lyrics import cache, fetcher as fetcher_module
from src.lyrics.lrc_parser import LrcLine
from src.media.base import PlaybackControls, RepeatMode, TrackInfo
from src.ui import looks, theme
from src.ui.hotkey_card import HotkeyButton
from src.ui.overlay_colors import PRESETS
from src.ui.widgets import SectionCard
from tests.support import CacheCase, double_click, full_disk, unreadable_cache


def png() -> bytes:
    """앨범 그림으로 쓸 작은 이미지"""
    pixmap = QPixmap(10, 10)
    pixmap.fill()
    buffer = QBuffer()
    buffer.open(QBuffer.WriteOnly)
    pixmap.save(buffer, "PNG")
    return buffer.data().data()


class AppCase(CacheCase):
    """감지와 검색 없이 화면만 연결한 앱"""
    OPEN_WINDOW = True   # 관리 창을 만든 상태에서 시작할지

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(fetcher_module, "_WARM_UPS", {})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.config = AppConfig()
        self.config.overlay.click_through = False
        self.app = AppController(self.config)
        # 검색은 하지 않고, 고른 가사를 화면에 전달하는 기능만 실제로 사용
        self.fetcher = mock.Mock(announce=self.app._fetcher.announce)
        self.app._fetcher.shutdown()
        self.app._fetcher = self.fetcher
        self.app._candidates = mock.Mock(start=mock.Mock(return_value=1))
        self.app._tray.notify = self.notify = mock.Mock()
        self.overlay = self.app._overlay
        self.window = self.app._main_window.window() if self.OPEN_WINDOW else None
        self.overlay.show()
        self.addCleanup(self._close, self.app)

    @staticmethod
    def _close(app: AppController):
        app._retry_timer.stop()
        app._save_timer.stop()   # 끝난 검사의 설정이 나중에 저장되지 않게 함
        app._translator.shutdown()
        app._overlay.hide()
        if app._main_window.is_made():
            app._main_window.window().deleteLater()
        app._overlay.deleteLater()

    def _play(self, title, duration=200.0) -> TrackInfo:
        track = TrackInfo(title, "가수", duration=duration)
        self.app._on_track_changed(track)
        return track


class AppTest(AppCase):
    def test_settings_cards_do_not_spread(self):
        """창을 크게 늘려도 설정 카드의 높이와 간격은 그대로"""
        def heights():
            self.window.show()
            QTest.qWait(1)
            return [(card.height(), card.y()) for card in cards]
        settings = self.window._page_settings
        settings.show_category("lyrics")   # 카드가 가장 많은 분류
        cards = settings._stack.currentWidget().findChildren(SectionCard)
        self.assertGreater(len(cards), 1)
        self.addCleanup(self.window.hide)
        self.window.resize(1200, 1200)
        before = heights()
        self.window.resize(1200, 1700)
        self.assertEqual(heights(), before)

    def test_wheel_scrolls_page_instead_of_changing_values(self):
        """설정을 휠로 넘기다가 숫자 칸·목록·막대 위에 있어도 값은 그대로이고 페이지가 넘어감"""
        self.window.show()
        self.addCleanup(self.window.hide)
        settings = self.window._page_settings
        themes = self.window._page_themes
        for view, page_id in [*((settings, name) for name in ("general", "overlay", "lyrics", "translation")),
                              *((themes, name) for name in ("effects", "font", "colors"))]:
            self.window._switch_page("settings" if view is settings else "themes")
            view.show_category(page_id)
            page = scroll = view._stack.currentWidget()
            page.widget().setMinimumHeight(1500)   # 짧은 분류도 스크롤되게 함
            bar = scroll.verticalScrollBar()
            QTest.qWait(1)
            inputs = [w for kind in (QSpinBox, QComboBox, QSlider) for w in page.findChildren(kind)]
            self.assertTrue(inputs)
            for widget in inputs:
                with self.subTest(page=page_id, widget=type(widget).__name__):
                    def value():
                        return widget.currentIndex() if isinstance(widget, QComboBox) else widget.value()
                    widget.setFocus()
                    scroll.ensureWidgetVisible(widget)
                    # 페이지가 움직일 수 있는 방향으로 돌림
                    before, position = value(), bar.value()
                    delta = -120 if position < bar.maximum() else 120
                    # 창을 거쳐 보내야 실제 마우스처럼 처리하지 않은 휠이 페이지로 전달됨
                    point = widget.mapTo(self.window, widget.rect().center())
                    QTest.wheelEvent(self.window.windowHandle(), QPointF(point), QPoint(0, delta))
                    QTest.qWait(1)
                    self.assertEqual(value(), before)
                    self.assertNotEqual(bar.value(), position)

    def test_settings_categories(self):
        """분류마다 그 분류의 설정만 보이고, 언어를 바꿔도 보던 분류를 유지"""
        settings = self.window._page_settings
        self.window.show()
        self.addCleanup(self.window.hide)
        inputs = {"general": "_cmb_lang", "overlay": "_spn_font_size", "services": "_lbl_service_warning",
                  "lyrics": "_lst_priority", "translation": None, "hotkeys": None}
        self.app._on_service_changed("unknown")
        self.assertEqual(list(settings._buttons), list(inputs))
        for name, button in settings._buttons.items():
            button.click()
            self.assertEqual(settings.category(), name)
            for other, attribute in inputs.items():
                if attribute:
                    self.assertEqual(getattr(settings, attribute).isVisible(), other == name, (name, other))
        self.assertIn("⚠", settings._buttons["services"].text())   # 다른 분류를 보고 있어도 표시
        self.window._retranslate()
        settings = self.window._page_settings
        self.assertEqual(settings.category(), "hotkeys")
        self.assertIn("⚠", settings._buttons["services"].text())
        self.app._on_service_changed("youtube_music")
        self.assertNotIn("⚠", settings._buttons["services"].text())

    def test_overlay_settings_open_themes(self):
        """설정의 오버레이에서 테마 화면으로 이동. 언어를 바꿔 다시 만든 뒤에도 동작"""
        for _ in range(2):
            self.window._switch_page("settings")
            self.window._page_settings._btn_themes.click()
            self.assertEqual(self.window._current_page_id(), "themes")
            self.window._retranslate()

    def _tray_themes(self) -> dict:
        """트레이의 테마 메뉴를 열었을 때의 항목"""
        self.app._tray.contextMenu().aboutToShow.emit()
        return {a.text(): a for a in self.app._tray._theme_menu.actions() if not a.isSeparator()}

    def test_theme_from_tray(self):
        """트레이에서 고른 테마를 오버레이, 관리 창, 테마 화면에 함께 적용하고 저장"""
        cfg, page = self.config.overlay, self.window._page_themes
        self.addCleanup(self.app.apply_overlay_style)
        self.addCleanup(setattr, cfg, "theme", ThemeConfig())
        cfg.saved_themes["나 & 너"] = asdict(SavedTheme(ThemeConfig("#112233", "#000000", "#ffffff"), "", "bold"))
        with mock.patch("src.app.save_config") as save:
            for title, background in [(tr("theme_pink"), PRESETS["pink"].background), ("나 && 너", "#ffffff")]:
                with self.subTest(title):
                    self._tray_themes()[title].trigger()
                    self.assertEqual(self.overlay._colors.background.name(), background)
                    self.assertEqual(theme.colors().background, background)
                    self.assertIn(background, self.window.styleSheet())
                    self.assertEqual(self.window.lyrics_view._style.theme.background, background)
                    checked = [text for text, action in self._tray_themes().items() if action.isChecked()]
                    self.assertEqual(checked, [title])
            QTest.qWait(600)
            save.assert_called_once()
        self.assertEqual(cfg.font_weight, "bold")
        self.assertEqual(page._cmb_weight.currentData(), "bold")

    def test_window_is_repainted_in_theme_colors(self):
        """열려 있는 모든 화면의 바탕이 고른 테마로 바뀌고, 색이 같으면 다시 칠하지 않음"""
        self.addCleanup(self.app.apply_overlay_style)
        self.addCleanup(setattr, self.config.overlay, "theme", ThemeConfig())
        self.window.show()
        self.addCleanup(self.window.hide)
        self.window._page_themes._presets["light"].click()
        for page_id, page in self.window._pages.items():
            with self.subTest(page_id):
                self.window._switch_page(page_id)
                QTest.qWait(1)
                image = self.window.grab().toImage()
                self.assertEqual(image.pixelColor(image.width() - 12, image.height() - 4).name(), "#ffffff")
        with mock.patch.object(self.window, "setStyleSheet") as repaint:
            self.window._page_themes._sld_strength.setValue(70)
            self.window._page_themes._spn_opacity.setValue(40)
            repaint.assert_not_called()

    def test_fade_toggle(self):
        """흐리게 토글을 오버레이, Now Playing, 미리 보기에 바로 적용"""
        page = self.window._page_themes
        views = (self.overlay.lyrics_view, self.window.lyrics_view, page._preview._view)
        for expected in (False, True):
            QTest.mouseClick(page._toggle_fade, Qt.LeftButton)
            self.assertEqual(self.config.overlay.edge_fade, expected)
            self.assertEqual([view._style.fade for view in views], [expected] * 3)

    def test_hidden_overlay_searches_when_shown(self):
        self.app.set_overlay_visible(False)
        track = self._play("곡")
        self.app.toggle_click_through()
        self.assertFalse(self.app.is_overlay_visible())
        self.fetcher.fetch_async.assert_not_called()
        self.app.set_overlay_visible(True)
        self.fetcher.fetch_async.assert_called_once_with(track)

    def test_lyrics_page_searches_while_overlay_is_off(self):
        """오버레이를 꺼 두어도 재생 중 화면을 보면 가사를 찾음. 다른 화면에서는 찾지 않음"""
        fetch = self.fetcher.fetch_async
        self.app.set_overlay_visible(False)
        self.window.show()
        self.addCleanup(self.window.hide)
        self.window._switch_page("settings")
        first = self._play("곡1")
        fetch.assert_not_called()
        self.window._switch_page("now_playing")
        fetch.assert_called_once_with(first)
        self.window._switch_page("library")
        self.window._switch_page("now_playing")
        fetch.assert_called_once()               # 이미 찾은 곡을 다시 찾지 않음
        second = self._play("곡2")               # 화면을 보는 동안 바뀐 곡은 바로 찾음
        self.assertEqual(fetch.call_args.args, (second,))
        self.window.hide()
        self.app._on_fetch_interrupted(second.track_id())
        self.app._retry_fetch()                  # 볼 곳이 없으면 미루고, 창을 다시 열면 찾음
        self.assertEqual(fetch.call_count, 2)
        self.window.show()
        self.assertEqual(fetch.call_count, 3)

    def _pause(self, paused=True):
        """일시정지하고 숨기기까지 기다리는 시간이 지난 상태로 만듦"""
        self.app._on_playback_changed(not paused)
        self._pass_time()

    def _pass_time(self):
        timer = self.app._pause_hider._timer
        if timer.isActive():
            timer.stop()
            timer.timeout.emit()

    def test_hides_while_paused(self):
        """켜면 일시정지할 때 숨고 재생하면 나타남. 꺼져 있거나 잠금을 푼 동안에는 숨기지 않음"""
        self.app.set_click_through(True)
        self._pause()
        self.assertTrue(self.overlay.isVisible())   # 기본값은 꺼짐
        self.app.set_hide_when_paused(True)         # 멈춘 상태에서 켜도 바로 적용
        self._pass_time()
        self.assertFalse(self.overlay.isVisible())
        self.assertTrue(self.app.is_overlay_visible())
        self.app.set_click_through(False)           # 옮기려고 잠금을 풀면 표시
        self.assertTrue(self.overlay.isVisible())
        self.app.set_click_through(True)
        self._pass_time()
        self.assertFalse(self.overlay.isVisible())
        self._pause(False)
        self.assertTrue(self.overlay.isVisible())

    def test_short_pause_does_not_flicker(self):
        """곡을 넘길 때 잠깐 멈춘 것으로는 숨기지 않음"""
        self.app.set_click_through(True)
        self.app.set_hide_when_paused(True)
        self.app._on_playback_changed(False)
        self.assertTrue(self.overlay.isVisible())
        self.app._on_playback_changed(True)
        self._pass_time()
        self.assertTrue(self.overlay.isVisible())

    def test_showing_or_hiding_by_hand_wins(self):
        """일시정지로 숨겨진 동안 단축키를 누르면 표시하고, 직접 끈 오버레이는 재생해도 나타나지 않음"""
        self.app.set_click_through(True)
        self.app.set_hide_when_paused(True)
        self._pause()
        self.app.toggle_overlay()
        self._pause()   # 같은 상태를 다시 알려 옴
        self.assertTrue(self.overlay.isVisible())
        self._pause(False)
        self._pause()
        self.assertFalse(self.overlay.isVisible())
        self.app.set_overlay_visible(False)
        self._pause(False)
        self.assertFalse(self.overlay.isVisible())
        self.assertFalse(self.app.is_overlay_visible())

    def test_song_changed_while_hidden_is_searched(self):
        """일시정지로 숨긴 동안 곡이 바뀌어도 재생하면 가사가 준비되어 있어야 함"""
        self.app.set_click_through(True)
        self.app.set_hide_when_paused(True)
        self._pause()
        track = self._play("다음 곡")
        self.fetcher.fetch_async.assert_called_once_with(track)

    def test_width_setting_keeps_dragged_height(self):
        """드래그로 키운 높이가 너비만 바꿔도 줄어들던 문제"""
        self.overlay.resize(2500, 900)
        self.overlay.save_geometry_to_config()
        self.overlay.geometry_changed.emit()
        self.window._page_settings._spn_overlay_w.setValue(720)
        self.assertEqual((self.config.overlay.width, self.config.overlay.height), (720, 900))

    def test_double_click_updates_settings(self):
        self.overlay.mouseDoubleClickEvent(None)
        self.assertTrue(self.config.overlay.click_through)
        self.assertTrue(self.window._page_settings._toggle_click_through.is_checked())

    def test_album_art_of_previous_song_is_cleared(self):
        art = self.window._now_playing.art
        self._play("곡1")
        self.app._on_thumbnail(png())
        self.assertFalse(art.pixmap().isNull())
        self._play("곡1")   # 같은 곡의 정보가 다시 와도 유지
        self.assertFalse(art.pixmap().isNull())
        self._play("곡2")
        self.assertTrue(art.pixmap().isNull())

    def test_chosen_lyrics_are_shown_and_saved(self):
        track_id = self._play("곡").track_id()
        self.config.track_offsets = {track_id: 500, "다른::곡": 300}
        self.app._on_lyrics_ready(track_id, [LrcLine(0, "이전")], "lrclib")
        chosen = {"lrc_text": "[00:01.00]새", "plain_text": None, "source": "netease"}
        self.app.use_lyrics(track_id, chosen)
        self.assertEqual(self.app._sync.get_state(2).current, "새")
        self.assertTrue(cache.get(track_id)["chosen"])
        # 이전 가사에 맞춘 오프셋만 지움
        self.assertEqual(self.config.track_offsets, {"다른::곡": 300})
        self.assertEqual(self.app._sync.get_offset(), 0)
        # 같은 가사를 다시 고르면 맞춰 둔 오프셋 유지
        self.app.adjust_offset(100)
        self.app.use_lyrics(track_id, chosen)
        self.assertEqual(self.app._sync.get_offset(), 100)

    def test_reset_offset(self):
        """곡에 맞춘 값을 지우고 기본 오프셋으로 되돌림. 다른 곡의 값은 유지"""
        track_id = self._play("곡").track_id()
        self.config.lyrics.default_offset_ms = 200
        self.config.track_offsets = {"다른::곡": 300}
        self.app._on_lyrics_ready(track_id, [LrcLine(0, "가사")], "lrclib")
        self.app.adjust_offset(500)
        self.assertEqual(self.app._sync.get_offset(), 700)
        self.app.reset_offset()
        self.assertEqual((self.app._sync.get_offset(), self.config.track_offsets), (200, {"다른::곡": 300}))
        self.assertIn(tr("offset_later", sec="+0.2"), self._overlay_texts())
        # 싱크 없는 가사에서는 이유만 안내
        self.app._on_plain_ready(track_id, "가사", "lrclib")
        self.app.reset_offset()
        self.assertIn(tr("offset_unavailable"), self._overlay_texts())

    def test_playback_buttons(self):
        """재생 중 화면의 버튼은 플레이어에 요청하고, 모양은 플레이어가 알려 준 상태를 따름"""
        bar = self.window._now_playing.playback
        self.assertTrue(bar.isHidden())
        self._play("곡")
        self.assertFalse(bar.isHidden())
        buttons = bar.btn_previous, bar.btn_toggle, bar.btn_next, bar.btn_repeat
        self.assertFalse(any(button.isEnabled() for button in buttons))
        self.app._on_controls_changed(PlaybackControls(True, True, True, True, True))
        self.app._gsmtc = mock.Mock(get_position=mock.Mock(return_value=0.0))
        for button in buttons:
            button.click()
        self.assertEqual(self.app._gsmtc.mock_calls, [
            mock.call.previous_track(), mock.call.toggle_playback(), mock.call.next_track(), mock.call.set_repeat(RepeatMode.ALL)])
        for playing, name in ((False, "play_resume"), (True, "play_pause")):
            self.app._on_playback_changed(playing)
            self.assertEqual(bar.btn_toggle.accessibleName(), tr(name))
        self.app._on_command_failed()
        self.assertEqual(self.window._now_playing.lbl_status.text(), tr("control_failed"))
        self.assertIn(tr("control_failed"), self._overlay_texts())

    def test_buttons_do_not_blink_between_songs(self):
        """곡이 바뀌는 순간에만 아무 조작도 받지 않는다고 알려 오는 것은 무시하고, 계속 그러면 흐리게 함"""
        bar, everything = self.window._now_playing.playback, PlaybackControls(True, True, True, True, True)
        self._play("곡")
        for last, enabled in ((everything, True), (PlaybackControls(toggle=True), False), (everything, True)):
            self.app._on_controls_changed(everything)
            self.app._on_controls_changed(PlaybackControls())
            self.assertTrue(bar.btn_next.isEnabled())
            self.app._on_controls_changed(last)
            self.assertTrue(bar.btn_next.isEnabled())
            if bar._lost_timer.isActive():
                bar._lost_timer.timeout.emit()
            self.assertEqual((bar.btn_next.isEnabled(), bar.btn_toggle.isEnabled()), (enabled, True))

    def test_repeat(self):
        """버튼은 플레이어가 할 수 있는 상태를 차례로 고르고, 모양은 바뀌었다고 알려 온 뒤에 바꿈"""
        bar, tray = self.window._now_playing.playback, self.app._tray
        self._play("곡")
        self.app._gsmtc = mock.Mock(get_position=mock.Mock(return_value=0.0))
        for name, controls, steps in (
                ("반복 기능이 있는 플레이어", PlaybackControls(repeat=True, repeat_all=True),
                 (RepeatMode.ALL, RepeatMode.ONE, RepeatMode.OFF)),
                ("브라우저", PlaybackControls(repeat=True), (RepeatMode.ONE, RepeatMode.OFF))):
            self.app._on_controls_changed(controls)
            for mode in steps:
                with self.subTest(name, mode=mode):
                    before = bar.btn_repeat.accessibleName(), bar.btn_repeat.isChecked()
                    bar.btn_repeat.click()
                    self.app._gsmtc.set_repeat.assert_called_with(mode)
                    self.assertEqual((bar.btn_repeat.accessibleName(), bar.btn_repeat.isChecked()), before)
                    self.app._on_repeat_changed(mode)
                    self.assertEqual((bar.btn_repeat.accessibleName(), bar.btn_repeat.isChecked()),
                                     (tr(f"repeat_{mode.value}"), mode is not RepeatMode.OFF))
                    tray._refresh()
                    self.assertEqual(tray._act_repeat.isChecked(), mode is RepeatMode.ONE)
                    self.assertEqual(tray._act_repeat.isEnabled(), mode is RepeatMode.ONE or self.app.has_track())

    def test_buttons_work_with_screen_readers(self):
        """화면 읽기 프로그램은 버튼을 누르지 않고 켜짐 표시만 바꿈. 그래도 눌렀을 때와 똑같이 동작하고, 한 번만 실행됨"""
        def toggle(button):
            QAccessible.queryAccessibleInterface(button).actionInterface().doAction(QAccessibleActionInterface.toggleAction())

        sidebar, bar = self.window._sidebar, self.window._now_playing.playback
        for press in (toggle, lambda button: button.click()):
            for page_id in ("themes", "now_playing", "now_playing", "settings"):   # 보고 있는 화면을 또 눌러도 그대로
                press(sidebar._buttons[page_id])
                self.assertEqual(self.window._current_page_id(), page_id)
                self.assertEqual([name for name, button in sidebar._buttons.items() if button.isChecked()], [page_id])
            self._play("곡")
            self.app._gsmtc = mock.Mock(get_position=mock.Mock(return_value=0.0))
            self.app._on_controls_changed(PlaybackControls(repeat=True, repeat_all=True))
            press(bar.btn_repeat)
            self.app._gsmtc.set_repeat.assert_called_once_with(RepeatMode.ALL)
            self.assertFalse(bar.btn_repeat.isChecked())
            presets = self.window._page_themes._presets
            for name in ("pink", "pink", "green"):
                press(presets[name])
                self.assertEqual([other for other, button in presets.items() if button.isChecked()], [name])

    def test_repeat_can_always_be_turned_off(self):
        """반복할 수 없는 곡으로 바뀌어도 화면과 트레이에서 끌 수 있음"""
        bar = self.window._now_playing.playback
        self._play("곡")
        self.app._gsmtc = mock.Mock(get_position=mock.Mock(return_value=0.0))
        self.app._on_repeat_changed(RepeatMode.ONE)
        self.app._on_controls_changed(PlaybackControls(toggle=True))
        self.assertTrue(bar.btn_repeat.isEnabled())
        bar.btn_repeat.click()
        self.app._tray._act_repeat.trigger()
        self.assertEqual(self.app._gsmtc.set_repeat.mock_calls, [mock.call(RepeatMode.OFF)] * 2)
        self.app._on_repeat_changed(RepeatMode.OFF)
        self.assertFalse(bar.btn_repeat.isEnabled())

    def test_repeat_from_tray(self):
        """지원하지 않는 플레이어에서는 켤 수 없고, 바뀌면 오버레이에 한 번만 표시"""
        tray = self.app._tray
        self._play("곡")
        self.app._gsmtc = mock.Mock(get_position=mock.Mock(return_value=0.0))
        for controls, enabled in ((PlaybackControls(toggle=True), False), (PlaybackControls(repeat=True), True)):
            self.app._on_controls_changed(controls)
            tray._refresh()
            self.assertEqual(tray._act_repeat.isEnabled(), enabled)
        with mock.patch.object(self.overlay, "flash_message") as flash:
            self.app._on_repeat_changed(RepeatMode.ONE)   # 재생 중 화면이나 플레이어에서 바꾼 것
            self.app._on_repeat_changed(RepeatMode.OFF)
            flash.assert_not_called()
            for mode in (RepeatMode.ONE, RepeatMode.OFF):
                tray._act_repeat.trigger()
                self.app._on_repeat_changed(mode)
                self.app._on_repeat_changed(mode)   # 곡이 바뀔 때마다 다시 알려 옴
                flash.assert_called_once_with(tr(f"repeat_{mode.value}"))
                flash.reset_mock()

    def test_repeat_failure_without_lyrics(self):
        """오버레이도 관리 창도 보이지 않으면 트레이로 알림"""
        with mock.patch.object(self.app._tray, "notify") as notify:
            self.overlay.show()
            self.app._on_repeat_failed()
            notify.assert_not_called()
            self.overlay.hide()
            self.app._on_repeat_failed()
            notify.assert_called_once_with(tr("repeat_failed"))

    def test_reason_of_blocked_media(self):
        """꺼 둔 서비스라 표시하지 않으면 관리 창과 트레이에 이유를 표시하고, 언어를 바꿔도 유지"""
        self.addCleanup(I18n.instance().set_language, "ko")
        status, tray = self.window._now_playing.lbl_status, self.app._tray
        for service, key in (("spotify", "status_blocked"), ("youtube", "status_blocked_youtube"),
                             ("other", "status_blocked_other")):
            for language in ("ko", "en", "ja"):
                with self.subTest(service, language=language):
                    self._play("곡")
                    self.app._on_media_blocked(service)
                    I18n.instance().set_language(language)
                    name = tr(f"service_{service}")
                    self.assertEqual(status.text(), tr(key, service=name))
                    tray._refresh()
                    self.assertTrue(tray._act_blocked.isVisible())
                    self.assertEqual(tray._act_blocked.text(), tr("blocked_brief", service=name))
                    self.assertIn(tray._act_blocked.text(), self.window._sidebar.mini_player.toolTip())
        for clear in (self.app._on_media_ended, lambda: self._play("다음 곡")):
            self.app._on_media_blocked("youtube")
            clear()
            tray._refresh()
            self.assertFalse(tray._act_blocked.isVisible())
        self.app._on_media_ended()
        self.assertEqual(status.text(), tr("status_detecting"))

    def test_deleting_chosen_lyrics_forgets_sync(self):
        """고른 가사에 맞춘 싱크는 가사와 함께 지움. 자동으로 찾은 가사는 같은 것을 다시 찾으므로 남김"""
        def save():
            self.config.track_offsets.update({"a::고름": 300, "a::찾음": 500})
            cache.put("a::찾음", "lrclib", "[00:01.00]나", None)
            cache.replace("a::고름", "lrclib", "[00:01.00]가", None, chosen=True)
        with mock.patch("src.app.save_config"):
            save()
            for track_id in ("a::고름", "a::찾음"):
                self.app.delete_cache_entry(track_id)
            self.assertEqual(self.config.track_offsets, {"a::찾음": 500})
            save()
            self.app.clear_saved_lyrics()
            self.assertEqual((cache.list_all(), self.config.track_offsets), ([], {"a::찾음": 500}))

    def test_undo_while_choosing_a_hotkey(self):
        """단축키 입력을 기다리거나 바꾼 직후에 되돌리면, 앱을 다시 켤 때까지 모든 단축키가 멈췄음"""
        for chosen in (False, True):
            with self.subTest(chosen), mock.patch.object(self.app._hotkeys, "set_paused") as pause:
                self.window._page_settings._spn_font_size.setValue(30 + chosen)
                button = self.window._page_settings.findChildren(HotkeyButton)[0]
                button.click()
                pause.assert_called_with(True)
                if chosen:
                    button._set_capturing(False)
                    button.captured.emit("ctrl+alt+f9")
                self.app.undo_setting()
                pause.assert_called_with(False)

    def test_opacity_is_shown_as_chosen(self):
        """29, 57, 58%가 1% 낮게 표시됐음"""
        page = self.window._page_settings
        for value in range(10, 101):
            page._spn_opacity.setValue(value)
            page.sync()
            self.assertEqual(page._spn_opacity.value(), value)

    def test_changing_language_translates_current_song(self):
        """재생 중에 언어를 바꾸면 지금 곡에 이전 언어의 번역이 남았음"""
        self.addCleanup(I18n.instance().set_language, "ko")
        track_id = self._play("곡").track_id()
        with mock.patch.object(self.app._translator, "translate_async") as ask:
            self.app._on_lyrics_ready(track_id, [LrcLine(0, "walking home")], "lrclib")
            self.app._on_translation_ready(track_id, [(None, "번역")])
            ask.reset_mock()
            self.app.set_language("ja")
            ask.assert_called_once_with(track_id, ["walking home"], "ja")
        for view in (self.overlay.lyrics_view, self.window.lyrics_view):
            self.assertEqual(view._lines[0].trans, "")

    def test_late_translation_in_previous_language(self):
        """언어를 바꾼 뒤에 도착한 이전 언어의 번역은 저장만 하고 표시하지 않음"""
        translator, shown = self.app._translator, []
        translator.translation_ready.connect(lambda _track, lines: shown.append(lines))
        translator._latest_lyrics, translator._latest_lang = ("a::b", ["walking"]), "ja"
        with mock.patch.object(translator, "_translate", return_value=(["걷기"], "google")):
            for language in ("ko", "ja"):
                translator._translate_and_save(
                    "a::b", ["walking"], [None], "en", language, self.config.translation, ["google"])
        self.assertEqual(len(shown), 1)
        self.assertEqual(cache.get_translation("a::b", "ko"), [[None, "걷기"]])

    def test_choosing_claude_model(self):
        """설정에서 고른 모델을 저장하고, 번역 요청에 전달"""
        page = self.window._page_settings
        combo = next(c for c in page.findChildren(QComboBox) if c.findData("haiku") >= 0)
        self.assertEqual(combo.currentData(), "sonnet")
        combo.setCurrentIndex(combo.findData("haiku"))
        self.assertEqual(self.config.translation.claude_model, "haiku")
        asked = []
        with mock.patch.dict("src.lyrics.translator.PROVIDERS", {
                "claude": lambda request, _key: asked.append(request.claude_model) or ["번역"]}):
            self.app._translator._translate_online(
                "a::b", ["空"], [None], "ja", "ko", replace(self.config.translation, claude_api_key="k"), ["claude"])
        self.assertEqual(asked, ["haiku"])

    def test_clicking_a_line_moves_the_song(self):
        """재생 중 화면에서 한 번 누른 줄로 노래를 옮김. 맞춰 둔 싱크를 더하고, 싱크 값은 바꾸지 않음"""
        view = self.window.lyrics_view
        track_id = self._play("곡", duration=8.0).track_id()
        self.config.track_offsets[track_id] = 500
        self.app._on_lyrics_ready(track_id, [LrcLine(i * 1000, f"줄 {i}") for i in range(9)], "lrclib")
        self.app._gsmtc = mock.Mock(get_position=mock.Mock(return_value=2.6))
        view.line_clicked.emit(4)
        self.app._gsmtc.seek.assert_called_once_with(4.501)
        self.assertEqual(self.app._sync.get_state(4.501).line_index, 4)
        self.assertEqual(self.config.track_offsets[track_id], 500)
        # 곡보다 긴 가사의 끝줄이나 옮기지 못한 때는 이유를 안내
        for name, fail in [("곡이 끝난 뒤의 줄", lambda: view.line_clicked.emit(8)),
                           ("광고 중", self.app._on_seek_failed)]:
            with self.subTest(name):
                self.window.set_status("원래 상태")
                fail()
                self.app._gsmtc.seek.assert_called_once()
                self.assertEqual(self.window._now_playing.lbl_status.text(), tr("seek_unavailable"))
                self.assertIn(tr("seek_unavailable"), self._overlay_texts())
                self.window._flash_timer.timeout.emit()   # 곡이 끝날 때까지 남아 있었음
                self.assertEqual(self.window._now_playing.lbl_status.text(), "원래 상태")
        self.app._on_seek_failed()
        self.window.set_status("새 상태")   # 안내 중에 바뀐 상태는 바로 보여 줌
        self.assertEqual((self.window._now_playing.lbl_status.text(), self.window._flash_timer.isActive()),
                         ("새 상태", False))

    def test_lyrics_look_settings(self):
        """간격은 오버레이에만, 강조 방식은 재생 중 화면에도 바로 적용하고 되돌릴 수 있음"""
        overlay, view = self.overlay.lyrics_view, self.window.lyrics_view
        before = view._style.line_gap
        page = self.window._page_settings
        for field, name, value in (("line_gap", "line_gap", 40), ("row_gap", "row_gap", 12)):
            spin = next(s for s in page.findChildren(QSpinBox) if s.accessibleName() == tr(name))
            spin.setValue(value)
            self.assertEqual((getattr(self.config.overlay, field), getattr(overlay._style, field)), (value, value))
        page._cmb_emphasis.setCurrentIndex(page._cmb_emphasis.findData("all"))
        self.assertEqual([v._style.emphasis for v in (overlay, view)], ["all", "all"])
        self.assertEqual(view._style.line_gap, before)
        self.app.undo_setting()
        self.assertNotEqual((overlay._style.emphasis, overlay._style.line_gap), ("all", 40))

    def test_status_hides_while_lyrics_are_shown(self):
        """가사가 나오면 상태 글을 잠시 뒤 감추고, 가사가 없는 이유는 남겨 둠. 감춰도 위의 그림과 버튼은 그대로"""
        window, page = self.window, self.window._now_playing
        window._switch_page("now_playing")
        window.resize(960, 672)
        window.show()
        track_id = self._play("곡").track_id()
        self.app._on_lyrics_ready(track_id, [LrcLine(0, "줄")], "lrclib")
        self.assertFalse(page.lbl_status.isHidden())
        self.assertTrue(window._status_timer.isActive())
        QTest.qWait(1)
        before = page.art.geometry(), page.playback.geometry()
        window._status_timer.timeout.emit()
        window.set_can_undo_sync(True)
        QTest.qWait(1)
        self.assertTrue(page.lbl_status.isHidden())
        self.assertEqual((page.art.geometry(), page.playback.geometry()), before)
        window.flash_status("안내")
        self.assertFalse(page.lbl_status.isHidden())
        window._flash_timer.timeout.emit()
        self.assertTrue(page.lbl_status.isHidden())
        self.app._on_media_blocked("youtube")
        window._status_timer.timeout.emit()
        self.assertFalse(page.lbl_status.isHidden())

    def test_sync_uses_the_moment_of_the_first_press(self):
        """두 번 누르는 데 걸린 시간만큼 싱크가 늦어지지 않게 함"""
        track_id = self._play("곡").track_id()
        self.app._on_lyrics_ready(track_id, [LrcLine(1000, "줄")], "lrclib")
        self.app._gsmtc = mock.Mock(get_position=lambda ago=0.0: 3.25 - ago)
        self.window.lyrics_view.line_double_clicked.emit(0, 0.2)
        self.assertEqual(self.config.track_offsets[track_id], 2000)

    def test_double_clicking_a_line_syncs_the_lyrics(self):
        """재생 중 화면에서 두 번 누른 줄이 지금 시작하도록 맞추고, 잘못 눌렀으면 되돌림"""
        view, page = self.window.lyrics_view, self.window._now_playing
        view.resize(500, 400)
        track_id = self._play("곡").track_id()
        lines = [LrcLine(i * 1000, "" if i == 3 else f"줄 {i}") for i in range(9)]
        self.app._on_lyrics_ready(track_id, lines, "lrclib")
        self.app._gsmtc = mock.Mock(get_position=mock.Mock(return_value=2.59))
        self.app._tick()

        def _click(index):
            line = view._lines[index]
            double_click(view, QPoint(200, round(line.top + line.height / 2 - view._scroll)))

        def _state():
            return self.config.track_offsets.get(track_id), view._current, page.btn_undo_sync.isHidden()

        self.assertEqual(_state(), (None, 2, True))
        _click(3)   # 글자가 없는 줄은 누를 수 없음
        self.assertEqual(_state(), (None, 2, True))
        _click(4)
        self.assertEqual(_state(), (-1500, 4, False))
        self.app._gsmtc.seek.assert_not_called()   # 싱크를 맞출 때 노래는 그대로
        self.assertEqual(page.lbl_status.text(), tr("offset_earlier", sec="-1.5"))
        page.btn_undo_sync.click()
        self.assertEqual(_state(), (None, 2, True))
        self.config.track_offsets[track_id] = 500   # 전에 맞춰 둔 값이 있으면 그 값으로 되돌림
        _click(1)
        page.btn_undo_sync.click()
        self.assertEqual(_state()[0], 500)
        # 누른 뒤 단축키로 바꾸면 화면의 값도 바뀌고, 되돌리기가 그 값을 덮지 않음
        _click(1)
        self.app.adjust_offset(100)
        self.app._tick()
        self.assertEqual(_state(), (1600, 0, True))
        self.assertEqual(page.lbl_status.text(), tr("offset_later", sec="+1.6"))
        # 가사를 바꾸거나 싱크가 없으면 되돌리기를 감추고, 눌러도 바뀌지 않음
        _click(1)
        self.app._on_plain_ready(track_id, "첫 줄\n둘째 줄", "lrclib")
        _click(1)
        self.assertEqual((_state()[0], page.btn_undo_sync.isHidden()), (1500, True))

    def test_choosing_for_another_song_keeps_the_screen(self):
        track_id = self._play("곡").track_id()
        self.app._on_lyrics_ready(track_id, [LrcLine(0, "재생 중")], "lrclib")
        self.app.use_lyrics("가수::딴 곡", {"lrc_text": None, "plain_text": "x", "source": "lrclib"})
        self.assertEqual(self.app._sync.get_state(2).current, "재생 중")
        self.assertEqual(cache.get("가수::딴 곡")["plain_text"], "x")

    def test_refetch_works_for_songs_not_playing(self):
        """재생 중이 아닌 곡은 재검색해도 저장된 가사만 지워지던 문제"""
        cache.put("가수::딴 곡", "lrclib", "[00:01.00]x", None)
        self.app.force_refetch_track("가수::딴 곡")
        self.fetcher.refetch_async.assert_called_once_with(TrackInfo("딴 곡", "가수"))
        self.assertTrue(cache.get("가수::딴 곡"))

    def test_picker_opens_for_the_right_song(self):
        self.app.open_lyrics_picker()   # 재생 중인 곡이 없으면 열지 않음
        self.assertIsNone(self.app._picker)
        button = self.window._now_playing.btn_pick
        self.assertTrue(button.isHidden())
        self._play("곡")
        self.assertFalse(button.isHidden())
        button.click()
        self.assertEqual(self.app._picker._track.title, "곡")
        self.app.open_lyrics_picker("가수::딴 곡")
        self.assertEqual(self.app._picker._track.title, "딴 곡")
        self.app._picker.close()
        self.assertIsNone(self.app._picker)

    def _overlay_texts(self) -> list[str]:
        """오버레이에 보이는 문구"""
        labels = self.overlay.findChildren(QLabel)
        return [label.text() for label in labels if label.isVisibleTo(self.overlay)] + [
            self.overlay.lyrics_view.message()]

    def test_now_playing_page(self):
        """Now Playing 화면도 오버레이와 같은 가사·번역·안내를 보여 주고, 언어를 바꿔도 유지"""
        view = self.window.lyrics_view
        track_id = self._play("곡").track_id()
        self.assertEqual(view.message(), tr("status_fetching"))
        self.app._on_lyrics_ready(track_id, [LrcLine(i * 1000, f"줄 {i}") for i in range(9)], "lrclib")
        self.app._on_translation_ready(track_id, [("발음", "번역")] * 9)
        self.app._gsmtc = mock.Mock(get_position=mock.Mock(return_value=4.5))
        self.app._tick()
        self.window._retranslate()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.assertTrue(self.window._pages["now_playing"].isAncestorOf(view))
        self.assertEqual((view._current, view._lines[4].text, view._lines[4].trans), (4, "줄 4", "번역"))
        self.app._on_fetch_failed(track_id)
        self.assertIn(tr("lyrics_not_found"), view.message())
        self.app._on_media_blocked("youtube")
        self.assertEqual(view.message(), "")
        self.assertEqual(self.window._now_playing.lbl_title.text(), tr("no_track"))

    def test_closing_player_clears_lyrics(self):
        """플레이어를 닫으면 오버레이를 비우고, 같은 곡을 다시 틀면 다시 표시"""
        for _ in range(2):
            track_id = self._play("곡").track_id()
            self.app._on_lyrics_ready(track_id, [LrcLine(0, "줄")], "lrclib")
            self.assertTrue(self.app._sync.has_lyrics())
            self.app._on_media_ended()
            self.assertFalse(self.app._sync.has_lyrics())
            self.assertTrue(self.overlay._idle)
            self.assertEqual(self.window._now_playing.lbl_status.text(), tr("status_detecting"))

    def test_style_changes_are_saved_once(self):
        """강도 막대를 끄는 동안 오버레이와 Now Playing에는 바로 적용하고 저장은 한 번만"""
        slider = self.window._page_themes._sld_strength
        with mock.patch("src.app.save_config") as save:
            for value in (60, 70, 80):
                slider.setValue(value)
                self.assertEqual(self.overlay.lyrics_view._style.motion, value)
                self.assertEqual(self.window.lyrics_view._style.motion, value)
            save.assert_not_called()
            QTest.qWait(700)
            save.assert_called_once()

    def test_shortcut_opens_picker_without_main_window(self):
        self.app.choose_current_lyrics()   # 재생 중인 곡이 없으면 이유를 알림
        self.assertIsNone(self.app._picker)
        self.notify.assert_called_once()
        self._play("곡")
        self.app.choose_current_lyrics()
        picker = self.app._picker
        self.assertTrue(picker.isVisible())
        self.assertFalse(self.window.isVisible())
        picker._edit_title.setText("고치던 검색어")
        self.app.choose_current_lyrics()   # 다시 눌러도 고르던 상태 유지
        self.assertIs(self.app._picker, picker)
        self.assertEqual(picker._edit_title.text(), "고치던 검색어")
        picker.close()

    def test_changed_shortcut_is_shown_everywhere(self):
        with mock.patch("src.app.save_config") as save:
            self.app.set_hotkey("choose_lyrics", "ctrl+alt+g")
            QTest.qWait(700)
            save.assert_called_once()
        self.assertIn("Ctrl+Alt+G", self.app._tray._track_actions[0].text())
        self.app._on_fetch_failed(self._play("곡").track_id())
        self.assertTrue(any("Ctrl+Alt+G" in text for text in self._overlay_texts()))

    def test_not_found_shows_shortcut(self):
        track_id = self._play("곡").track_id()
        self.app._on_fetch_failed(track_id)
        self.assertTrue(any("Ctrl+Alt+P" in text for text in self._overlay_texts()))
        self.app._on_lyrics_ready(track_id, [LrcLine(0, "가사")], "lrclib")
        self.assertFalse(any("Ctrl+Alt+P" in text for text in self._overlay_texts()))

    def test_searches_again_when_servers_do_not_answer(self):
        """서버가 답하지 못하면 안내하고, 점점 간격을 늘려 다시 검색. 곡이 바뀌면 취소"""
        track = self._play("곡")
        timer, fetch = self.app._retry_timer, self.fetcher.fetch_async
        for seconds in (30, 60, 120, 300, 300):
            fetch.reset_mock()
            self.app._on_fetch_interrupted(track.track_id())
            self.assertEqual((timer.isActive(), timer.interval()), (True, seconds * 1000))
            self.assertIn(tr("lyrics_unavailable"), self.overlay.lyrics_view.message())
            timer.stop()
            self.app._retry_fetch()
            fetch.assert_called_once_with(track)
        self.app._on_fetch_interrupted(track.track_id())
        self._play("다음 곡")
        self.assertFalse(timer.isActive())
        self.app._on_fetch_interrupted(track.track_id())   # 지난 곡의 늦은 결과
        self.assertFalse(timer.isActive())
        self.app._on_fetch_interrupted("가수::다음 곡")
        self.assertEqual(timer.interval(), 30_000)
        self.app._on_fetch_interrupted("가수::다음 곡", 290.4)   # 거절한 서버가 쉬는 동안에는 찾아도 소용없음
        self.assertEqual(timer.interval(), 290_400)

    def test_does_not_search_again_when_not_needed(self):
        """멈춰 둔 동안에는 미루고, 오버레이를 껐거나 가사를 직접 골랐으면 하지 않음"""
        track = self._play("곡")
        timer, fetch = self.app._retry_timer, self.fetcher.fetch_async
        self.app._on_fetch_interrupted(track.track_id())
        timer.stop()
        fetch.reset_mock()
        self.app._on_playback_changed(False)
        self.app._retry_fetch()
        self.assertTrue(timer.isActive())
        self.app._on_playback_changed(True)
        timer.stop()
        self.overlay.hide()
        self.app._retry_fetch()
        self.overlay.show()
        self.app._on_lyrics_ready(track.track_id(), [LrcLine(0, "가사")], "netease")
        self.app._retry_fetch()
        self.app._on_fetch_interrupted(track.track_id())   # 고른 뒤에 도착한 결과가 가사를 가리지 않음
        self.assertFalse(timer.isActive())
        self.assertNotIn(tr("lyrics_unavailable"), self.overlay.lyrics_view.message() or "")
        fetch.assert_not_called()

    def test_refetch_without_answer(self):
        """재검색에서 서버가 답하지 못하면 가사가 없는 곡만 다시 찾음"""
        track = self._play("곡")
        self.app._on_refetched(track.track_id(), "unavailable")
        self.assertTrue(self.app._retry_timer.isActive())
        self._play("다른 곡")
        self.app._on_lyrics_ready("가수::다른 곡", [LrcLine(0, "가사")], "netease")
        self.app._on_refetched("가수::다른 곡", "unavailable")
        self.assertFalse(self.app._retry_timer.isActive())

    def test_key_problem(self):
        """번역 키가 틀리면 한 번 알리고, 키를 바꿀 때까지 설정 화면에 이유를 표시"""
        self._play("곡")
        translator, page = self.app._translator, lambda: self.window._page_settings
        self.config.translation.deepl_api_key = "틀린 키"
        message = tr("translation_error_auth", name="DeepL")
        translator._set_key_problem("deepl", "틀린 키", "auth")
        self.app._on_retranslated(self.app._current_track_id, "google")   # 바로 이어지는 안내가 덮지 않음
        self.assertIn(message, self._overlay_texts())
        self.window._retranslate()   # 화면을 다시 만들어도 유지
        self.assertEqual(page()._lbl_key_problems.text(), message)
        self.assertIn("⚠", page()._buttons["translation"].text())
        self.app.refresh_translation()
        self.assertTrue(translator.key_problems())
        self.config.translation.deepl_api_key = "새 키"
        self.app.refresh_translation()
        self.assertEqual(page()._lbl_key_problems.text(), "")
        self.assertNotIn("⚠", page()._buttons["translation"].text())
        self.notify.assert_not_called()
        self.overlay.hide()
        translator._set_key_problem("claude", "", "quota")
        self.notify.assert_called_once_with(tr("translation_error_quota", name="Claude"))

    def test_key_problem_is_not_shown_on_hidden_overlay(self):
        """일시정지로 숨었거나 곡이 없어 오버레이에 보이지 않으면 트레이로 알림"""
        self._play("곡")
        self.app._on_media_ended()
        self.app._translator._set_key_problem("deepl", "", "auth")
        self.notify.assert_called_once_with(tr("translation_error_auth", name="DeepL"))
        self.notify.reset_mock()
        self._play("곡")
        self.config.overlay.hide_when_paused = True
        self.overlay.hide()   # 사용자가 끈 것이 아니라 숨은 상태
        self.app._translator._set_key_problem("claude", "", "quota")
        self.notify.assert_called_once_with(tr("translation_error_quota", name="Claude"))

    def test_results_are_shown_without_main_window(self):
        track_id = self._play("곡").track_id()
        self.app.use_lyrics(track_id, {"lrc_text": "[00:01.00]x", "plain_text": None, "source": "netease"})
        self.assertIn(tr("notice_picked"), self._overlay_texts())
        self.app._on_refetched(track_id, "not_found")
        self.assertIn(tr("notice_refetch_not_found"), self._overlay_texts())
        self.app._on_translation_failed(track_id, "quota", "deepl")
        self.assertIn(tr("translation_error_quota", name="DeepL"), self._overlay_texts())
        self.notify.assert_not_called()
        self.overlay.hide()   # 오버레이도 관리 창도 없으면 트레이로 알림
        self.app._on_refetched(track_id, "not_found")
        self.notify.assert_called_once()

    def test_repaired_lyrics_file_is_reported(self):
        """검색 스레드에서 저장 파일을 되살려도 멈추지 않고, 관리 창이 닫혀 있어도 알림"""
        with cache._lock:   # 저장 파일을 쓰는 도중에 알림
            cache.on_repaired(12)
            self.notify.assert_not_called()
        QCoreApplication.processEvents()
        self.notify.assert_called_once_with(tr("cache_repaired", n=12))

    def test_storage_failure_is_reported(self):
        """저장하지 못하면 알리고, 고른 가사로 바꾸지 않아 번역과 싱크를 지킴"""
        cache.on_save_failed()
        QCoreApplication.processEvents()
        self.notify.assert_called_once_with(tr("cache_save_failed"))
        track_id = self._play("곡").track_id()
        cache.put(track_id, "lrclib", "[00:01.00]이전", None)
        self.config.track_offsets[track_id] = 300
        with full_disk():
            self.app.use_lyrics(track_id, {"lrc_text": "[00:01.00]새", "plain_text": None, "source": "netease"})
            self.assertIn(tr("notice_refetch_save_failed"), self._overlay_texts())
            self.app.delete_cache_entry(track_id)
        self.assertEqual(self.window._page_library._lbl_message.text(), tr("lib_storage_failed"))
        self.assertEqual(cache.get(track_id)["lrc_text"], "[00:01.00]이전")
        self.assertEqual(self.config.track_offsets[track_id], 300)

    def test_storage_failure_is_visible_on_every_page(self):
        """오버레이를 꺼 두고 고른 가사를 저장하지 못했을 때, 보고 있는 화면이나 트레이로 알림"""
        track_id = self._play("곡").track_id()
        cache.put(track_id, "lrclib", "[00:01.00]이전", None)
        self.overlay.hide()
        self.window.show()
        self.addCleanup(self.window.hide)
        lyrics = {"lrc_text": "[00:01.00]새", "plain_text": None, "source": "netease"}
        for page, notified in (("now_playing", 0), ("library", 0), ("settings", 1)):
            self.window._switch_page(page)
            self.notify.reset_mock()
            with self.subTest(page), full_disk():
                self.app.use_lyrics(track_id, lyrics)
                self.assertEqual(self.notify.call_count, notified)
                if page == "now_playing":
                    self.assertEqual(self.window._now_playing.lbl_status.text(), tr("notice_refetch_save_failed"))

    def test_refetch_result_stays_on_now_playing_page(self):
        """재검색 결과 안내가 이어서 도착한 가사의 상태에 바로 덮이지 않음. 곡이 바뀌면 바로 지움"""
        track_id = self._play("곡").track_id()
        self.overlay.hide()
        self.window.show()
        self.addCleanup(self.window.hide)
        self.window._switch_page("now_playing")
        status = self.window._now_playing.lbl_status
        for play_next in (False, True):
            self.app._on_refetched(track_id, "same")
            self.app._on_lyrics_ready(track_id, [LrcLine(1000, "a")], "netease")
            self.assertEqual(status.text(), tr("notice_refetch_same"))
            if play_next:
                self._play("다음 곡")
                self.assertEqual(status.text(), tr("status_fetching"))
            else:
                self.window._flash_timer.timeout.emit()
                self.assertEqual(status.text(), tr("status_synced", source="netease"))

    def test_refetch_without_lyrics_does_not_stay_searching(self):
        """보여 주던 가사가 없는데 재검색 결과를 저장하지 못하면, 찾아서 보여 줌"""
        track = self._play("곡")
        self.fetcher.reset_mock()
        self.app._on_refetched(track.track_id(), "save_failed")
        self.fetcher.fetch_async.assert_called_once_with(track)

    def test_refetch_asks_even_when_file_is_unreadable(self):
        """직접 고른 가사인지 확인하지 못하면 재검색하지 않고 알림"""
        self._play("곡")
        with unreadable_cache():
            self.app.refetch_current()
        self.fetcher.refetch_async.assert_not_called()
        self.notify.assert_called_once_with(tr("lib_storage_failed"))

    def test_recovered_settings_are_reported(self):
        """깨진 설정 파일을 되살렸거나 기본값으로 시작했음을 단축키 안내와 함께 한 번에 알림"""
        parts = (self.app._gsmtc_thread, self.app._tick_timer, self.app._hotkeys, self.app.updater, self.app._tray)
        for recovery in ("restored", "reset"):
            self.notify.reset_mock()
            self.config.welcome_done = True
            with self.subTest(recovery), mock.patch("src.config.recovery", recovery), \
                    mock.patch.multiple(self.app, _gsmtc_thread=mock.Mock(), _tick_timer=mock.Mock(),
                                        updater=mock.Mock(), _hotkeys=mock.Mock(unavailable=lambda: ["toggle_overlay"])):
                self.app.start()
                text = self.notify.call_args.args[0]
                self.assertIn(tr(f"config_{recovery}"), text)
                self.assertEqual((self.notify.call_count, text.count("\n")), (1, 1))
        self.app._tray.hide()

    def test_tray_switches(self):
        """트레이 메뉴의 스위치는 지금 상태를 보여 주고, 누르면 보이는 상태의 반대로 바뀜"""
        tray, cfg = self.app._tray, self.config.overlay

        def _states():
            tray.contextMenu().aboutToShow.emit()
            return tray._act_overlay.isChecked(), tray._act_lock.isChecked()
        self.assertEqual(_states(), (True, False))
        tray._act_lock.trigger()
        self.assertTrue(cfg.click_through)
        self.assertEqual(_states(), (True, True))
        tray._act_overlay.trigger()
        self.assertFalse(self.overlay.isVisible())
        self.assertEqual(_states(), (False, True))
        tray._act_overlay.trigger()
        self.assertTrue(self.overlay.isVisible())
        # 일시정지로 잠시 숨은 동안에는 켜짐으로 보이므로, 누르면 다시 재생해도 나타나지 않음
        with mock.patch.object(self.app, "is_overlay_visible", return_value=True):
            self.overlay.hide()
            self.assertEqual(_states()[0], True)
            tray._act_overlay.trigger()
        self.assertFalse(self.app.is_overlay_visible())

    def test_tray_items_need_a_song(self):
        tray = self.app._tray
        for playing in (False, True):
            if playing:
                self._play("곡")
            tray._update_track_actions()
            self.assertEqual([a.isEnabled() for a in tray._track_actions], [playing] * 4)

    def test_minimize_to_tray(self):
        for enabled in (True, False):
            with self.subTest(enabled=enabled):
                self.config.minimize_to_tray = enabled
                self.app.show_main_window()
                self.window.showMinimized()
                QTest.qWait(20)
                self.assertEqual(self.window.isVisible(), not enabled)
                self.app.show_main_window()   # 트레이에서 다시 열면 원래 크기로
                self.assertTrue(self.window.isVisible())
                self.assertFalse(self.window.isMinimized())
        self.window.hide()

    def test_monitor_list(self):
        combo = self.window._page_settings._cmb_monitor
        self.assertEqual(combo.count(), len(QGuiApplication.screens()))
        self.assertEqual(combo.currentIndex(), self.app.overlay_screen())

    def test_retranslate_explains_when_nothing_to_do(self):
        self.app._translator = translator = mock.Mock()
        self.app.retranslate_current()   # 재생 중인 곡이 없으면 아무 일도 하지 않음
        track_id = self._play("곡").track_id()
        self.app.retranslate_current()
        self.assertIn(tr("retranslate_no_lyrics"), self._overlay_texts())
        translator.retranslate_async.assert_not_called()
        self.app._on_lyrics_ready(track_id, [LrcLine(0, "空")], "lrclib")
        for needed, message in [(True, "notice_retranslating"), (False, "retranslate_not_needed")]:
            translator.retranslate_async.return_value = needed
            self.window._now_playing.btn_retranslate.click()
            translator.retranslate_async.assert_called_with(track_id, ["空"], "ko")
            self.assertIn(tr(message), self._overlay_texts())

    def test_tray_refetch_asks_for_chosen_lyrics(self):
        self.app.refetch_current()   # 재생 중인 곡이 없으면 아무 일도 하지 않음
        track_id = self._play("곡").track_id()
        cache.put(track_id, "lrclib", "[00:01.00]x", None)
        self.app.refetch_current()
        self.assertEqual(self.fetcher.refetch_async.call_count, 1)
        cache.replace(track_id, "netease", "[00:01.00]y", None, chosen=True)
        with mock.patch("src.ui.dialogs.confirm", return_value=False):
            self.app.refetch_current()
        self.assertEqual(self.fetcher.refetch_async.call_count, 1)

    def test_refetching_chosen_lyrics_asks_first(self):
        library = self.window._page_library
        for answer, chosen, expected in [
            (False, True, 0), (True, True, 1), (False, False, 2),
        ]:
            with self.subTest(answer=answer, chosen=chosen), \
                    mock.patch("src.ui.dialogs.confirm", return_value=answer):
                library._on_refetch("a::b", chosen)
                self.assertEqual(self.fetcher.refetch_async.call_count, expected)

    def test_deleting_chosen_lyrics_asks_first(self):
        """보관함의 휴지통을 잘못 눌러 직접 고른 가사가 사라지지 않게 함"""
        library = self.window._page_library
        for answer, chosen, left in [(False, True, True), (True, True, False), (False, False, False)]:
            with self.subTest(answer=answer, chosen=chosen), \
                    mock.patch("src.ui.dialogs.confirm", return_value=answer) as ask:
                cache.replace("a::b", "lrclib", "[00:01.00]x", None, chosen=chosen)
                library._on_delete("a::b", chosen)
                self.assertEqual(cache.get("a::b") is not None, left)
                self.assertEqual(ask.called, chosen)

    def test_prepares_next_song_once(self):
        """곡이 끝나기 20초 전에 한 번만, 오버레이가 보일 때만 준비"""
        track = self._play("곡")
        for position, visible, duration, expected in [
            (10, True, 200, 0), (179, True, 200, 0), (181, False, 200, 0), (181, True, 200, 1), (190, True, 200, 1),
        ]:
            with self.subTest(position=position, visible=visible):
                self.overlay.setVisible(visible)
                track.duration = duration
                self.app._prepare_next_track(position)
                self.assertEqual(self.fetcher.prepare_next.call_count, expected)
        self._play("길이를 모르는 곡", duration=0)
        self.app._prepare_next_track(5)
        self.app._on_media_blocked("youtube")
        self.app._prepare_next_track(190)
        self.assertEqual(self.fetcher.prepare_next.call_count, 1)


class RenamedSongTest(AppCase):
    """재생 중에 제목만 다른 언어로 바뀐 곡(怪獣 → Kaiju)의 가사와 싱크를 이어서 사용"""

    def setUp(self):
        super().setUp()
        patcher = mock.patch("src.app.save_config")
        patcher.start()
        self.addCleanup(patcher.stop)

    def _save(self, title, chosen=False) -> str:
        """이 제목으로 가사를 저장"""
        track_id = TrackInfo(title, "가수").track_id()
        cache.replace(track_id, "lrclib", f"[00:01.00]{title}", None, chosen=chosen)
        return track_id

    def _show(self, title) -> str:
        """재생해 가사까지 표시"""
        track_id = self._play(title).track_id()
        self.app._on_lyrics_ready(track_id, [LrcLine(1000, title)], "lrclib")
        self.fetcher.reset_mock()
        return track_id

    def _rename(self, title) -> TrackInfo:
        track = TrackInfo(title, "가수", duration=200.0)
        self.app._on_track_renamed(track)
        return track

    def test_lyrics_and_sync_are_kept(self):
        first = self._save("怪獣")
        self._show("怪獣")
        self.app.adjust_offset(700)
        self._rename("Kaiju")
        self.fetcher.fetch_async.assert_not_called()
        self.assertEqual((self.app._current_track_id, self.app._sync.has_lyrics(), self.app._sync.get_offset()),
                         (first, True, 700))
        # 다음에는 처음부터 바뀐 이름으로 재생해도 같은 가사와 싱크
        self._play("다른 곡")
        self.assertEqual(self._show("Kaiju"), first)
        self.assertEqual(self.app._sync.get_offset(), 700)

    def test_better_saved_name_wins(self):
        """새 이름 쪽에 직접 고른 가사나 싱크가 있거나, 지금 이름으로 가사를 찾지 못했으면 새 이름을 사용"""
        for name, prepare in [("직접 고른 가사", lambda: (self._save("怪獣"), self._save("Kaiju", chosen=True))),
                              ("맞춘 싱크", lambda: (self._save("怪獣"), self.config.track_offsets.update(
                                  {self._save("Kaiju"): 300}))),
                              ("가사를 찾지 못함", lambda: None)]:
            with self.subTest(name):
                cache.clear_all()
                self.config.track_offsets.clear()
                self.config.track_names.clear()
                self._play("앞 곡")
                prepare()
                self._show("怪獣")
                track = self._rename("Kaiju")
                self.fetcher.fetch_async.assert_called_once_with(track)
                self.assertEqual(self.app._current_track_id, "가수::kaiju")
                self.assertEqual(TrackInfo("怪獣", "가수", known_id=self.config.track_names["가수::怪獣"]).track_id(),
                                 "가수::kaiju")

    def test_both_adjusted_by_hand_are_not_merged(self):
        self._save("怪獣", chosen=True)
        self._save("Kaiju", chosen=True)
        self._show("怪獣")
        self._rename("Kaiju")
        self.assertEqual((self.app._current_track_id, self.config.track_names), ("가수::kaiju", {}))

    def test_names_are_not_linked_when_file_is_unreadable(self):
        """어느 이름에 고른 가사가 있는지 읽지 못하면 이름을 잇지 않음. 이으면 고른 가사를 다시 찾지 못함"""
        self._save("怪獣", chosen=True)
        self._show("怪獣")
        with unreadable_cache():
            track = self._rename("Kaiju")
            self.assertFalse(self.app._has_saved_lyrics("怪獣", "가수"))
        self.fetcher.fetch_async.assert_called_once_with(track)
        self.assertEqual(self.config.track_names, {})

    def test_several_names(self):
        """이름이 여러 번 바뀌어도 모두 한 곡을 가리킴"""
        first = self._save("怪獣")
        self._show("怪獣")
        for title in ("Kaiju", "괴수", "怪獣"):
            self._rename(title)
        self.assertEqual(self.config.track_names, {"가수::kaiju": first, "가수::괴수": first})
        self._save("괴물", chosen=True)
        self._rename("괴물")
        self.assertEqual(set(self.config.track_names.values()), {"가수::괴물"})
        self.assertNotIn("가수::괴물", self.config.track_names)

    def test_saved_song_is_known_by_every_name(self):
        """멈춘 채로 앱을 켰을 때 전에 저장한 곡인지 확인"""
        self.config.track_names["가수::kaiju"] = self._save("怪獣")
        self.assertEqual([self.app._has_saved_lyrics(title, "가수") for title in ("怪獣", "Kaiju", "모르는 곡")],
                         [True, True, False])


class WindowNotOpenedTest(AppCase):
    """관리 창은 처음 열 때 만들고, 그 전에 온 정보도 빠짐없이 보여 줌"""
    OPEN_WINDOW = False

    def _lyrics(self, title, translated=False):
        """곡을 재생해 가사까지 표시"""
        track_id = self._play(title).track_id()
        self.app._on_lyrics_ready(track_id, [LrcLine(i * 1000, f"{title} {i}") for i in range(30)], "lrclib")
        if translated:
            self.app._on_translation_ready(track_id, [("발음", "번역")] * 30)

    def _scenes(self):
        """재생 중에 생길 수 있는 상황들"""
        return {
            "아무 일도 없음": lambda: None,
            "번역까지 표시": lambda: (self.app._on_thumbnail(png()), self._lyrics("가", True)),
            "번역 없는 다음 곡": lambda: (self._lyrics("가", True), self.app._on_thumbnail(png()), self._lyrics("나")),
            "싱크 없는 가사": lambda: self.app._on_plain_ready(self._play("다").track_id(), "첫 줄\n둘째 줄", "lrclib"),
            "가사 없음": lambda: (self._lyrics("가"), self.app._on_fetch_failed(self._play("라").track_id())),
            "서버가 답하지 않음": lambda: (
                self._lyrics("가"), self.app._on_fetch_interrupted(self._play("라").track_id())),
            "허용되지 않은 서비스": lambda: (self._lyrics("가", True), self.app._on_media_blocked("youtube")),
            "플레이어를 닫음": lambda: (self._lyrics("가", True), self.app._on_media_ended()),
            "멈춘 곡, 한 곡 반복": lambda: (
                self.app._on_playback_changed(False), self.app._on_controls_changed(PlaybackControls(True, repeat=True)),
                self._lyrics("가"), self.app._on_repeat_changed(RepeatMode.ONE)),
            "번역 키 문제": lambda: (
                self.app._translator._set_key_problem("deepl", "k", "auth"), self._lyrics("가")),
            "구분 실패": lambda: (self.app._on_service_changed("unknown"), self._lyrics("가")),
            "트레이에서 테마 변경": lambda: (
                setattr(self.config.overlay, "theme", PRESETS["light"]), self.app.apply_overlay_style()),
        }

    def _look(self) -> dict:
        """창에 보이는 것"""
        window, view = self.app._main_window.window(), self.app._main_window.window().lyrics_view
        page = window._now_playing
        art = page.art.grab().toImage()
        return dict(
            labels=[label.text() for label in (page.lbl_title, page.lbl_artist, page.lbl_status)],
            corner=window._sidebar.mini_player.accessibleName(),
            buttons=(page.btn_pick.isHidden(), window._undo_bar._button.isEnabled()),
            playback=[(button.accessibleName(), button.isEnabled(), button.isChecked())
                      for button in page.playback.findChildren(QPushButton)],
            lyrics=[(line.text, line.pron, line.trans) for line in view._lines], message=view.message(),
            current=view._current, levels=view._levels, warning=window._service_warning,
            key_problems=window._page_settings._lbl_key_problems.text(),
            library=window._page_library._current_track_id, style=window.styleSheet(),
            art=[art.pixelColor(x, 32).getRgb() for x in range(0, 64, 9)])

    def test_same_as_window_opened_from_the_start(self):
        for name in self._scenes():
            seen = []
            for opened in (True, False):
                self.OPEN_WINDOW = opened
                self.setUp()
                self.app._gsmtc.get_position = lambda: 12.5
                self._scenes()[name]()
                self.app._tick()
                seen.append(self._look())
            with self.subTest(name):
                self.assertEqual(*seen)

    def test_not_made_during_normal_use(self):
        """재생, 단축키, 트레이, 가사 고르기만으로는 만들지 않음"""
        self._lyrics("가", True)
        self.app._tick()
        self.app.increase_font_size()
        self.app.toggle_click_through()
        self.app.adjust_offset(100)
        self.app.toggle_overlay()
        self.app.toggle_overlay()
        self.app.use_look(looks.choices(self.config.overlay)[1])
        self.app.choose_current_lyrics()
        self.app._picker.close()
        self.app.refetch_current()
        self.app._on_refetched(self.app._current_track_id, "same")
        with mock.patch("src.app.save_config", side_effect=OSError):
            self.app._save()
        self.assertFalse(self.app._main_window.is_made())
        self.app.show_main_window()
        self.assertTrue(self.app._main_window.is_visible())
        self.app._main_window.window().hide()

    def test_picker_follows_theme(self):
        """관리 창을 연 적이 없어도 가사 고르기 창이 테마 색을 따름"""
        self.config.overlay.theme = PRESETS["light"]
        self.app.apply_overlay_style()
        self._play("가")
        self.app.choose_current_lyrics()
        self.addCleanup(self.app._picker.close)
        self.assertIn(theme.window_colors(PRESETS["light"]).background, self.app._picker.styleSheet())


if __name__ == "__main__":
    unittest.main()
