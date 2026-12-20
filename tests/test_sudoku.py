"""Regression checks for the classic-only Sudoku easter egg."""
import os
import random
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QSettings, QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QMessageBox, QPushButton, QStackedWidget

from sudoku import BOX, COL, DIGITS, PEERS, ROW, Round, generate, unique
from window import Window, configure_appearance


class SudokuRules(unittest.TestCase):
    def test_classic_generation(self):
        for seed in range(25):
            with self.subTest(seed=seed):
                solution, givens = generate(random.Random(seed))
                for groups in (ROW, COL, BOX):
                    for group in range(9):
                        self.assertEqual({solution[i] for i in range(81) if groups[i] == group}, set(DIGITS))
                self.assertTrue(all(not given or given == answer for given, answer in zip(givens, solution)))
                self.assertGreater(givens.count(0), 0)
                self.assertTrue(unique(givens, budget=10000))

    def test_notes_lives_and_completion(self):
        game = Round()
        cell = next(i for i, value in enumerate(game.values) if not value)
        correct = game.solution[cell]
        wrong = correct % 9 + 1
        self.assertEqual(game.enter(cell, wrong, pencil=True), "note")
        self.assertEqual(game.lives, 3)
        self.assertEqual(game.enter(cell, wrong), "wrong")
        self.assertEqual(game.lives, 2)
        for peer in PEERS[cell]:
            game.notes[peer].add(correct)
        self.assertEqual(game.enter(cell, correct), "correct")
        self.assertTrue(all(correct not in game.notes[peer] for peer in PEERS[cell]))
        for i, value in enumerate(game.solution):
            if not game.values[i]:
                game.enter(i, value)
        self.assertTrue(game.finished)
        self.assertEqual(game.values, game.solution)


class SudokuWindowChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        configure_appearance(cls.app)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        model = self.folder / "models" / "test"
        settings = QSettings(str(self.folder / "settings.ini"), QSettings.Format.IniFormat)
        with patch("window.QSettings", return_value=settings), patch("window.default_model_dir", return_value=model):
            self.window = Window(model)
        self.addCleanup(self.window.close)
        self.window.show()
        self.app.processEvents()
        title = self.window.title
        start = QPoint(12, title.height() // 2)
        end = start + QPoint(60, 0)
        with patch("window.default_model_dir", return_value=model):
            QTest.mousePress(title, Qt.MouseButton.LeftButton, pos=start)
            QTest.mouseMove(title, end)
            QTest.mouseRelease(title, Qt.MouseButton.LeftButton, pos=end)
        self.app.processEvents()
        self.game = self.window.game_dialog
        self.assertIsNotNone(self.game)
        self.addCleanup(self.game.close)

    def test_direct_open_restart_and_resume(self):
        dialog = self.game
        self.assertTrue(dialog.isVisible())
        self.assertTrue(dialog.board.isVisible())
        self.assertFalse(dialog.findChildren(QStackedWidget))
        self.assertEqual(dialog.name.text(), "Классическое")
        self.assertTrue(dialog.tick.isActive())
        initial = dialog.game
        new_button = next(button for button in dialog.findChildren(QPushButton) if button.text() == "Новая игра")
        with patch("sudoku_ui.QMessageBox.question", return_value=QMessageBox.StandardButton.No):
            new_button.click()
        self.assertIs(dialog.game, initial)
        with patch("sudoku_ui.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes):
            new_button.click()
        self.assertIsNot(dialog.game, initial)
        self.assertEqual(dialog.game.lives, 3)
        self.assertEqual(dialog.clock.text(), "00:00")
        self.assertTrue(dialog.board.isVisible())
        current = dialog.game
        dialog.hide()
        self.assertFalse(dialog.tick.isActive())
        self.window.open_sudoku()
        self.assertIs(dialog.game, current)
        self.assertTrue(dialog.tick.isActive())

    def test_record_compatibility_and_win(self):
        dialog = self.game
        with closing(dialog.database()) as db, db:
            db.executemany("INSERT INTO wins VALUES(?,?,?)", [
                ("classic", 23, "01.01.2026"), ("killer", 1, "02.01.2026"),
            ])
        for i, value in enumerate(dialog.game.solution):
            if not dialog.game.values[i]:
                dialog.pick(i)
                dialog.input_digit(value)
        self.assertTrue(dialog.game.finished)
        self.assertFalse(dialog.tick.isActive())

        visible_labels = []

        def capture_records():
            records = next(child for child in dialog.findChildren(QDialog)
                           if child.windowTitle() == "Рекорды судоку")
            visible_labels.extend(label.text() for label in records.findChildren(QLabel))
            records.accept()

        QTimer.singleShot(0, capture_records)
        dialog.records()
        self.assertTrue(any("00:23" in text for text in visible_labels))
        self.assertFalse(any("02.01.2026" in text for text in visible_labels))
        with closing(sqlite3.connect(self.folder / "sudoku.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT mode, COUNT(*) FROM wins GROUP BY mode ORDER BY mode").fetchall(),
                             [("classic", 2), ("killer", 1)])
