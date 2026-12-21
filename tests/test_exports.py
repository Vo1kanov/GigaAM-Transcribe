import csv
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from docx import Document

from records import History, SUFFIXES, export_file, plain_text, read_subtitles, sentence_lines


class ExportChecks(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.history = History(self.root)
        self.folder = self.root / "Результаты"
        self.source = Path("Новая запись.mp4")
        self.words = [(0.01, 1.22, "Первая"), (1.3, 2.45, "фраза."), (2.5, 3.25, "Вторая!")]

    def test_six_files_one_history_entry(self):
        paths = self.history.save_many(self.folder, self.source, SUFFIXES, self.words, False)
        self.assertEqual(len(paths), 6)
        self.assertEqual(len({p.stem for p in paths}), 1)
        txt, docx, md, srt, vtt, csv_file = paths
        self.assertEqual(txt.read_text("utf-8"), "Первая фраза.\nВторая!")
        self.assertEqual([p.text for p in Document(docx).paragraphs], [self.source.name, "Первая фраза.", "Вторая!"])
        self.assertEqual(md.read_text("utf-8"), "# Новая запись.mp4\n\nПервая фраза.\n\nВторая!\n")
        self.assertEqual(read_subtitles(srt), sentence_lines(self.words))
        self.assertTrue(vtt.read_text("utf-8").startswith("WEBVTT\n\n00:00:00.010 --> 00:00:02.450\nПервая фраза."))
        with csv_file.open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.reader(stream, delimiter=";"))
        self.assertEqual(rows[1], ["00:00:00.010", "00:00:02.450", "2.440", "Первая фраза."])
        reopened = History(self.root)
        row, = reopened.rows()
        self.assertEqual(row, self.history.last_row)
        with patch("records.sqlite3.connect", side_effect=AssertionError("paths should already be loaded")):
            self.assertEqual(reopened.paths(row[3], row[2]), paths)

    def test_reexport_after_untimed_text_and_source_deleted(self):
        first = self.history.save(self.folder, self.source, ".txt", self.words, False)
        key = self.history.last_row[3], first
        first.unlink()
        reopened = History(self.root)
        self.assertEqual(reopened.transcript(*key), self.words)
        self.assertEqual(plain_text(self.words), "Первая фраза.\nВторая!")
        srt, md = reopened.reexport(*key, self.folder, [".srt", ".md"])
        self.assertEqual(read_subtitles(srt), sentence_lines(self.words))
        self.assertIn("00:00:00.010", md.read_text("utf-8"))
        self.assertEqual(len(reopened.rows()), 2)
        reopened.remove(*key)
        with self.assertRaises(ValueError):
            reopened.transcript(*key)
        reopened.remove(reopened.last_row[3], srt)
        self.assertTrue(srt.exists() and md.exists())
        with closing(sqlite3.connect(reopened.database)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM transcripts").fetchone()[0], 0)

    def test_subtitles_split_at_word_boundaries_without_splitting_documents(self):
        words = [(n * 0.6, (n + 1) * 0.6, "слово") for n in range(16)]
        txt, srt, vtt = self.history.save_many(self.folder, self.source, [".txt", ".srt", ".vtt"], words)
        self.assertEqual(len(txt.read_text("utf-8").splitlines()), 1)
        self.assertEqual(len(read_subtitles(srt).splitlines()), 3)
        self.assertIn("00:00:04.200 --> 00:00:08.400", vtt.read_text("utf-8"))
        self.assertEqual(plain_text(read_subtitles(srt)).split(), ["слово"] * 16)

    def test_spreadsheet_and_web_escaping(self):
        words = [(0, 0.5, '=1;"<x>"'), (2.5, 3, "А & Б")]
        table, vtt, md = self.history.save_many(self.folder, self.source, [".csv", ".vtt", ".md"], words, False)
        with table.open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.reader(stream, delimiter=";"))
        self.assertEqual(rows[1][3], "'" + words[0][2])
        for path in (vtt, md):
            self.assertIn("&lt;x&gt;", path.read_text("utf-8"))
            self.assertIn("А &amp; Б", path.read_text("utf-8"))

    def test_legacy_record_and_partial_write_rollback(self):
        for suffix in (".srt", ".docx", ".txt"):
            path = self.root / ("old" + suffix)
            export_file(path, self.source.name, self.words, include_timecodes=suffix != ".txt")
            with closing(sqlite3.connect(self.history.database)) as db, db:
                cursor = db.execute("INSERT INTO records(created,name,path) VALUES(?,?,?)",
                                    ("2026-01-01", self.source.name, str(path)))
                key = cursor.lastrowid, path
            self.assertEqual(self.history.paths(*key), [path])
            self.assertEqual(plain_text(self.history.transcript(*key)), plain_text(self.words))
            if suffix == ".txt":
                with self.assertRaisesRegex(ValueError, "таймкодов"):
                    self.history.reexport(*key, self.folder, [".md", ".srt"])
                self.assertFalse(any(self.folder.iterdir()))
            else:
                self.assertEqual(self.history.transcript(*key), sentence_lines(self.words))

    def test_transaction_failure_does_not_remove_exports(self):
        with closing(sqlite3.connect(self.history.database)) as db, db:
            db.execute("CREATE TRIGGER reject_cache BEFORE INSERT ON transcripts "
                       "BEGIN SELECT RAISE(FAIL, 'test'); END")
        with self.assertLogs(level="ERROR"):
            paths = self.history.save_many(self.folder, self.source, [".TXT", ".txt", ".md"], self.words)
        self.assertEqual(len(paths), 2)
        self.assertTrue(all(path.stat().st_size for path in paths))
        self.assertIsNone(self.history.last_row)
        self.assertEqual(self.history.rows(), [])

    def test_failed_export_cannot_replace_existing_file(self):
        target = self.root / "test.vtt"
        target.write_text("original")
        with self.assertRaises(ValueError):
            export_file(target, self.source.name, "[00:00:01.000 – 00:00:00.010] Bad")
        self.assertEqual(target.read_text(), "original")

    def test_existing_sibling_cannot_be_overwritten(self):
        created = []
        touch = Path.touch

        def reserve(path, **kwargs):
            if not created:
                path.write_bytes(b"keep")
                created.append(path)
            touch(path, **kwargs)

        with patch.object(Path, "touch", reserve):
            paths = self.history.save_many(self.folder, self.source, [".txt", ".vtt"], self.words)
        self.assertNotIn(created[0], paths)
        self.assertEqual(created[0].read_bytes(), b"keep")
        self.assertEqual(set(self.folder.iterdir()), set(created + paths))
