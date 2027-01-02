"""글꼴과 배치 규칙 — 프리텐다드가 실제로 쓰이고, 크기와 간격이 8의 배수(좁은 곳은 4)인지"""
from unittest import mock

from PySide6.QtCore import QPoint, QRect
from PySide6.QtGui import QFont, QRawFont
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QAbstractSpinBox, QComboBox, QLabel, QLineEdit, QPushButton, QStackedWidget, QWidget,
)

from src import updater
from src.config import AppConfig, OverlayConfig
from src.i18n import I18n
from src.lyrics import cache
from src.ui import fonts
from src.ui.lyrics_view import LyricsView
from src.ui.main_window import MainWindow
from src.ui.overlay import LyricsOverlay
from src.ui.widgets import COLUMN_WIDTH, PAGE_MARGIN, ToggleSwitch
from tests.support import CacheCase, qt_app, unnamed_controls
from tests.test_app import AppCase


def used_font(font: QFont) -> str:
    """실제로 그릴 때 쓰는 첫 번째 글꼴"""
    return QRawFont.fromFont(font).familyName()


class FontTest(CacheCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(I18n.instance().set_language, "ko")

    def test_default_font_is_bundled(self):
        self.assertEqual(used_font(qt_app().font()), "Pretendard")
        for weight in (QFont.Normal, QFont.DemiBold, QFont.Bold):   # 없는 굵기는 번지게 흉내 내므로 모두 넣어 둠
            font = QFont(qt_app().font())
            font.setWeight(weight)
            self.assertEqual(QRawFont.fromFont(font).weight(), weight)
        self.assertEqual(MainWindow(AppConfig()).lyrics_view.font().hintingPreference(), QFont.PreferNoHinting)
        self.assertTrue((fonts._FILES / "LICENSE.txt").exists())   # 글꼴과 함께 배포해야 함

    def test_japanese_does_not_mix_fonts(self):
        """프리텐다드에는 한자가 없으므로 일본어는 가나까지 일본어 글꼴로 표시"""
        view = LyricsView()
        self.addCleanup(view.deleteLater)
        view.load(["夜の観覧車", "東京"])
        self.assertEqual({font.families()[0] for font in view._line_fonts[:2]}, {"Yu Gothic UI"})
        view.load(["새벽 산책", "Paper Lanterns"])
        self.assertEqual({font.families()[0] for font in view._line_fonts}, {"Pretendard"})

        overlay = LyricsOverlay(OverlayConfig())
        self.addCleanup(overlay.deleteLater)
        for title, family in (("夜の観覧車", "Yu Gothic UI"), ("새벽 산책", "Pretendard")):
            overlay.set_track(title, "가수")
            self.assertEqual(overlay._lbl_track.font().families()[0], family)

    def test_follows_window_language(self):
        I18n.instance().set_language("ja")
        self.assertEqual(qt_app().font().families()[0], "Yu Gothic UI")
        I18n.instance().set_language("en")
        self.assertEqual(qt_app().font().families()[0], "Pretendard")


class GridTest(AppCase):
    def setUp(self):
        # 설치한 앱에서 새 버전을 찾았을 때처럼 버튼을 모두 표시
        patcher = mock.patch.object(updater, "install_kind", lambda: updater.INSTALLED)
        patcher.start()
        self.addCleanup(patcher.stop)
        super().setUp()
        cache.put("가수::곡", "lrclib", "x", None)
        self.app.updater._on_checked(updater.Release("99.0.0", "https://x", "https://x/setup.exe"), False)
        self.window.show()

    def test_category_names_fit_in_small_window(self):
        """가장 작은 창에서 경고 표시가 모두 붙어도 분류 이름이 잘리지 않음"""
        self.addCleanup(I18n.instance().set_language, "ko")
        for lang in ("ko", "en", "ja"):
            I18n.instance().set_language(lang)
            self.window._retranslate()
            page = self.window._page_settings
            self.window.set_service_warning(True)
            self.window.set_key_problems({"deepl": "auth", "claude": "quota"})
            self.window._stack.setCurrentWidget(page)
            self.window.resize(self.window.minimumSize())
            qt_app().processEvents()
            for button in page._buttons.values():
                self.assertGreaterEqual(button.width(), button.sizeHint().width(), (lang, button.text()))

    def test_song_info_does_not_overlap(self):
        """가장 작은 창에서 제목이 길고 버튼이 모두 보여도 앨범 그림과 글이 겹치지 않고, 가사 자리도 남음"""
        self.addCleanup(I18n.instance().set_language, "ko")
        page = self.window._now_playing
        self.window._switch_page("now_playing")
        self.window.resize(self.window.minimumSize())
        for lang in ("ko", "en", "ja"):
            I18n.instance().set_language(lang)
            for title in ("곡", "とても長い曲のタイトルですから三行になります"):
                self._play(title)
                self.window.lyrics_view.load(["줄"], pick_lines=True)
                self.window.set_can_undo_sync(True)
                QTest.qWait(1)
                shown = [page.art, page.lbl_title, page.lbl_artist, page.playback, page.lbl_status, page.btn_undo_sync]

                def _area(widget):
                    return QRect(widget.mapTo(page._info, QPoint()), widget.size())
                for above, below in zip(shown, shown[1:]):
                    with self.subTest(lang, title=title, widget=below.accessibleName() or type(below).__name__):
                        self.assertLess(_area(above).bottom(), _area(below).top())
                        needed = below.heightForWidth(below.width()) if isinstance(below, QLabel) else 0
                        self.assertGreaterEqual(below.height(), needed)
                self.assertLessEqual(_area(shown[-1]).bottom(), page._info.height())
                # 네모 버튼과 재생 버튼이 한 줄에 겹치지 않고 들어감
                row = [_area(w) for w in (page.btn_pick, page.btn_retranslate, page.playback)]
                self.assertTrue(row[0].right() < row[1].left() and row[1].right() < row[2].left())
                self.assertLess(row[2].right(), page._info.width())
                self.assertGreaterEqual(page.playback.width(), page.playback.sizeHint().width())
                self.assertGreaterEqual(self.window.lyrics_view.width(), 232)

    def _views(self):
        """모든 화면과 분류를 차례로 보여 줌"""
        for page_id, page in self.window._pages.items():
            self.window._switch_page(page_id)
            for name in getattr(page, "_names", [None]):
                if name:
                    page.show_category(name)
                QTest.qWait(1)
                yield f"{page_id} {name or ''}", page

    def _shown(self, page, *kinds):
        for kind in kinds:
            for widget in page.findChildren(kind):
                inside_spin_box = isinstance(widget.parent(), QAbstractSpinBox)
                if widget.isVisible() and not inside_spin_box:
                    yield widget

    def test_control_heights(self):
        for name, page in self._views():
            for widget in self._shown(page, QPushButton, QLineEdit, QComboBox, QAbstractSpinBox, ToggleSwitch):
                with self.subTest(name, widget=f"{type(widget).__name__} {widget.accessibleName()}"):
                    self.assertEqual(widget.height() % 8, 0, widget.height())

    def test_card_heights(self):
        """설명이 한 줄인 줄까지 합친 묶음의 높이. 여러 줄 설명과 소스 목록이 있는 묶음은 제외"""
        self.window._switch_page("settings")
        for name, count in (("general", 3), ("overlay", 4), ("hotkeys", 1)):
            self.window._page_settings.show_category(name)
            QTest.qWait(1)
            cards = self.window._page_settings._stack.currentWidget().findChildren(QWidget, "cardGroup")
            self.assertEqual((len(cards), [card.height() % 8 for card in cards]), (count, [0] * count), name)

    def test_controls_have_names(self):
        """화면 읽기 프로그램이 읽을 이름이 있고, 같은 화면의 설정 줄은 식별자가 서로 다름"""
        for name, page in self._views():
            self.assertEqual(unnamed_controls(page), [], name)
            ids = []
            for widget in self._shown(page, QWidget):
                if widget.accessibleIdentifier():
                    ids.append(widget.accessibleIdentifier())
            self.assertEqual(len(ids), len(set(ids)), name)

    def _layouts(self, layout):
        """배치와 그 안에 든 배치"""
        yield layout
        for index in range(layout.count()):
            if inner := layout.itemAt(index).layout():
                yield from self._layouts(inner)

    def test_spacing(self):
        """직접 정한 여백과 간격은 4의 배수 (구분선만큼 줄인 위쪽 여백은 제외)"""
        for name, page in self._views():
            for widget in (page, *page.findChildren(QWidget)):
                if not widget.layout() or not widget.isVisible() or isinstance(
                        widget, (QComboBox, QAbstractSpinBox, QStackedWidget)):
                    continue
                for layout in self._layouts(widget.layout()):
                    margins = layout.contentsMargins()
                    values = margins.left(), margins.right(), margins.bottom(), max(0, layout.spacing())
                    with self.subTest(name, widget=type(widget).__name__, values=values):
                        self.assertFalse([value for value in values if value % 4])

    def test_left_edges_line_up(self):
        """제목과 내용의 왼쪽 끝이 모든 화면에서 같음"""
        self.assertEqual((PAGE_MARGIN % 8, COLUMN_WIDTH % 8), (0, 0))
        for name, page in self._views():
            title = page.findChild(QLabel, "pageTitle")
            if title:
                with self.subTest(name):
                    self.assertEqual(title.mapTo(page, title.rect().topLeft()).x(), PAGE_MARGIN)
