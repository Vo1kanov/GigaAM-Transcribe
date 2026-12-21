import csv
import html
import json
import logging
import os
import re
import sqlite3
import tempfile
from contextlib import ExitStack, closing
from datetime import datetime
from pathlib import Path
from zipfile import BadZipFile

from docx import Document
from docx.shared import Pt
from docx.opc.exceptions import PackageNotFoundError


FORMATS = ("TXT", "DOCX", "MD", "SRT", "VTT", "CSV")
TEXT_FORMATS = ("TXT", "DOCX", "MD")
SUFFIXES = tuple("." + fmt.lower() for fmt in FORMATS)


def timecode(seconds):
    milliseconds = max(0, round(seconds * 1000))
    seconds, ms = divmod(milliseconds, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02}.{ms:03}"


def sentence_lines(words, subtitles=False):
    lines = []
    phrase = []
    def finish():
        if phrase:
            text = " ".join(word for _, _, word in phrase)
            lines.append(f"[{timecode(phrase[0][0])} – {timecode(phrase[-1][1])}] {text}")
            phrase.clear()

    for start, end, word in words:
        if phrase and start - phrase[-1][1] > 1.5:
            finish()
        if subtitles and phrase:
            length = sum(len(part) + 1 for _, _, part in phrase) + len(word)
            if length > 42 or end - phrase[0][0] > 6:
                finish()
        phrase.append((start, end, word))
        if re.search(r'[.!?…][»”")]*$', word):
            finish()
    finish()
    return "\n".join(lines)


STAMP = r"\d{2,}:[0-5]\d:[0-5]\d"
TIMED_LINE = re.compile(rf"\[({STAMP}\.\d{{3}}) – ({STAMP}\.\d{{3}})\]\s+(.+)")
SRT_RANGE = re.compile(rf"({STAMP},\d{{3}}) --> ({STAMP},\d{{3}})")


def milliseconds(stamp):
    hours, minutes, seconds, fraction = map(int, re.split("[:.]", stamp))
    return ((hours * 60 + minutes) * 60 + seconds) * 1000 + fraction


def timed_rows(text):
    previous_end = 0
    for line in text.splitlines():
        if not line.strip():
            continue
        match = TIMED_LINE.fullmatch(line.strip())
        if not match:
            raise ValueError("Не хватает таймкодов. Выберите TXT, DOCX или MD либо распознайте запись заново.")
        start, end, caption = match.groups()
        start_ms, end_ms = milliseconds(start), milliseconds(end)
        if end_ms < start_ms:
            raise ValueError("Конец субтитра указан раньше начала.")
        start_ms = max(start_ms, previous_end)
        end_ms = max(end_ms, start_ms + 1)
        yield timecode(start_ms / 1000), timecode(end_ms / 1000), end_ms - start_ms, caption
        previous_end = end_ms


def subtitle_text(text, vtt=False):
    blocks = ["WEBVTT"] if vtt else []
    for start, end, _, caption in timed_rows(text):
        interval = f"{start} --> {end}"
        if vtt:
            blocks.append(f"{interval}\n{html.escape(caption, quote=False)}")
        else:
            blocks.append(f"{len(blocks) + 1}\n{interval.replace('.', ',')}\n{caption}")
    return "\n\n".join(blocks) + ("\n\n" if blocks else "")


def write_csv(path, text):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream, delimiter=";")
        writer.writerow(["Начало", "Конец", "Длительность (с)", "Текст"])
        for start, end, duration_ms, caption in timed_rows(text):
            # Keep transcripts beginning with a formula marker literal in spreadsheets.
            if caption.lstrip().startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠")):
                caption = "'" + caption
            writer.writerow([start, end, f"{duration_ms / 1000:.3f}", caption])


def read_subtitles(path):
    lines = []
    for block in re.split(r"\n\s*\n", path.read_text(encoding="utf-8-sig").strip()):
        if not block:
            continue
        parts = block.splitlines()
        match = SRT_RANGE.fullmatch(parts[1]) if len(parts) >= 3 else None
        if not match:
            raise ValueError("Не удалось прочитать интервал в файле SRT.")
        start, end = (stamp.replace(",", ".") for stamp in match.groups())
        lines.append(f"[{start} – {end}] {' '.join(parts[2:])}")
    return "\n".join(lines)


def plain_text(text):
    if not isinstance(text, str):
        text = sentence_lines(text)
    lines = []
    for line in text.splitlines():
        match = TIMED_LINE.fullmatch(line)
        lines.append(match.group(3) if match else line)
    return "\n".join(lines)


def markdown_line(line):
    # Do not let spoken punctuation become headings, HTML, links or lists.
    line = html.escape(line, quote=False)
    line = re.sub(r"([\\`*_\[\]~|])", r"\\\1", line)
    return re.sub(r"^(\s*\d*)([#+.-])", r"\1\\\2", line)


