import logging
import os
import re
import sqlite3
import tempfile
from contextlib import closing
from datetime import datetime
from pathlib import Path

from docx import Document
from docx.shared import Pt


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


def subtitle_text(text):
    blocks = []
    previous_end = 0
    for line in text.splitlines():
        if not line.strip():
            continue
        match = TIMED_LINE.fullmatch(line.strip())
        if not match:
            raise ValueError("Для SRT у каждой строки должен быть интервал [ЧЧ:ММ:СС.мсс – ЧЧ:ММ:СС.мсс].")
        start, end, caption = match.groups()
        start_ms, end_ms = milliseconds(start), milliseconds(end)
        if end_ms < start_ms:
            raise ValueError("Конец субтитра указан раньше начала.")
        start_ms = max(start_ms, previous_end)
        end_ms = max(end_ms, start_ms + 1)
        interval = f"{timecode(start_ms / 1000)} --> {timecode(end_ms / 1000)}".replace(".", ",")
        blocks.append(f"{len(blocks) + 1}\n{interval}\n{caption}")
        previous_end = end_ms
    return "\n\n".join(blocks) + ("\n\n" if blocks else "")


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


def export_file(path, title, text, include_timecodes=True):
    suffix = path.suffix.lower()
    if suffix not in (".docx", ".txt", ".srt"):
        raise ValueError("Выберите формат TXT, DOCX или SRT.")
    if not include_timecodes and suffix != ".srt":
        lines = []
        for line in text.splitlines():
            match = TIMED_LINE.fullmatch(line)
            lines.append(match.group(3) if match else line)
        text = "\n".join(lines)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
    try:
        if suffix == ".srt":
            temporary.write_text(subtitle_text(text), encoding="utf-8", newline="\r\n")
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


class History:
    def __init__(self, data_dir):
        self.database = data_dir / "history.sqlite3"
        self.last_row = None
        self.notice = ""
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

    def rows(self, before=None, limit=-1):
        query = "SELECT created, name, path, id FROM records"
        params = []
        if before is not None:
            query += " WHERE id < ?"
            params.append(before)
        with closing(sqlite3.connect(self.database, timeout=1)) as db:
            return db.execute(query + " ORDER BY id DESC LIMIT ?", (*params, limit)).fetchall()

    def remove(self, record_id, filename):
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("DELETE FROM records WHERE id = ? AND path = ?", (record_id, filename))

    def save(self, folder, source, suffix, text, include_timecodes=True):
        folder.mkdir(parents=True, exist_ok=True)
        now = datetime.now().astimezone()
        with tempfile.NamedTemporaryFile(prefix=f"{source.stem[:90]} {now:%Y-%m-%d %H-%M-%S} ", suffix=suffix, dir=folder, delete=False) as handle:
            path = Path(handle.name)
        try:
            export_file(path, source.name, text, include_timecodes=include_timecodes)
        except Exception:
            path.unlink(missing_ok=True)
            raise

        self.last_row = None
        row = (now.isoformat(timespec="seconds"), source.name, str(path))
        try:
            with closing(sqlite3.connect(self.database, timeout=1)) as db, db:
                cursor = db.execute("INSERT INTO records(created,name,path) VALUES(?,?,?)", row)
            self.last_row = (*row, cursor.lastrowid)
        except sqlite3.Error:
            logging.exception("Transcript saved, history unavailable")
        return path
