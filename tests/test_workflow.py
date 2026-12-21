"""Integration checks with real queue, settings and export dialogs in a scratch profile."""
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
import wave

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings, QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMenu, QPushButton

from app import main
from appearance import FormatBox
from records import FORMATS, SUFFIXES
from window import Window, configure_appearance


WORDS = [(1.2, 1.8, "Пример"), (1.9, 2.5, "речи.")]


class WorkflowChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        configure_appearance(cls.app)

    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(temp)
        self.enterContext(patch.dict(os.environ, {"GIGAAM_PROFILE_DIR": temp}))
        self.enterContext(patch("window.model_files_present", return_value=True))
        self.enterContext(patch("window.verify_model"))
        self.input = self.root / "Видео" / "Первая" / "Моя речь.WAV"
        self.input.parent.mkdir(parents=True)
        with wave.open(str(self.input), "wb") as stream:
            stream.setparams((1, 2, 16000, 0, "NONE", ""))
            stream.writeframes(bytes(3 * 16000 * 2))
        (self.input.parent / "skip.md").touch()

    def new_window(self):
        w = Window(self.root / "models" / "test")
        self.addCleanup(w.close)
        w.show()
        self.app.processEvents()
        return w

    def wait_for(self, done):
        end = time.monotonic() + 10
        while not done() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.01)
        self.assertTrue(done())

    def test_folder_queue_export_restart_and_delete(self):
        settings = QSettings(str(self.root / "settings.ini"), QSettings.Format.IniFormat)
        settings.setValue("format", "DOCX")
        settings.sync()
        w = self.new_window()
        self.assertEqual(w.format_box.formats(), ["DOCX"])
        with patch.object(QFileDialog, "getExistingDirectory", return_value=str(self.root / "Видео")):
            w.add_folder_button.click()
        self.wait_for(lambda: not w.scanning and not w.probing)
        self.assertEqual(len(w.pending), 1)
        self.assertEqual(w.pending[0].text(3), "00:03")
        w.format_box.set_formats(FORMATS)
        w.timecodes.setChecked(False)
        w.close()
        w = self.new_window()
        self.assertEqual(w.format_box.formats(), list(FORMATS))
        self.assertEqual(len(w.pending), 1)
        self.assertFalse(w.timecodes.isChecked())

        def fake_recognition(source, cancel, progress, **kwargs):
            kwargs["remaining"](68)
            progress("Распознавание", 40)
            time.sleep(0.25)
            return WORDS

        with patch.object(w.engine, "recognize", side_effect=fake_recognition) as transcribe:
            w.start_button.click()
            self.wait_for(w.eta.isVisible)
            self.assertIn("01:", w.eta.text())
            self.wait_for(lambda: w.job is None)
            self.assertTrue(w.eta.isHidden())
            transcribe.assert_called_once()
            self.assertTrue(transcribe.call_args.kwargs["return_words"])
        self.assertEqual(json.loads(w.queue_path.read_text(encoding="utf-8")), [])
        self.assertEqual(w.listing.topLevelItemCount(), 1)
        item = w.listing.topLevelItem(0)
        files = [Path(p) for p in item.data(2, Qt.ItemDataRole.UserRole)]
        self.assertEqual([p.suffix for p in files], list(SUFFIXES))
        self.assertEqual(files[0].read_text("utf-8"), "Пример речи.")
        files[0].unlink()
        with patch.object(w, "open_history_path") as open_path:
            w.open_history_item(item, 1)
            open_path.assert_called_once_with(files[1])
        w.listing.setCurrentItem(item)
        QTest.keyClick(w.listing, Qt.Key.Key_Delete)
        self.assertEqual(w.history.rows(), [])
        self.assertTrue(all(path.is_file() for path in files[1:]))

    def test_reexport_from_menu_without_source_or_model(self):
        w = self.new_window()
        w.history.save(w.output_dir, self.input, ".txt", WORDS, False)
        w.refresh_history()
        self.input.unlink()
        Path(w.history.last_row[2]).unlink()
        self.app.processEvents()
        pos = w.listing.visualItemRect(w.listing.topLevelItem(0)).center()
        seen = []

        def choose():
            menu = self.app.activePopupWidget()
            if isinstance(menu, QMenu):
                action = next(a for a in menu.actions() if a.text().startswith("Экспортировать"))
                menu.setActiveAction(action)
                QTimer.singleShot(40, select_vtt)
                QTest.keyClick(menu, Qt.Key.Key_Return)

        def select_vtt():
            dialog = self.app.activeModalWidget()
            if dialog is None:
                return
            try:
                box = dialog.findChild(FormatBox)
                box.set_formats(["VTT", "CSV"])
                seen.extend(box.formats())
                next(b for b in dialog.findChildren(QPushButton) if b.text() == "Экспортировать").click()
            finally:
                dialog.close()

        with patch.object(w.engine, "recognize") as recognize:
            QTimer.singleShot(30, choose)
            w.history_menu(pos)
            recognize.assert_not_called()
        self.assertEqual(seen, ["VTT", "CSV"])
        self.assertEqual(w.listing.topLevelItemCount(), 2)
        self.assertIn("00:00:01.200", next(w.output_dir.glob("*.vtt")).read_text("utf-8"))
        self.assertEqual(w.format_box.formats(), ["TXT"])

    def test_cli_batch_one_decode(self):
        txt, vtt = self.root / "t.txt", self.root / "t.vtt"
        argv = ["app.py", "--transcribe", str(self.input), "--output", str(txt),
                "--output", str(vtt), "--no-timecodes"]
        with patch("sys.argv", argv), patch("app.Transcriber.recognize", return_value=WORDS) as transcribe, \
                patch("app.RotatingFileHandler"), patch("app.logging.basicConfig"):
            self.assertEqual(main(), 0)
            transcribe.assert_called_once()
        self.assertEqual(txt.read_text("utf-8"), "Пример речи.")
        self.assertIn("00:00:01.200", vtt.read_text("utf-8"))