def export_file(path, title, text, include_timecodes=True):
    suffix = path.suffix.lower()
    if suffix not in SUFFIXES:
        raise ValueError("Поддерживаемые форматы — " + ", ".join(FORMATS) + ".")
    if not isinstance(text, str):
        text = sentence_lines(text, subtitles=suffix in (".srt", ".vtt"))
    if not include_timecodes and suffix[1:].upper() in TEXT_FORMATS:
        text = plain_text(text)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
    try:
        if suffix in (".srt", ".vtt"):
            temporary.write_text(subtitle_text(text, vtt=suffix == ".vtt"), encoding="utf-8", newline="\r\n")
        elif suffix == ".csv":
            write_csv(temporary, text)
        elif suffix == ".md":
            heading = markdown_line(" ".join(title.splitlines()))
            body = "\n\n".join(markdown_line(line) for line in text.splitlines() if line.strip())
            temporary.write_text(f"# {heading}\n\n{body}\n", encoding="utf-8")
        elif suffix == ".txt":
            temporary.write_text(text, encoding="utf-8")
        else:
            document = Document()
            normal = document.styles["Normal"]
            normal.font.name = "Times New Roman"
            normal.font.size = Pt(12)
            document.core_properties.title = title
            document.add_heading(title, level=1)
            for line in text.splitlines():
                document.add_paragraph(line)
            document.save(temporary)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


class CorruptHistory(sqlite3.DatabaseError):
    sqlite_errorcode = sqlite3.SQLITE_CORRUPT


def read_legacy_file(path):
    """2.2.2 stored only a path, so only existing timecodes can be recovered."""
    suffix = path.suffix.lower()
    if not path.is_file():
        raise ValueError("Файл старой расшифровки не найден. Распознайте запись заново.")
    if suffix == ".txt":
        return path.read_text(encoding="utf-8-sig")
    if suffix == ".srt":
        return read_subtitles(path)
    if suffix == ".docx":
        try:
            paragraphs = Document(path).paragraphs
            if paragraphs and paragraphs[0].style.name in ("Title", "Heading 1"):
                paragraphs = paragraphs[1:]
            return "\n".join(p.text for p in paragraphs)
        except (BadZipFile, PackageNotFoundError, KeyError, AttributeError, SyntaxError) as error:
            raise ValueError("Не удалось прочитать старый документ Word.") from error
    raise ValueError("Недоступен исходный текст расшифровки.")


def export_many(folder, source, suffixes, text, include_timecodes=True):
    """Reserve matching basenames exclusively before writing any output."""
    suffixes = tuple(dict.fromkeys(s.lower() for s in suffixes))
    if not suffixes or not all(s in SUFFIXES for s in suffixes):
        raise ValueError("Выберите формат экспорта.")
    folder.mkdir(parents=True, exist_ok=True)
    prefix = f"{source.stem[:90]} {datetime.now():%Y-%m-%d %H-%M-%S} "
    while True:
        with ExitStack() as cleanup:
            with tempfile.NamedTemporaryFile(prefix=prefix, suffix=suffixes[0], dir=folder, delete=False) as handle:
                first = Path(handle.name)
                cleanup.callback(first.unlink, missing_ok=True)
            paths = [first]
            try:
                for suffix in suffixes[1:]:
                    path = first.with_suffix(suffix)
                    path.touch(exist_ok=False)
                    cleanup.callback(path.unlink, missing_ok=True)
                    paths.append(path)
            except FileExistsError:
                continue
            for path in paths:
                export_file(path, source.name, text, include_timecodes)
            cleanup.pop_all()
            return paths


