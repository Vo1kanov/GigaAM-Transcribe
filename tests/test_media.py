import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
import wave

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from media import MEDIA_FILTER, MEDIA_SUFFIXES, MediaScanner, _duration


class MediaChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.scanner = MediaScanner()
        self.addCleanup(self.scanner.shutdown)

    def wait_for(self, done):
        limit = time.monotonic() + 8
        while not done() and time.monotonic() < limit:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertTrue(done())

    def test_folder_recurses_and_filters(self):
        extensions = "wav mp3 m4a flac ogg opus aac wma aiff aif caf m4b oga mp4 mov mkv avi webm m4v ts mts m2ts"
        self.assertEqual(set(MEDIA_SUFFIXES), {"." + ext for ext in extensions.split()})
        folder = self.root / "Видео"
        nested = folder / "Аудио"
        nested.mkdir(parents=True)
        expected = []
        for i, ext in enumerate(MEDIA_SUFFIXES):
            self.assertIn("*" + ext, MEDIA_FILTER.split(";;")[0])
            file = (nested if i % 2 else folder) / ("Запись" + ext.upper())
            file.touch()
            expected.append(file)
        (nested / "._audio.wav").touch()
        (nested / "x.txt").touch()
        (nested / "x.exe").touch()
        empty = self.root / "empty"
        empty.mkdir()
        found, counts = [], []
        self.scanner.filesFound.connect(found.extend)
        self.scanner.scanFinished.connect(counts.append)
        self.scanner.scan_folder(folder)
        self.scanner.scan_folder(empty)
        self.wait_for(lambda: len(counts) == 2)
        self.assertEqual(counts, [len(expected), 0])
        self.assertCountEqual(found, expected)

    def test_scan_skips_symlinks(self):
        folder = self.root / "media"
        folder.mkdir()
        outside = self.root / "elsewhere"
        outside.mkdir()
        file = outside / "external.mp3"
        file.touch()
        # Windows can require elevated privileges for creating real symlinks.
        # Simulate linked directory entries there without requiring elevation.
        link, alias = folder / "link", folder / "link.mp3"
        try:
            link.symlink_to(outside, target_is_directory=True)
            alias.symlink_to(file)
        except OSError:
            if not link.exists():
                link.mkdir()
                (link / "external.mp3").touch()
            if not alias.exists():
                alias.touch()
            self.enterContext(patch.object(Path, "is_symlink", lambda p: p in (link, alias)))
        counts = []
        self.scanner.scanFinished.connect(counts.append)
        self.scanner.scan_folder(folder)
        self.wait_for(lambda: bool(counts))
        self.assertEqual(counts, [0])

    def test_real_probe_then_invalid_file(self):
        wav = self.root / "Моя запись.wav"
        with wave.open(str(wav), "wb") as file:
            file.setparams((1, 2, 16000, 0, "NONE", ""))
            file.writeframes(bytes(48000))
        invalid = self.root / "bad.mkv"
        invalid.write_bytes(b"not media")
        results = []
        self.scanner.durationReady.connect(lambda p, d: results.append((Path(p), d)))
        for path in (wav, wav, invalid):
            self.scanner.probe(path)
        self.wait_for(lambda: len(results) >= 2)
        self.assertEqual(results, [(wav, 1.5), (invalid, 0)])

    def test_stale_probe_and_shutdown(self):
        file = self.root / "test.wav"
        results = []
        self.scanner.durationReady.connect(lambda p, d: results.append((p, d)))
        with patch("media.ffmpeg_executable", return_value=str(self.root / "absent")):
            self.scanner.probe(file)
            self.scanner._probe_next()
            self.scanner.probe(file)
            self.wait_for(lambda: bool(results))
        self.scanner.probe(file)
        self.scanner._probe_next()
        self.scanner.shutdown()
        self.app.processEvents()
        self.assertEqual(results, [(str(file), 0)])

    def test_stream_duration_fallback(self):
        self.assertEqual(_duration(b'{"streams":[{"duration":"2","start_time":"4"}],"format":{"start_time":"1"}}'), 5)
        self.assertEqual(_duration(b'{"streams":[{"duration":"nan"}],"format":{"duration":"inf"}}'), 0)
        self.assertEqual(_duration(b'{"streams":[],"format":{"duration":"10"}}'), 0)
        self.assertEqual(_duration(b"damaged"), 0)
