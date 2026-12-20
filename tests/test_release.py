"""Run from the project directory with python -m unittest discover -s tests."""
from contextlib import closing
from pathlib import Path
import logging
import sqlite3
import subprocess
import sys
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

from app import main
from records import History
from transcription import check_space, decode_audio, ffmpeg_executable, track_names


class ReleaseChecks(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def test_corrupt_database_is_preserved(self):
        original = b"invalid sqlite header" * 100
        (self.folder / "history.sqlite3").write_bytes(original)
        history = History(self.folder)
        self.assertEqual(history.rows(), [])
        self.assertEqual(next(self.folder.glob("history-*.bak")).read_bytes(), original)

    def test_failed_history_insert_preserves_text(self):
        history = History(self.folder)
        with closing(sqlite3.connect(history.database)) as db, db:
            db.execute("CREATE TRIGGER reject_insert BEFORE INSERT ON records "
                       "BEGIN SELECT RAISE(FAIL, 'test'); END")
        with self.assertLogs(level=logging.ERROR):
            path = history.save(self.folder, Path("voice.wav"), ".txt", "Transcript")
        self.assertEqual(path.read_text(encoding="utf-8"), "Transcript")
        self.assertIsNone(history.last_row)

    def test_old_history_pages_do_not_shift_on_insert(self):
        history = History(self.folder)
        for i in range(4):
            history.save(self.folder, Path(f"{i}.wav"), ".txt", "ok")
        first = history.rows(limit=2)
        history.save(self.folder, Path("new.wav"), ".txt", "ok")
        second = history.rows(before=first[-1][3], limit=2)
        self.assertEqual([row[1] for row in first + second], ["3.wav", "2.wav", "1.wav", "0.wav"])

    def test_cli_silence_preserves_existing_output(self):
        out = self.folder / "transcript.txt"
        out.write_bytes(b"keep")
        args = ["app.py", "--transcribe", "silence.wav", "--output", str(out)]
        with patch.object(sys, "argv", args), patch("app.Transcriber.recognize", return_value=""), \
                patch("app.default_model_dir", return_value=self.folder / "models" / "test"), \
                patch("app.RotatingFileHandler"), patch("app.logging.basicConfig"):
            self.assertEqual(main(), 2)
        self.assertEqual(out.read_bytes(), b"keep")

    def test_insufficient_disk_space(self):
        with patch("transcription.shutil.disk_usage") as usage:
            usage.return_value.free = 50_000_000
            with self.assertRaises(OSError):
                check_space(self.folder, {"duration": "3600"}, {})

    def test_delayed_second_track(self):
        import soundfile as sf
        movie = self.folder / "two.mp4"
        wav = self.folder / "decoded.wav"
        subprocess.run([
            ffmpeg_executable(), "-v", "error", "-f", "lavfi", "-i", "sine=duration=4",
            "-itsoffset", "2", "-f", "lavfi", "-i", "sine=duration=1",
            "-map", "0:a", "-map", "1:a", "-c:a", "aac", str(movie),
        ], check=True)
        self.assertEqual(len(track_names(movie, Event())), 2)
        decode_audio(movie, wav, Event(), track=1)
        signal, rate = sf.read(wav)
        self.assertLess(abs(signal[:rate]).max(), 0.001)
        self.assertGreater(abs(signal[2 * rate:]).max(), 0.01)