class History:
    def __init__(self, data_dir):
        self.database = data_dir / "history.sqlite3"
        self.last_row = None
        self.notice = ""
        self._paths = {}
        try:
            data_dir.mkdir(parents=True, exist_ok=True)
            try:
                self.initialize()
            except sqlite3.DatabaseError as error:
                # A locked or unwritable database must never be treated as corruption.
                code = getattr(error, "sqlite_errorcode", 0) & 255
                if code not in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB):
                    raise
                backup = data_dir / f"history-{datetime.now():%Y%m%d-%H%M%S-%f}.bak"
                self.database.rename(backup)
                for suffix in ("-wal", "-shm", "-journal"):
                    sidecar = Path(str(self.database) + suffix)
                    if sidecar.exists():
                        sidecar.rename(Path(str(backup) + suffix))
                self.initialize()
                self.notice = f"Создана новая история. Копия повреждённой базы — {backup.name}"
        except (sqlite3.Error, OSError) as error:
            logging.exception("History initialization failed")
            self.notice = f"История недоступна. Файлы сохраняются отдельно. {error}"

    def initialize(self):
        with closing(sqlite3.connect(self.database, timeout=1)) as db, db:
            if db.execute("PRAGMA quick_check(1)").fetchone() != ("ok",):
                raise CorruptHistory("History integrity check failed")
            db.execute("CREATE TABLE IF NOT EXISTS records (id INTEGER PRIMARY KEY, created TEXT, name TEXT, path TEXT)")
            # Keep the 2.2.2 table readable and avoid loading word data when paging.
            db.execute("CREATE TABLE IF NOT EXISTS transcripts "
                       "(record_id INTEGER PRIMARY KEY, formats TEXT NOT NULL, content TEXT NOT NULL)")
            db.execute("CREATE TRIGGER IF NOT EXISTS remove_transcript AFTER DELETE ON records "
                       "BEGIN DELETE FROM transcripts WHERE record_id = OLD.id; END")

    def _remember_paths(self, record_id, filename, formats):
        if not isinstance(filename, str):
            return
        path = Path(filename)
        others = [path.with_suffix(s) for s in (formats or "").split()
                  if s in SUFFIXES and path.name and s != path.suffix.lower()]
        self._paths[record_id, filename] = [path, *others]

    def rows(self, before=None, limit=-1):
        query = ("SELECT created, name, path, id, formats FROM records "
                 "LEFT JOIN transcripts ON transcripts.record_id = records.id")
        params = []
        if before is not None:
            query += " WHERE id < ?"
            params.append(before)
        with closing(sqlite3.connect(self.database, timeout=1)) as db:
            rows = db.execute(query + " ORDER BY id DESC LIMIT ?", (*params, limit)).fetchall()
        for _, _, filename, record_id, formats in rows:
            self._remember_paths(record_id, filename, formats)
        return [row[:4] for row in rows]

    def paths(self, record_id, filename):
        filename = str(filename)
        if (record_id, filename) not in self._paths:
            with closing(sqlite3.connect(self.database, timeout=1)) as db:
                row = db.execute("SELECT formats FROM records LEFT JOIN transcripts ON record_id = id "
                                 "WHERE id = ? AND path = ?", (record_id, filename)).fetchone()
            if not row:
                return []
            self._remember_paths(record_id, filename, row[0])
        return list(self._paths[record_id, filename])

    def _load(self, record_id, filename):
        with closing(sqlite3.connect(self.database, timeout=1)) as db:
            row = db.execute("SELECT name, content FROM records LEFT JOIN transcripts ON record_id = id "
                             "WHERE id = ? AND path = ?", (record_id, str(filename))).fetchone()
        if not row:
            raise ValueError("Запись удалена из истории.")
        name, content = row
        if content is None:
            return name, read_legacy_file(Path(filename))
        try:
            result = json.loads(content)
            if isinstance(result, str):
                return name, result
            return name, [(float(start), float(end), str(word)) for start, end, word in result]
        except (ValueError, TypeError, OverflowError) as error:
            raise ValueError("Текст расшифровки в истории повреждён.") from error

    def transcript(self, record_id, filename):
        return self._load(record_id, filename)[1]

    def reexport(self, record_id, filename, folder, suffixes, include_timecodes=True):
        name, text = self._load(record_id, filename)
        return self.save_many(folder, Path(name), suffixes, text, include_timecodes)

    def remove(self, record_id, filename):
        with closing(sqlite3.connect(self.database, timeout=1)) as db, db:
            db.execute("PRAGMA secure_delete=ON")
            db.execute("DELETE FROM records WHERE id = ? AND path = ?", (record_id, str(filename)))
        self._paths.pop((record_id, str(filename)), None)

    def save(self, folder, source, suffix, text, include_timecodes=True):
        return self.save_many(folder, source, [suffix], text, include_timecodes)[0]

    def save_many(self, folder, source, suffixes, words, include_timecodes=True):
        self.last_row = None
        paths = export_many(folder, source, suffixes, words, include_timecodes)
        formats = " ".join(path.suffix for path in paths)
        row = (datetime.now().astimezone().isoformat(timespec="seconds"), source.name, str(paths[0]))
        try:
            content = json.dumps(words, ensure_ascii=False, separators=(",", ":"), default=float)
            with closing(sqlite3.connect(self.database, timeout=1)) as db, db:
                cursor = db.execute("INSERT INTO records(created,name,path) VALUES(?,?,?)", row)
                db.execute("INSERT INTO transcripts(record_id,formats,content) VALUES(?,?,?)",
                           (cursor.lastrowid, formats, content))
            self.last_row = (*row, cursor.lastrowid)
            self._remember_paths(cursor.lastrowid, row[2], formats)
        except (sqlite3.Error, TypeError, ValueError):
            logging.exception("Transcript saved, history unavailable")
        return paths
