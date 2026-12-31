"""가사 고르기 창 — 화면 없이 가짜 검색 결과로 확인"""
import unittest

from PySide6.QtCore import QObject, Signal

from src.lyrics.candidates import FoundLyrics
from src.lyrics.matching import Candidate
from src.media.base import TrackInfo
from src.ui.lyrics_picker import LyricsPicker, preview_text
from tests.support import qt_app, unnamed_controls

TRACK = TrackInfo("LADY", "Kenshi Yonezu", duration=207)
LYRICS = {"lrc_text": "[01:05.00]a", "plain_text": None, "source": "netease"}


class FakeSearch(QObject):
    """요청만 기록하고, 결과는 테스트가 직접 보냄"""
    found = Signal(int, str, list)
    failed = Signal(int, str)
    loaded = Signal(object, object)

    def __init__(self):
        super().__init__()
        self.started, self.requested = [], []

    def start(self, queries, _sources):
        self.started.append(queries)
        return len(self.started)

    def load(self, found):
        self.requested.append(found)


def song(source, title, artist="Kenshi Yonezu", duration=207, data=1):
    return FoundLyrics(source, Candidate([title], [artist], duration, data=data))


class PickerTest(unittest.TestCase):
    def setUp(self):
        qt_app()
        self.search = FakeSearch()
        self.picker = LyricsPicker(self.search, TRACK, ["netease", "local", "lrclib", "musixmatch"])
        self.addCleanup(self.picker.deleteLater)
        self.picked = []
        self.picker.picked.connect(lambda *args: self.picked.append(args))

    def _titles(self) -> list[str]:
        items = [self.picker._list.item(i) for i in range(self.picker._list.count())]
        return [item.text().splitlines()[0] for item in items]

    def test_controls_have_names(self):
        self.assertEqual(unnamed_controls(self.picker), [])

    def test_pick(self):
        """가사를 받은 뒤에만 사용할 수 있고, 누르면 고른 가사를 알림"""
        found = song("netease", "LADY")
        self.search.found.emit(1, "netease", [found])
        self.assertFalse(self.picker._btn_use.isEnabled())
        self.picker._list.setCurrentRow(0)
        self.assertEqual(self.search.requested, [found])
        self.assertFalse(self.picker._btn_use.isEnabled())
        self.search.loaded.emit(found, LYRICS)
        self.assertEqual(self.picker._preview.toPlainText(), "1:05   a")
        self.picker._btn_use.click()
        self.assertEqual(self.picked, [(TRACK.track_id(), LYRICS)])

    def test_selection_survives_late_results(self):
        """고르는 사이 다른 소스의 결과가 와서 순서가 바뀌어도 선택 유지"""
        late, first = song("lrclib", "LADY", data={"lrc_text": None, "plain_text": "x"}), song("netease", "딴 곡")
        self.search.found.emit(1, "netease", [first])
        self.picker._list.setCurrentRow(0)
        self.search.loaded.emit(first, LYRICS)
        self.search.found.emit(1, "lrclib", [late])
        self.assertEqual(self._titles(), ["LADY", "딴 곡"])
        self.assertIs(self.picker._selected(), first)
        self.assertTrue(self.picker._btn_use.isEnabled())
        self.assertEqual(self.search.requested, [first])

    def test_new_search_replaces_results(self):
        self.search.found.emit(1, "netease", [song("netease", "이전")])
        self.picker._list.setCurrentRow(0)
        self.picker._edit_title.setText("새 제목")
        self.picker._btn_search.click()
        self.assertEqual(self.search.started[1], [("Kenshi Yonezu", "새 제목")])
        self.assertEqual((self._titles(), self.picker._selected()), ([], None))
        self.search.found.emit(1, "lrclib", [song("lrclib", "늦게 온 이전 결과")])
        self.assertEqual(self._titles(), [])
        self.picker._edit_title.clear()
        self.picker._edit_artist.clear()
        self.picker._btn_search.click()   # 검색어가 없으면 검색하지 않음
        self.assertEqual(len(self.search.started), 2)

    def test_failed_lyrics_can_be_retried(self):
        found, other = song("netease", "LADY"), song("netease", "LADY 2", data=2)
        self.search.found.emit(1, "netease", [found, other])
        self.picker._list.setCurrentRow(0)
        self.search.loaded.emit(found, None)
        self.assertFalse(self.picker._btn_use.isEnabled())
        self.picker._list.setCurrentRow(1)
        self.picker._list.setCurrentRow(0)
        self.assertEqual(self.search.requested, [found, other, found])

    def test_status(self):
        status = self.picker._lbl_status.text
        searching = status()
        self.search.failed.emit(1, "musixmatch")
        self.search.found.emit(1, "netease", [])
        self.assertTrue(status().startswith(searching))
        self.assertIn("Musixmatch", status())
        self.search.found.emit(1, "lrclib", [])
        self.assertFalse(status().startswith(searching))

    def test_plain_preview(self):
        self.assertEqual(preview_text({"lrc_text": None, "plain_text": "a\nb"}), "a\nb")


if __name__ == "__main__":
    unittest.main()
