"""AppController와 설정 창의 연결. 감지 스레드와 전역 단축키는 시작하지 않음"""
import unittest
from unittest import mock

from PySide6.QtCore import QBuffer
from PySide6.QtGui import QPixmap

from src.app import AppController
from src.config import AppConfig
from src.lyrics import fetcher as fetcher_module
from src.media.base import TrackInfo
from tests.support import CacheCase


def png() -> bytes:
    """앨범 그림으로 쓸 작은 이미지"""
    pixmap = QPixmap(10, 10)
    pixmap.fill()
    buffer = QBuffer()
    buffer.open(QBuffer.WriteOnly)
    pixmap.save(buffer, "PNG")
    return buffer.data().data()


class AppTest(CacheCase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(fetcher_module, "_WARM_UPS", {})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.config = AppConfig()
        self.config.overlay.click_through = False
        self.app = AppController(self.config)
        self.app._fetcher = self.fetcher = mock.Mock()
        self.overlay, self.window = self.app._overlay, self.app._main_window
        self.overlay.show()
        self.addCleanup(self._close)

    def _close(self):
        self.app._translator.shutdown()
        self.overlay.hide()
        self.window.deleteLater()
        self.overlay.deleteLater()

    def _play(self, title, duration=200.0) -> TrackInfo:
        track = TrackInfo(title, "가수", duration=duration)
        self.app._on_track_changed(track)
        return track

    def test_hidden_overlay_searches_when_shown(self):
        self.app.set_overlay_visible(False)
        track = self._play("곡")
        self.app.toggle_click_through()
        self.assertFalse(self.app.is_overlay_visible())
        self.fetcher.fetch_async.assert_not_called()
        self.app.set_overlay_visible(True)
        self.fetcher.fetch_async.assert_called_once_with(track)

    def test_width_setting_keeps_dragged_height(self):
        """드래그로 키운 높이가 너비만 바꿔도 줄어들던 문제"""
        self.overlay.resize(2500, 900)
        self.overlay.save_geometry_to_config()
        self.overlay.geometry_changed.emit()
        self.window._spn_overlay_w.setValue(720)
        self.assertEqual((self.config.overlay.width, self.config.overlay.height), (720, 900))

    def test_double_click_updates_settings(self):
        self.overlay.mouseDoubleClickEvent(None)
        self.assertTrue(self.config.overlay.click_through)
        self.assertTrue(self.window._toggle_click_through.is_checked())

    def test_album_art_of_previous_song_is_cleared(self):
        art = self.window._album_art
        self._play("곡1")
        self.app._on_thumbnail(png())
        self.assertFalse(art.pixmap().isNull())
        self._play("곡1")   # 같은 곡의 정보가 다시 와도 유지
        self.assertFalse(art.pixmap().isNull())
        self._play("곡2")
        self.assertTrue(art.pixmap().isNull())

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
        self.app._on_media_blocked()
        self.app._prepare_next_track(190)
        self.assertEqual(self.fetcher.prepare_next.call_count, 1)


if __name__ == "__main__":
    unittest.main()
