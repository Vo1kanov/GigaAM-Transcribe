"""Use real Qt clicks and keyboard events without reading a user's profile."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication, QTreeWidgetItem

from appearance import FileList, FormatBox, configure_appearance
from records import FORMATS


class FormatBoxChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        configure_appearance(cls.app)

    def setUp(self):
        self.box = FormatBox()
        self.addCleanup(self.box.close)
        self.addCleanup(self.box.hidePopup)
        self.box.show()
        self.app.processEvents()

    def test_multi_select_and_single_choice(self):
        box = self.box
        spy = QSignalSpy(box.formatsChanged)
        QTest.mouseClick(box, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        menu = box.menu
        self.assertTrue(menu.isVisible())
        self.assertEqual(list(menu.checks), list(FORMATS))
        QTest.mouseClick(menu.checks["TXT"], Qt.MouseButton.LeftButton)
        self.assertTrue(menu.checks["TXT"].isChecked())
        self.assertEqual(spy.count(), 0)
        for fmt in ("VTT", "CSV", "MD"):
            check = menu.checks[fmt]
            QTest.mouseClick(check, Qt.MouseButton.LeftButton, pos=QPoint(check.width() - 15, 10))
            self.assertTrue(menu.isVisible())
        self.assertEqual(box.formats(), ["TXT", "VTT", "CSV", "MD"])
        self.assertEqual(spy.count(), 3)
        QTest.mouseClick(menu.checks["TXT"], Qt.MouseButton.LeftButton)
        self.assertEqual(box.currentText(), "VTT")
        QTest.mouseClick(menu.only["SRT"], Qt.MouseButton.LeftButton)
        self.assertFalse(menu.isVisible())
        self.assertEqual(box.formats(), ["SRT"])
        self.assertEqual(spy.count(), 5)

    def test_keyboard_and_restore(self):
        box = self.box
        box.set_formats(["docx", "srt", "invalid", "srt"])
        self.assertEqual(box.formats(), ["DOCX", "SRT"])
        box.setCurrentText("DOCX")
        self.assertEqual(box.formats(), ["DOCX"])
        box.set_formats([])
        self.assertEqual(box.formats(), ["TXT"])
        QTest.keyClick(box, Qt.Key.Key_Space)
        self.app.processEvents()
        menu = box.menu
        self.assertTrue(menu.isVisible())
        QTest.keyClick(menu.focusWidget(), Qt.Key.Key_Down)
        QTest.keyClick(menu.focusWidget(), Qt.Key.Key_Space)
        self.assertEqual(box.formats(), ["TXT", "DOCX"])
        QTest.keyClick(menu.focusWidget(), Qt.Key.Key_Return)
        self.assertFalse(menu.isVisible())
        self.assertEqual(box.formats(), ["TXT", "DOCX"])
        QTest.keyClick(box, Qt.Key.Key_End)
        self.assertEqual(box.formats(), ["SRT"])
        QTest.keyClick(box, Qt.Key.Key_Up)
        self.assertEqual(box.formats(), ["DOCX"])
        QTest.keyClick(box, Qt.Key.Key_Home)
        visited = {box.currentText()}
        for _ in range(len(FORMATS) - 1):
            QTest.keyClick(box, Qt.Key.Key_Down)
            visited.add(box.currentText())
        self.assertEqual(visited, set(FORMATS))
        box.setEnabled(False)
        box.showPopup()
        self.assertFalse(menu.isVisible())

    def test_repeat_open_and_close(self):
        for _ in range(3):
            QTest.mouseClick(self.box, Qt.MouseButton.LeftButton)
            self.app.processEvents()
            self.assertTrue(self.box.menu.isVisible())
            QTest.mouseClick(self.box, Qt.MouseButton.LeftButton)
            self.app.processEvents()
            self.assertFalse(self.box.menu.isVisible())

    def test_duration_column_on_narrow_window(self):
        columns = ["Файл", "Статус", "Аудиодорожка", "Длительность"]
        queue = FileList(columns, 0, "")
        self.addCleanup(queue.close)
        queue.resize(612, 144)
        for i in range(10):
            queue.addTopLevelItem(QTreeWidgetItem(["файл" * 20, "Ожидает", "№ 1", "12:09:00"]))
        queue.show()
        self.app.processEvents()
        self.assertGreater(queue.columnWidth(0), queue.columnWidth(2))
        self.assertEqual(queue.horizontalScrollBar().maximum(), 0)
        for index, title in enumerate(columns):
            self.assertGreaterEqual(queue.columnWidth(index), queue.header().fontMetrics().horizontalAdvance(title) + 24)
