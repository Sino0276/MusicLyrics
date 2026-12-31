"""확인·이름 입력·색 고르기 창"""
import re
from pathlib import Path
from unittest import mock

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QInputMethodEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QLabel, QWidget

from src.config import ThemeConfig
from src.i18n import I18n, tr
from src.lyrics import cache
from src.ui import dialogs, theme
from src.ui.color_dialog import ColorDialog, ScreenPicker, parse_hex
from src.ui.dialogs import ConfirmDialog, TextDialog
from src.ui.library import LibraryPage
from src.ui.overlay_colors import PRESETS
from tests.support import CacheCase, unnamed_controls


class DialogCase(CacheCase):
    def _open(self, dialog):
        """창을 화면에 띄우지 않고 연 상태로 만듦"""
        self.addCleanup(dialog.deleteLater)
        dialog.setAttribute(Qt.WA_DontShowOnScreen)
        dialog.fit()
        dialog.show()
        return dialog


class SmallDialogTest(DialogCase):
    def test_enter_does_not_delete(self):
        """Enter: 보통은 실행, 지우는 창에서는 취소"""
        for danger, expected in ((False, QDialog.Accepted), (True, QDialog.Rejected)):
            with self.subTest(danger=danger):
                dialog = self._open(ConfirmDialog("제목", "지울까요?", "지우기", danger=danger))
                QTest.keyClick(dialog, Qt.Key_Return)
                self.assertEqual((dialog.isVisible(), dialog.result()), (False, expected.value))

    def test_text_is_not_cut(self):
        """긴 문구도 모두 보이고 높이는 8의 배수. 이름 속의 태그는 글자 그대로 표시"""
        self.addCleanup(I18n.instance().set_language, "ko")
        self.addCleanup(theme.use_theme, ThemeConfig())
        for language, preset in (("ko", "green"), ("en", "light"), ("ja", "pink")):
            I18n.instance().set_language(language)
            theme.use_theme(PRESETS[preset])
            dialog = self._open(ConfirmDialog(
                tr("lib_clear_title"), tr("theme_delete_confirm", name="<b>긴 이름</b> " * 6),
                tr("lib_clear_accept"), tr("lib_confirm_clear_details")))
            with self.subTest(language):
                self.assertEqual(dialog.height() % 8, 0)
                for label in dialog.findChildren(QLabel):
                    self.assertEqual(label.textFormat(), Qt.PlainText)
                    self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))
                self.assertEqual(dialog.grab().toImage().pixelColor(2, 2).name(), theme.colors().background)

    def test_color_of_unused_dialog_is_not_inherited(self):
        """띄우지 않고 지운 창의 색이 같은 메모리에 생긴 다음 창에 남아, 가끔 다른 테스트가 실패했음"""
        self.addCleanup(theme.use_theme, ThemeConfig())
        self._open(ConfirmDialog("계속 열려 있는 창", "?", "네"))   # 다른 창이 남아 있을 때만 생김
        wrong = 0
        for _ in range(20):
            theme.use_theme(PRESETS["green"])
            ConfirmDialog("띄우지 않는 창", "?", "네")
            theme.use_theme(PRESETS["pink"])
            dialog = ConfirmDialog("다음 창", "?", "네")
            dialog.setAttribute(Qt.WA_DontShowOnScreen)
            dialog.show()
            wrong += dialog.grab().toImage().pixelColor(2, 2).name() != theme.colors().background
        self.assertEqual(wrong, 0)

    def test_name_is_required(self):
        dialog = self._open(TextDialog("저장", "이름", "저장", "내 테마 1"))
        typed = QInputMethodEvent()   # QTest.keyClicks는 한글을 입력하면 파이썬까지 종료됨
        typed.setCommitString("밤")
        QGuiApplication.sendEvent(dialog.edit, typed)   # 추천 이름이 선택되어 있어 바로 입력하면 바뀜
        self.assertEqual(dialog.value(), "밤")
        for text, enabled in (("  ", False), (" 낮 ", True)):
            dialog.edit.setText(text)
            self.assertEqual((dialog.btn_accept.isEnabled(), dialog.value()), (enabled, text.strip()))

    def test_controls_have_names(self):
        """화면 읽기 프로그램이 읽을 이름"""
        for dialog in (ConfirmDialog("제목", "지울까요?", "지우기"), TextDialog("저장", "이름", "저장"),
                       ColorDialog("현재 가사", QColor("#35D07F"), ["#FFFFFF"])):
            self.assertEqual(unnamed_controls(self._open(dialog)), [], type(dialog).__name__)

    def test_buttons_come_last(self):
        """Tab 키와 화면 읽기 프로그램이 내용을 먼저 지나고, 취소와 실행이 마지막에 옴"""
        dialog = self._open(TextDialog("저장", "이름", "저장", "낮"))
        dialog.activateWindow()
        dialog.edit.setFocus()
        for expected in (dialog.btn_cancel, dialog.btn_accept, dialog.edit):
            dialog.focusNextChild()
            self.assertIs(dialog.focusWidget(), expected)
        self.assertEqual(dialog.findChildren(QWidget, options=Qt.FindDirectChildrenOnly)[-2:],
                         [dialog.btn_cancel, dialog.btn_accept])

    def test_stays_in_front_without_window(self):
        """관리 창이 닫혀 있을 때(트레이) 연 창은 다른 프로그램에 가려지지 않음"""
        parent = QWidget()
        self.addCleanup(parent.deleteLater)
        for owner, on_top in ((None, True), (parent, False)):
            dialog = ConfirmDialog("제목", "?", "네", parent=owner)
            self.assertEqual(bool(dialog.windowFlags() & Qt.WindowStaysOnTopHint), on_top)

    def test_answer(self):
        for result, expected in ((QDialog.Accepted, "낮"), (QDialog.Rejected, None)):
            with mock.patch.object(TextDialog, "exec", return_value=result), \
                    mock.patch.object(TextDialog, "bring_to_front"):
                self.assertEqual(dialogs.ask_text(None, "저장", "이름", "저장", "낮"), expected)

    def test_qt_dialogs_are_not_used(self):
        """Qt가 만든 창은 앱과 모양이 다름"""
        for path in Path("src").rglob("*.py"):
            with self.subTest(path):
                self.assertIsNone(re.search(r"\b(QMessageBox|QInputDialog|QColorDialog)[.(]", path.read_text("utf-8")))


