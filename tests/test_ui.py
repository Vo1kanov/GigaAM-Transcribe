"""Exercise the actual Qt widgets with a temporary profile, without downloading a model."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QMimeData, QPoint, QSettings, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from window import Window, configure_appearance


class WindowChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        configure_appearance(cls.app)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        model = self.folder / "models" / "test"
        settings = QSettings(str(self.folder / "settings.ini"), QSettings.Format.IniFormat)
        with patch("window.QSettings", return_value=settings), patch("window.default_model_dir", return_value=model):
            self.w = Window(model)
        self.addCleanup(self.w.close)
        self.w.resize(660, 580)
        self.w.show()
        self.app.processEvents()

    def test_drop_resize_and_remove(self):
        w = self.w
        self.assertTrue(w.download_button.isVisible())
        self.assertLessEqual(w.minimumSizeHint().width(), w.width())
        self.assertFalse(w.start_button.isEnabled())
        self.assertFalse(w.progress.isVisible())
        files = [self.folder / name for name in ("Видео.mp4", "Звук.wav", "Запись.m4a")]
        for file in files:
            file.touch()
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(file)) for file in files])
        args = (QPoint(80, 175), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        for event in (QDragEnterEvent(*args), QDropEvent(*args)):
            self.app.sendEvent(w, event)
            self.assertTrue(event.isAccepted())
        for i, file in enumerate(files):
            w.add_history_row(("2026-01-01T10:20:30", file.name, "example.docx", i))
        self.app.processEvents()
        for view, column in ((w.queue, 0), (w.listing, 1)):
            self.assertEqual(view.topLevelItemCount(), 3)
            self.assertGreater(view.columnWidth(column), view.columnWidth(2))
            self.assertTrue(view.viewport().rect().contains(view.visualRect(view.model().index(2, column))))
        self.assertFalse(w.queue.topLevelItem(0).icon(0).isNull())
        w.queue.setCurrentItem(w.queue.topLevelItem(0))
        w.remove_button.click()
        self.assertEqual([item.text(0) for item in w.pending], [file.name for file in files[1:]])

    def test_formats_and_progress(self):
        w = self.w
        self.assertTrue(w.timecodes.isChecked())
        QTest.mouseClick(w.timecodes, Qt.MouseButton.LeftButton)
        self.assertFalse(w.timecodes.isChecked())
        QTest.keyClick(w.format_box, Qt.Key.Key_End)
        self.assertEqual(w.format_box.currentText(), "SRT")
        self.assertFalse(w.timecodes.isVisible())
        QTest.keyClick(w.format_box, Qt.Key.Key_Up)
        self.assertEqual(w.format_box.currentText(), "DOCX")
        self.assertTrue(w.timecodes.isVisible())
        self.assertFalse(w.timecodes.isChecked())
        message = "Распознавание аудиодорожки из видео с длинным названием в очереди"
        w.show_progress(message, 50)
        self.app.processEvents()
        self.assertTrue(w.progress.isVisible())
        self.assertNotEqual(w.status.text(), message)
        w.resize(1200, 680)
        self.app.processEvents()
        self.assertEqual(w.status.text(), message)

    def test_header_with_and_without_model(self):
        w = self.w
        self.assertIn("492 МБ", w.model_status.text())
        w.model_invalid = True
        w.update_controls()
        self.app.processEvents()
        self.assertEqual(w.download_button.text(), "Восстановить")
        self.assertLessEqual(w.minimumSizeHint().width(), w.width())
        w.model_invalid = False
        with patch("window.model_files_present", return_value=True):
            w.update_controls()
            for width in (660, 840, 1200):
                w.resize(width, 600)
                self.app.processEvents()
                self.assertEqual(w.model_status.text(), "GigaAM-v4 RNN-T")
                self.assertTrue(w.download_button.isHidden())
                label, button = w.model_status.geometry(), w.import_button.geometry()
                self.assertLessEqual(abs(label.center().y() - button.center().y()), 1)
                self.assertIn(button.left() - label.right(), range(8, 21))
                self.assertLess(w.title.geometry().right(), label.left())

    def test_glow_tracks_pointer_then_rests(self):
        w = self.w
        page = w.centralWidget()
        # Send logical coordinates directly to the Qt window. Offscreen displays
        # may be smaller than the application at high DPI.
        handle = w.windowHandle()

        def sample():
            self.app.processEvents()
            frame = page.grab().toImage()
            scale = frame.devicePixelRatio()
            return tuple(frame.pixelColor(round(x * scale), round(200 * scale)).green()
                         for x in (10, page.width() - 10))

        self.app.sendEvent(handle, QEvent(QEvent.Type.Leave))
        rest = sample()
        QTest.mouseMove(handle, QPoint(10, 200))
        left = sample()
        self.assertGreater(left[0], rest[0] + 8)
        self.assertEqual(left[1], rest[1])
        viewport = w.queue.viewport()
        QTest.mouseMove(handle, viewport.mapTo(w, QPoint(viewport.width() - 8, 25)))
        right = sample()
        self.assertEqual(right[0], rest[0])
        self.assertGreater(right[1], rest[1] + 8)
        QTest.qWait(100)
        self.assertEqual(right, sample())
        self.app.sendEvent(handle, QEvent(QEvent.Type.Leave))
        self.assertEqual(rest, sample())
