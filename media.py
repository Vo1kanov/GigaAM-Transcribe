"""Supported media, recursive folder import and queue duration discovery."""
from __future__ import annotations

from collections import deque
import json
import logging
import math
import os
from pathlib import Path
from queue import Empty, Full, Queue
from threading import Event, Thread

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

from transcription import ffmpeg_executable


AUDIO_SUFFIXES = (".wav", ".mp3", ".m4a", ".flac", ".ogg", ".opus", ".aac", ".wma",
                  ".aiff", ".aif", ".caf", ".m4b", ".oga")
VIDEO_SUFFIXES = (".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".ts", ".mts", ".m2ts")
MEDIA_SUFFIXES = AUDIO_SUFFIXES + VIDEO_SUFFIXES


def _filter(label, suffixes):
    return label + " (" + " ".join("*" + ext for ext in suffixes) + ")"


MEDIA_FILTER = ";;".join((_filter("Аудио и видео", MEDIA_SUFFIXES),
                          _filter("Аудио", AUDIO_SUFFIXES), _filter("Видео", VIDEO_SUFFIXES),
                          "Все файлы (*)"))


def _linked(path):
    return path.is_symlink() or (os.name == "nt" and path.is_junction())


def _folder_batches(root, results, stopped):
    # Keep filesystem IO off the GUI thread. The queue bounds pending UI work
    # and this worker holds no Qt objects, even when a network drive stalls.
    def send(value):
        while not stopped.is_set():
            try:
                results.put(value, timeout=0.1)
                return
            except Full:
                continue

    batch = []
    count = 0
    try:
        if _linked(root):
            return
        for directory, subdirs, files in os.walk(root, followlinks=False):
            if stopped.is_set():
                return
            parent = Path(directory)
            subdirs[:] = sorted((n for n in subdirs if not _linked(parent / n)), key=str.casefold)
            for name in sorted(files, key=str.casefold):
                if stopped.is_set():
                    return
                path = parent / name
                if name.startswith("._") or path.suffix.lower() not in MEDIA_SUFFIXES:
                    continue
                try:
                    if _linked(path) or not path.is_file():
                        continue
                except OSError:
                    continue
                batch.append(path)
                count += 1
                if len(batch) == 128:
                    send(batch)
                    batch = []
    except OSError:
        logging.exception("Cannot read media directory")
    finally:
        if batch:
            send(batch)
        send(count)


def _duration(data):
    """Prefer the full media timeline. Some containers only report stream lengths."""
    def number(value):
        try:
            seconds = float(value)
            return seconds if math.isfinite(seconds) else 0
        except (ValueError, TypeError, OverflowError):
            return 0

    try:
        info = json.loads(data)
        streams = info.get("streams")
        if not streams:
            return 0
        meta = info.get("format", {})
        length = number(meta.get("duration"))
        if length > 0:
            return length
        start = number(meta.get("start_time"))
        return max((number(s["duration"]) + max(0, number(s.get("start_time")) - start)
                    for s in streams if number(s.get("duration")) > 0), default=0)
    except (ValueError, AttributeError, TypeError):
        return 0


class MediaScanner(QObject):
    filesFound = Signal(object)
    scanFinished = Signal(int)
    durationReady = Signal(str, float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._stop = Event()
        self._roots = deque()
        self._batches = Queue(maxsize=4)
        self._poll = QTimer(self, interval=15)
        self._poll.timeout.connect(self._receive_batch)
        self._waiting = deque()
        self._queued = set()
        self._current = None
        self._process = QProcess(self)
        self._process.setStandardErrorFile(QProcess.nullDevice())
        self._process.errorOccurred.connect(self._error)
        self._process.finished.connect(self._finished)
        self._timeout = QTimer(self, interval=10000, singleShot=True)
        self._timeout.timeout.connect(self._process.kill)
        self._next = QTimer(self, singleShot=True)
        self._next.timeout.connect(self._probe_next)

    def scan_folder(self, path: Path):
        if not self._stop.is_set():
            self._roots.append(path.absolute())
            if not self._poll.isActive():
                self._start_folder()

    def _start_folder(self):
        if self._roots and not self._stop.is_set():
            self._poll.start()
            Thread(target=_folder_batches, args=(self._roots.popleft(), self._batches, self._stop),
                   daemon=True).start()

    def _receive_batch(self):
        try:
            value = self._batches.get_nowait()
        except Empty:
            return
        if isinstance(value, int):
            self.scanFinished.emit(value)
            self._poll.stop()
            self._start_folder()
        else:
            self.filesFound.emit(value)

    def probe(self, path: Path):
        # A new request for an in-flight path supersedes its old result.
        filename = str(path.absolute())
        if self._stop.is_set() or filename in self._queued:
            return
        self._waiting.append(filename)
        self._queued.add(filename)
        if self._current is None and not self._next.isActive():
            self._next.start(0)

    def _probe_next(self):
        if self._stop.is_set() or self._current is not None or not self._waiting:
            return
        self._current = self._waiting.popleft()
        self._queued.remove(self._current)
        try:
            ffprobe = ffmpeg_executable("ffprobe")
        except OSError:
            self._complete(0)
            return
        self._timeout.start()
        self._process.start(ffprobe, [
            "-v", "error", "-protocol_whitelist", "file", "-select_streams", "a",
            "-show_entries", "format=duration,start_time:stream=duration,start_time",
            "-of", "json", self._current,
        ])

    def _error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self._complete(0)

    def _finished(self, code, status):
        data = bytes(self._process.readAllStandardOutput())
        ok = code == 0 and status == QProcess.ExitStatus.NormalExit
        self._complete(_duration(data) if ok else 0)

    def _complete(self, seconds):
        self._timeout.stop()
        filename, self._current = self._current, None
        if filename is not None and filename not in self._queued and not self._stop.is_set():
            self.durationReady.emit(filename, seconds)
        if self._waiting and not self._stop.is_set():
            self._next.start(0)

    def shutdown(self):
        self._stop.set()
        self._roots.clear()
        self._waiting.clear()
        self._queued.clear()
        for timer in (self._timeout, self._next, self._poll):
            timer.stop()
        if self._process.state() != QProcess.ProcessState.NotRunning:
            self._process.kill()
            self._process.waitForFinished(500)