class ClearLyricsTest(CacheCase):
    def test_asks_before_clearing(self):
        """몇 곡이 지워지는지 알리고, 확인한 뒤에만 지움"""
        cache.put("a::찾음", "lrclib", "[00:01.00]x", None)
        cache.put("a::없음", "none", None, None)
        page = LibraryPage()
        self.addCleanup(page.deleteLater)
        for clear, count, danger, left in ((page._on_clear_failed, 1, False, ["a::찾음"]), (page._on_clear_all, 1, True, [])):
            before = [entry["track_id"] for entry in cache.list_all()]
            for answer, expected in ((False, before), (True, left)):
                with mock.patch("src.ui.dialogs.confirm", return_value=answer) as ask:
                    clear(count)
                self.assertIn(str(count), ask.call_args.args[2])
                self.assertEqual(ask.call_args.kwargs.get("danger", False), danger)
                self.assertCountEqual([entry["track_id"] for entry in cache.list_all()], expected)


class ColorDialogTest(DialogCase):
    def _dialog(self, color="#00e676"):
        return self._open(ColorDialog("현재 가사", QColor(color), [p.highlight for p in PRESETS.values()]))

    def test_color_is_kept(self):
        """열었다가 그대로 사용하면 색이 조금도 바뀌지 않음"""
        for color in ("#00e676", "#0d1117", "#e6edf3", "#ffffff", "#000000", "#777777"):
            with self.subTest(color):
                self.assertEqual(self._dialog(color).color().name(), color)

    def test_parse_hex(self):
        for text, expected in (("#12AB34", "#12ab34"), ("fff", "#ffffff"), (" 123456 ", "#123456"),
                               ("#12", None), ("red", None), ("", None), ("#12345", None)):
            with self.subTest(text):
                color = parse_hex(text)
                self.assertEqual(color and color.name(), expected)

    def test_typing_code(self):
        dialog = self._dialog()
        dialog.edit.selectAll()
        QTest.keyClicks(dialog.edit, "#ff00")
        self.assertFalse(dialog.btn_accept.isEnabled())
        QTest.keyClicks(dialog.edit, "00")
        self.assertTrue(dialog.btn_accept.isEnabled())
        self.assertEqual(dialog.color().name(), "#ff0000")
        self.assertEqual((dialog.field.x_value, dialog.field.y_value), (1, 0))

    def test_sliders(self):
        """색상판의 모서리와 막대를 누름. 회색을 거쳐도 보고 있던 색상으로 돌아옴"""
        dialog = self._dialog("#0000ff")
        field, right = dialog.field, dialog.field.width() - 1
        for point, expected in ((QPoint(-1, 0), "#ffffff"),   # QTest는 (0, 0)을 가운데로 봄
                                (QPoint(0, field.height() - 1), "#000000"),
                                (QPoint(right, 0), "#0000ff")):
            QTest.mouseClick(field, Qt.LeftButton, pos=point)
            self.assertEqual((dialog.color().name(), dialog.edit.text()), (expected, expected.upper()))
        for x in (0, dialog.hue.width() - 1):   # 막대의 양 끝은 모두 빨강
            QTest.mouseClick(dialog.hue, Qt.LeftButton, pos=QPoint(x, 8))
            self.assertEqual(dialog.color().name(), "#ff0000")
        QTest.keyClick(field, Qt.Key_Left, Qt.ShiftModifier)
        self.assertEqual(dialog.color().name(), "#ff1919")

    def test_suggestions(self):
        """기본 테마의 색을 겹치지 않게 추천"""
        dialog = self._dialog()
        names = [swatch.color.name() for swatch in dialog.swatches]
        self.assertEqual(len(names), len(set(names)))
        dialog.swatches[1].click()
        self.assertEqual(dialog.color().name(), names[1])

    def test_pick_from_screen(self):
        """화면에서 고르면 그 색을, 취소하면 원래 색을 씀. 어느 쪽이든 창이 다시 보임"""
        dialog = self._dialog()
        for color, expected in ((None, "#00e676"), (QColor("#123456"), "#123456")):
            with mock.patch.object(ScreenPicker, "show"):
                dialog.setWindowOpacity(0)
                dialog._show_screens()
            self.assertEqual(len(dialog._screens), len(QGuiApplication.screens()))
            dialog._screens[0].picked.emit(color)
            self.assertEqual((dialog.color().name(), dialog.windowOpacity(), dialog._screens), (expected, 1, []))

    def test_screen_color(self):
        """화면 배율이 달라도 누른 자리의 색을 읽음"""
        picker = ScreenPicker(QGuiApplication.primaryScreen())
        self.addCleanup(picker.deleteLater)
        picker._shot = mock.Mock(devicePixelRatio=lambda: 2.0)
        picker._image.fill(QColor("#111111"))
        picker._image.setPixelColor(20, 40, QColor("#abcdef"))
        self.assertEqual(picker.color_at(QPointF(10, 20)).name(), "#abcdef")
        self.assertEqual(picker.color_at(QPointF(99999, -5)).name(), "#111111")
