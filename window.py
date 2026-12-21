from __future__ import annotations

import json
import logging
import sys
from collections import deque
from pathlib import Path
from threading import Event
from time import monotonic
from datetime import datetime
import sqlite3
from urllib.error import URLError

from PySide6.QtCore import QSize, QThread, Qt, Signal, Slot, QSettings, QStandardPaths, QUrl, QSaveFile, QIODevice, QLockFile, QTimer
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QHBoxLayout, QLabel, QMainWindow, QMessageBox,
    QPushButton, QProgressBar, QTextEdit, QVBoxLayout, QBoxLayout, QDialog,
    QTreeWidget, QTreeWidgetItem, QMenu, QInputDialog,
)

from model_store import Cancelled, default_model_dir, install_model, model_files_present, profile_directory, verify_model, ModelError
from transcription import Transcriber, track_names
from media import AUDIO_SUFFIXES, VIDEO_SUFFIXES, MEDIA_FILTER, MediaScanner
from sudoku_ui import PullTitle, SudokuDialog
from records import (FORMATS, SUFFIXES, TEXT_FORMATS, History, export_file, plain_text,
                     sentence_lines)
from appearance import (FileList, FormatBox, StatusLabel, TimecodeBox, TrackDelegate, Workspace,
                        configure_appearance, symbol)


def duration_label(seconds):
    minutes, seconds = divmod(max(1, round(seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02}" if hours else f"{minutes:02}:{seconds:02}"


def suffixes(box):
    return ["." + fmt.lower() for fmt in box.formats()]


def has_text(box):
    return any(fmt in TEXT_FORMATS for fmt in box.formats())


class Job(QThread):
    progress = Signal(str, int)
    remaining = Signal(float)
    completed = Signal(object)
    failed = Signal(str)
    invalid_model = Signal(str)
    cancelled = Signal()

    def __init__(self, action, parent=None):
        super().__init__(parent)
        self.action = action
        self.cancel = Event()

    def run(self):
        try:
            result = self.action(self.cancel, self.progress.emit)
        except Cancelled:
            self.cancelled.emit()
        except ModelError as error:
            self.invalid_model.emit(str(error))
        except URLError as error:
            logging.exception("Model download failed")
            self.failed.emit(f"Не удалось загрузить модель. {error.reason}. Можно выбрать папку модели через «Импортировать».")
        except (OSError, ValueError) as error:
            logging.exception("Job failed")
            self.failed.emit(str(error))
        except Exception:
            logging.exception("Job failed")
            self.failed.emit("Не удалось выполнить операцию. Подробности записаны в app.log в папке данных приложения.")
        else:
            self.completed.emit(result)


class HistoryList(FileList):
    deleteRequested = Signal()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and not event.modifiers():
            if not event.isAutoRepeat() and self.selectedItems():
                self.deleteRequested.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class Window(QMainWindow):
    def __init__(self, model_dir: Path):
        super().__init__()
        self.model_dir = model_dir
        self.engine = Transcriber(model_dir)
        self.model_invalid = False
        if model_files_present(model_dir):
            try:
                verify_model(model_dir, Event())
            except (ModelError, OSError):
                self.model_invalid = True
        self.pending = deque()
        self.active_item = None
        self.setAcceptDrops(True)
        self.job = None
        self.on_success = None
        self.closing = False
        self.setWindowTitle("GigaAM Transcribe 2.3")
        self.setMinimumSize(660, 580)
        self.resize(840, 680)

        page = Workspace()
        self.setCentralWidget(page)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(10)
        self.game_dialog = None
        self.title = PullTitle("GigaAM Transcribe")
        self.title.opened.connect(self.open_sudoku)
        model_layout = QHBoxLayout()
        model_layout.setSpacing(10)
        logo = QLabel()
        logo.setPixmap(self.windowIcon().pixmap(QSize(44, 44), self.devicePixelRatioF()))
        model_layout.addWidget(logo)
        model_layout.addWidget(self.title)
        model_layout.addStretch()
        self.model_controls = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.model_status = QLabel(objectName="modelStatus")
        self.model_status.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.model_controls.addWidget(self.model_status)
        self.download_button = QPushButton("Установить", objectName="primary")
        self.import_button = QPushButton("Импортировать…")
        self.import_button.setToolTip("Выбрать папку с моделью GigaAM-v4 RNN-T")
        self.download_button.clicked.connect(lambda: self.prepare_model(None))
        self.import_button.clicked.connect(self.choose_model)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addWidget(self.download_button)
        buttons.addWidget(self.import_button)
        self.model_controls.addLayout(buttons)
        model_layout.addLayout(self.model_controls)
        layout.addLayout(model_layout)
        layout.addSpacing(10)

        file_layout = QHBoxLayout()
        file_layout.setSpacing(8)
        file_layout.addWidget(QLabel("Очередь файлов", objectName="section"), 1)
        self.open_button = QPushButton(symbol("add"), "Добавить файлы…")
        self.open_button.clicked.connect(self.choose_audio)
        file_layout.addWidget(self.open_button)
        self.add_folder_button = QPushButton(symbol("folder"), "Добавить папку…")
        self.add_folder_button.setAccessibleName("Добавить папку")
        self.add_folder_button.setToolTip("Добавить аудио и видео из папки и всех подпапок")
        self.add_folder_button.clicked.connect(self.choose_folder)
        file_layout.addWidget(self.add_folder_button)
        self.remove_button = QPushButton(symbol("remove"), "Убрать")
        self.remove_button.clicked.connect(self.remove_selected)
        file_layout.addWidget(self.remove_button)
        layout.addLayout(file_layout)
        self.queue = FileList(["Файл", "Статус", "Аудиодорожка", "Длительность"], 0,
                              "Перетащите сюда аудио, видео или папку")
        self.queue.setAccessibleName("Очередь файлов")
        self.queue.setSelectionMode(QTreeWidget.SelectionMode.ExtendedSelection)
        self.track_delegate = TrackDelegate(self.queue)
        self.queue.setItemDelegateForColumn(2, self.track_delegate)
        self.queue.itemClicked.connect(self.choose_track)
        self.queue.itemSelectionChanged.connect(self.update_controls)
        self.queue.itemDoubleClicked.connect(self.recover_result)
        layout.addWidget(self.queue, 1)
        self.probing = {}
        self.scanner = MediaScanner(self)
        self.scanner.filesFound.connect(self.add_batch)
        self.scanner.durationReady.connect(self.show_duration)
        self.scanner.scanFinished.connect(self.folder_scanned)
        self.scanning = 0

        data_dir = default_model_dir().parent.parent
        if profile := profile_directory():
            self.settings = QSettings(str(profile / "settings.ini"), QSettings.Format.IniFormat)
            default_output = profile / "results"
        else:
            self.settings = QSettings("GigaAM Transcribe", "Desktop")
            documents = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation))
            default_output = documents / "GigaAM Transcribe"
        self.output_dir = Path(self.settings.value("outputFolder", str(default_output)))
        self.history = History(data_dir)
        self.queue_path = data_dir / "queue.json"
        self.queue_lock = QLockFile(str(data_dir / "queue.lock"))
        self.queue_lock.setStaleLockTime(0)
        self.persist_queue = self.queue_lock.tryLock(0)
        self.queue_notice = "" if self.persist_queue else "Автосохранение очереди недоступно в этом окне."
        options = QHBoxLayout()
        options.setSpacing(10)
        options.addWidget(QLabel("Формат"))
        self.format_box = FormatBox()
        self.format_box.setAccessibleName("Формат расшифровки")
        saved = self.settings.value("formats", self.settings.value("format", "TXT"), type=str)
        self.format_box.set_formats([fmt for fmt in saved.split(",") if fmt in FORMATS] or ["TXT"])
        options.addWidget(self.format_box)
        options.addSpacing(8)
        self.timecodes = TimecodeBox("Таймкоды в тексте")
        self.timecodes.setChecked(self.settings.value("includeTimecodes", True, type=bool))
        self.timecodes.toggled.connect(lambda checked: self.settings.setValue("includeTimecodes", checked))
        self.timecodes.setToolTip("В TXT, DOCX и MD. В SRT, VTT и CSV время сохраняется всегда.")
        self.timecodes.setVisible(has_text(self.format_box))
        self.format_box.formatsChanged.connect(self.update_formats)
        options.addWidget(self.timecodes)
        options.addStretch()
        self.folder_button = QPushButton(symbol("folder"), "Папка сохранения…")
        self.folder_button.setToolTip(str(self.output_dir))
        self.folder_button.clicked.connect(self.choose_output_dir)
        options.addWidget(self.folder_button)
        layout.addLayout(options)

        controls = QHBoxLayout()
        self.start_button = QPushButton(symbol("play", "#0e2925"), "Запустить очередь", objectName="primary")
        for button in (self.start_button, self.open_button, self.add_folder_button, self.remove_button, self.folder_button):
            button.setIconSize(QSize(21, 16))
        self.start_button.clicked.connect(self.start_recognition)
        self.start_button.setMinimumWidth(self.start_button.sizeHint().width())
        self.cancel_button = QPushButton("Отмена")
        self.cancel_button.clicked.connect(self.cancel_job)
        self.status = StatusLabel()
        self.eta = QLabel(objectName="hint")
        self.eta.setToolTip("Примерное время до завершения текущего файла")
        self.eta.hide()
        self.eta_timer = QTimer(self, interval=1000)
        self.eta_timer.timeout.connect(self.update_eta)
        self.percent = QLabel(objectName="hint")
        controls.setSpacing(10)
        controls.addWidget(self.start_button)
        controls.addWidget(self.cancel_button)
        controls.addSpacing(4)
        controls.addWidget(self.status, 1)
        controls.addWidget(self.eta)
        controls.addWidget(self.percent)
        layout.addLayout(controls)

        self.progress = QProgressBar()
        self.progress.setFixedHeight(4)
        policy = self.progress.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self.progress.setSizePolicy(policy)
        self.progress.setTextVisible(False)
        self.progress.setAccessibleName("Прогресс операции")
        layout.addWidget(self.progress)

        header = QHBoxLayout()
        header.addWidget(QLabel("История распознавания", objectName="section"), 1)
        self.more = QPushButton("Показать ещё")
        self.more.clicked.connect(self.load_history_page)
        header.addWidget(self.more)
        layout.addLayout(header)
        self.listing = HistoryList(["Дата и время", "Название записи", "Формат"], 1,
                                   "Здесь появятся готовые расшифровки")
        self.listing.setAccessibleName("История распознавания")
        self.listing.setToolTip("Двойной щелчок открывает файл. Правая кнопка — повторный экспорт и другие действия.\n"
                                "Текст и время слов хранятся на компьютере до удаления записи из истории.")
        self.listing.itemDoubleClicked.connect(self.open_history_item)
        self.listing.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.listing.customContextMenuRequested.connect(self.history_menu)
        self.listing.deleteRequested.connect(self.delete_selected_record)
        layout.addWidget(self.listing, 1)
        self.refresh_history()
        self.restore_queue()
        message = self.history.notice or self.queue_notice
        if not message and self.pending:
            message = f"Восстановлено файлов в очереди · {len(self.pending)}"
        self.show_progress(message, 0)
        self.update_controls()

    def update_formats(self):
        formats = self.format_box.formats()
        self.settings.setValue("format", formats[0])
        self.settings.setValue("formats", ",".join(formats))
        self.timecodes.setVisible(has_text(self.format_box))

    def update_controls(self):
        busy = self.job is not None
        ready = not self.model_invalid and model_files_present(self.model_dir)
        self.download_button.setText("Восстановить" if self.model_invalid else "Установить")
        self.download_button.setVisible(not ready)
        self.layout_model_controls()
        self.model_status.setStyleSheet("color: #ffb1ab" if self.model_invalid else "")
        self.track_delegate.enabled = not busy
        self.queue.viewport().update()
        self.start_button.setEnabled(not busy and not self.scanning and ready and bool(self.pending))
        self.cancel_button.setEnabled(busy and not self.job.cancel.is_set())
        for button in (self.download_button, self.import_button):
            button.setEnabled(not busy)
        self.remove_button.setEnabled(
            (not busy or self.active_item is not None)
            and any(item is not self.active_item for item in self.queue.selectedItems())
        )
        self.format_box.setEnabled(not busy)
        self.timecodes.setEnabled(not busy)
        self.folder_button.setEnabled(not busy)

    def layout_model_controls(self):
        compact = self.width() < 740 and not self.download_button.isHidden()
        self.model_controls.setDirection(QBoxLayout.Direction.TopToBottom if compact
                                         else QBoxLayout.Direction.LeftToRight)
        self.model_controls.setSpacing(4 if compact else 14)
        label = "GigaAM-v4 RNN-T"
        if not self.download_button.isHidden():
            label += (" · " if compact else "\n") + ("Файлы повреждены" if self.model_invalid else "492 МБ")
        self.model_status.setText(label)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.layout_model_controls()

    def open_sudoku(self):
        if self.game_dialog is None:
            self.game_dialog = SudokuDialog(default_model_dir().parent.parent, self)
        self.game_dialog.show()
        self.game_dialog.raise_()
        self.game_dialog.activateWindow()

    def choose_output_dir(self):
        value = QFileDialog.getExistingDirectory(self, "Куда сохранять расшифровки", str(self.output_dir))
        if value:
            self.output_dir = Path(value)
            self.settings.setValue("outputFolder", value)
            self.folder_button.setToolTip(value)

    def refresh_history(self):
        self.listing.clear()
        self.history_cursor = None
        self.load_history_page()

    def load_history_page(self):
        try:
            rows = self.history.rows(before=self.history_cursor, limit=101)
        except sqlite3.Error:
            logging.exception("History read failed")
            self.history.notice = "История недоступна. Файлы сохраняются отдельно."
            self.more.hide()
            return
        self.more.setVisible(len(rows) > 100)
        for row in rows[:100]:
            self.history_cursor = row[3]
            self.add_history_row(row)

    def add_history_row(self, row, newest=False):
        created, name, filename, record_id = row
        try:
            date = datetime.fromisoformat(created).strftime("%d.%m.%Y %H:%M:%S")
            path = Path(filename)
        except (TypeError, ValueError):
            logging.warning("Invalid history record %s", record_id)
            return
        try:
            paths = self.history.paths(record_id, filename) or [path]
        except sqlite3.Error:
            paths = [path]
        formats = [file.suffix[1:].upper() for file in paths]
        label = ", ".join(formats) if len(formats) <= 2 else f"{formats[0]} +{len(formats)-1}"
        item = QTreeWidgetItem([date, str(name), label])
        item.setData(0, Qt.ItemDataRole.UserRole, (record_id, filename))
        item.setData(2, Qt.ItemDataRole.UserRole, [str(file) for file in paths])
        item.setToolTip(1, "\n".join(str(file) for file in paths))
        item.setToolTip(2, ", ".join(formats))
        if newest:
            self.listing.insertTopLevelItem(0, item)
        else:
            self.listing.addTopLevelItem(item)

    def open_history_item(self, item, column):
        paths = item.data(2, Qt.ItemDataRole.UserRole)
        self.open_history_path(next((Path(p) for p in paths if Path(p).is_file()), Path(paths[0])))

    def open_history_path(self, path, folder=False):
        if folder:
            path = path.parent
            available = path.is_dir()
        else:
            available = path.is_file() and path.suffix.lower() in SUFFIXES
        if not available or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            QMessageBox.warning(self, "Не удалось открыть папку" if folder else "Не удалось открыть расшифровку", str(path))

    def history_menu(self, pos):
        item = self.listing.itemAt(pos)
        if item is None:
            return
        self.listing.setCurrentItem(item)
        record_id, filename = item.data(0, Qt.ItemDataRole.UserRole)
        menu = QMenu(self)
        paths = item.data(2, Qt.ItemDataRole.UserRole)
        choices = menu.addMenu("Открыть") if len(paths) > 1 else menu
        files = {}
        for path in paths:
            label = Path(path).suffix[1:].upper() if len(paths) > 1 else "Открыть"
            files[choices.addAction(label)] = Path(path)
        open_location = menu.addAction("Открыть расположение")
        copy = menu.addAction("Копировать текст")
        export = menu.addAction("Экспортировать как…")
        menu.addSeparator()
        remove = menu.addAction("Удалить")
        action = menu.exec(self.listing.viewport().mapToGlobal(pos))
        menu.deleteLater()
        if action in files:
            self.open_history_path(files[action])
        elif action == open_location:
            self.open_history_path(Path(filename), folder=True)
        elif action == copy:
            try:
                QApplication.clipboard().setText(plain_text(self.history.transcript(record_id, filename)))
            except Exception as error:
                QMessageBox.warning(self, "Не удалось скопировать текст", str(error))
        elif action == export:
            self.export_history(record_id, filename, item.text(1))
        elif action == remove:
            self.delete_record(record_id, filename)

    def export_history(self, record_id, filename, name):
        dialog = QDialog(self)
        dialog.setWindowTitle("Экспорт расшифровки")
        dialog.setMinimumWidth(440)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(14)
        title = QLabel(objectName="section")
        title.setTextFormat(Qt.TextFormat.PlainText)
        title.setText(title.fontMetrics().elidedText(name, Qt.TextElideMode.ElideMiddle, 390))
        title.setToolTip(name)
        layout.addWidget(title)
        options = QHBoxLayout()
        options.addWidget(QLabel("Формат"))
        box = FormatBox()
        box.set_formats(self.format_box.formats())
        options.addWidget(box)
        check = TimecodeBox("Таймкоды в тексте")
        check.setChecked(self.timecodes.isChecked())
        check.setVisible(has_text(box))
        box.formatsChanged.connect(lambda: check.setVisible(has_text(box)))
        options.addWidget(check)
        options.addStretch()
        layout.addLayout(options)
        destination = Path(filename).parent
        if not destination.is_dir():
            destination = self.output_dir
        row = QHBoxLayout()
        browse = QPushButton(symbol("folder"), "Папка…")
        location = StatusLabel(Qt.TextElideMode.ElideMiddle)
        location.show_message(str(destination))

        def choose():
            nonlocal destination
            selected = QFileDialog.getExistingDirectory(dialog, "Куда сохранить", str(destination))
            if selected:
                destination = Path(selected)
                location.show_message(selected)

        browse.clicked.connect(choose)
        row.addWidget(browse)
        row.addWidget(location, 1)
        layout.addLayout(row)
        actions = QHBoxLayout()
        actions.addStretch()
        cancel = QPushButton("Отмена")
        cancel.clicked.connect(dialog.reject)
        actions.addWidget(cancel)
        save = QPushButton("Экспортировать", objectName="primary")
        save.setDefault(True)
        actions.addWidget(save)
        layout.addLayout(actions)

        def write():
            try:
                paths = self.history.reexport(record_id, filename, destination, suffixes(box), check.isChecked())
            except Exception as error:
                QMessageBox.warning(dialog, "Не удалось экспортировать", str(error))
                return
            if self.history.last_row:
                self.add_history_row(self.history.last_row, newest=True)
                self.listing.scrollToTop()
            else:
                QMessageBox.information(dialog, "Сохранено без истории", "\n".join(map(str, paths)))
            dialog.accept()

        save.clicked.connect(write)
        dialog.exec()
        dialog.deleteLater()

    def delete_selected_record(self):
        items = self.listing.selectedItems()
        if items:
            self.delete_record(*items[0].data(0, Qt.ItemDataRole.UserRole))

    def delete_record(self, record_id, filename):
        try:
            self.history.remove(record_id, filename)
        except sqlite3.Error as error:
            QMessageBox.warning(self, "Не удалось удалить запись из истории", str(error))
            return
        for index in range(self.listing.topLevelItemCount()):
            item = self.listing.topLevelItem(index)
            if item.data(0, Qt.ItemDataRole.UserRole) == (record_id, filename):
                self.listing.takeTopLevelItem(index)
                break

    def choose_audio(self):
        names, _ = QFileDialog.getOpenFileNames(
            self, "Добавить файлы в очередь", "", MEDIA_FILTER,
        )
        self.add_files(Path(name) for name in names)

    def choose_folder(self):
        chosen = QFileDialog.getExistingDirectory(self, "Добавить папку с подпапками")
        if chosen:
            self.add_files([Path(chosen)])

    def folder_scanned(self, count):
        self.scanning -= 1
        if not self.scanning and not self.job:
            self.show_progress("" if count else "В папке нет доступных аудио и видео", 0)
        self.update_controls()

    def dragEnterEvent(self, event):
        if any(url.isLocalFile() for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        self.add_files(Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile())
        event.acceptProposedAction()

    def append_pending(self, path, track=0):
        path = path.absolute()
        item = QTreeWidgetItem([path.name, "Ожидает", f"№ {track + 1}", "…"])
        if path.suffix.lower() in VIDEO_SUFFIXES:
            item.setIcon(0, symbol("video", "#b6bfc9"))
        elif path.suffix.lower() in AUDIO_SUFFIXES:
            item.setIcon(0, symbol("audio", "#b6bfc9"))
        item.setData(2, TrackDelegate.available_role, True)
        item.setData(0, Qt.ItemDataRole.UserRole, str(path))
        item.setData(2, Qt.ItemDataRole.UserRole, track)
        item.setToolTip(0, str(path))
        item.setToolTip(2, "Выбрать аудиодорожку")
        self.queue.addTopLevelItem(item)
        self.pending.append(item)
        self.probing.setdefault(str(path), []).append(item)
        self.scanner.probe(path)

    def show_duration(self, filename, seconds):
        for item in self.probing.pop(filename, []):
            item.setText(3, duration_label(seconds) if seconds else "—")
            item.setToolTip(3, "Длительность записи" if seconds else "Не удалось определить длительность")

    def add_files(self, paths):
        files = []
        for path in paths:
            if path.is_dir():
                self.scanning += 1
                if self.job is None:
                    self.show_progress("Поиск аудио и видео…", 0)
                self.scanner.scan_folder(path)
            elif path.is_file():
                files.append(path)
        self.add_batch(files)

    def add_batch(self, paths):
        for path in paths:
            self.append_pending(path)
        self.save_queue()
        self.update_controls()

    def restore_queue(self):
        if not self.persist_queue or not self.queue_path.exists():
            return
        try:
            entries = json.loads(self.queue_path.read_text(encoding="utf-8"))
            if not isinstance(entries, list):
                raise ValueError("Invalid queue")
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                path, track = entry.get("path"), entry.get("track", 0)
                if isinstance(path, str) and Path(path).is_absolute() and isinstance(track, int) and track >= 0:
                    self.append_pending(Path(path), track)
        except (OSError, ValueError):
            logging.exception("Cannot restore queue")
            self.queue_notice = "Не удалось восстановить очередь."

    def save_queue(self):
        if not self.persist_queue:
            return
        items = list(self.pending)
        if self.active_item is not None and self.active_item not in items:
            items.insert(0, self.active_item)
        entries = [{"path": item.data(0, Qt.ItemDataRole.UserRole),
                    "track": item.data(2, Qt.ItemDataRole.UserRole)} for item in items]
        data = json.dumps(entries, ensure_ascii=False).encode("utf-8")
        target = QSaveFile(str(self.queue_path))
        if not target.open(QIODevice.OpenModeFlag.WriteOnly) or target.write(data) != len(data) or not target.commit():
            self.show_progress("Не удалось сохранить очередь на диске", 0)

    def choose_track(self, item, column):
        if column != 2 or self.job is not None or item not in self.pending:
            return
        source = Path(item.data(0, Qt.ItemDataRole.UserRole))

        def select(text):
            tracks = json.loads(text)
            current = min(item.data(2, Qt.ItemDataRole.UserRole), len(tracks) - 1)
            label, ok = QInputDialog.getItem(self, "Выберите аудиодорожку", source.name, tracks, current, False)
            if ok and item in self.pending:
                index = tracks.index(label)
                item.setData(2, Qt.ItemDataRole.UserRole, index)
                item.setText(2, f"№ {index + 1}")
                item.setToolTip(2, label)
                self.save_queue()
            self.show_progress("", 0)

        self.start_job(lambda cancel, progress: json.dumps(track_names(source, cancel)), select, "Чтение дорожек…")

    def remove_selected(self):
        for item in self.queue.selectedItems():
            if item is self.active_item:
                continue
            if item in self.pending:
                self.pending.remove(item)
            filename = item.data(0, Qt.ItemDataRole.UserRole)
            if filename in self.probing:
                self.probing[filename].remove(item)
                if not self.probing[filename]:
                    del self.probing[filename]
            self.queue.takeTopLevelItem(self.queue.indexOfTopLevelItem(item))
        self.save_queue()
        self.update_controls()

    def choose_model(self):
        folder = QFileDialog.getExistingDirectory(self, "Выберите папку с файлами GigaAM-v4 RNN-T")
        if folder:
            self.prepare_model(Path(folder))

    def prepare_model(self, source):
        self.start_job(
            lambda cancel, progress: install_model(self.model_dir, source, cancel, progress),
            self.model_installed,
            "Подготовка модели…",
        )

    def model_installed(self, _):
        self.model_invalid = False
        self.engine = Transcriber(self.model_dir)
        self.show_progress("Модель готова к работе", 100)

    def start_recognition(self):
        if self.model_invalid or not self.pending or self.job is not None or self.closing:
            return
        self.active_item = self.pending.popleft()
        self.active_item.setText(1, "Распознаётся")
        self.active_item.setData(2, TrackDelegate.available_role, False)
        if self.active_item.toolTip(2) == "Выбрать аудиодорожку":
            self.active_item.setToolTip(2, "")
        self.queue.scrollToItem(self.active_item)
        path = Path(self.active_item.data(0, Qt.ItemDataRole.UserRole))
        track = self.active_item.data(2, Qt.ItemDataRole.UserRole)
        self.start_job(
            lambda cancel, progress: self.engine.recognize(
                path, cancel, progress, track=track, return_words=True, remaining=self.job.remaining.emit),
            lambda words: self.show_result(words, path),
            "Подготовка аудио…",
        )

    def start_job(self, action, on_success, label):
        if self.job is not None:
            return
        self.job = Job(action, self)
        self.on_success = on_success
        self.job.progress.connect(self.job_progress)
        self.job.remaining.connect(self.set_eta)
        self.job.completed.connect(self.job_completed)
        self.job.failed.connect(self.job_failed)
        self.job.invalid_model.connect(self.model_error)
        self.job.cancelled.connect(self.job_cancelled)
        self.job.finished.connect(self.job_finished)
        self.show_progress(label, -1)
        self.update_controls()
        self.job.start()

    @Slot(str, int)
    def job_progress(self, label, value):
        if self.job is not None and not self.job.cancel.is_set():
            self.show_progress(label, value)

    @Slot(float)
    def set_eta(self, seconds):
        if self.job is None or self.job.cancel.is_set() or self.active_item is None:
            return
        self.deadline = monotonic() + seconds
        self.update_eta()
        self.eta_timer.start()

    def update_eta(self):
        seconds = self.deadline - monotonic()
        self.eta.setText("Осталось ≈ " + duration_label(seconds) if seconds >= 1 else "Ещё немного…")
        self.eta.show()

    def show_progress(self, text, value):
        if value < 0 or value >= 100:
            self.eta_timer.stop()
            self.eta.hide()
        self.status.show_message(text)
        self.percent.setText(f"{value}%" if self.job is not None and 0 <= value < 100 else "")
        self.progress.setVisible(value != 0 or self.job is not None)
        self.progress.setRange(0, 0 if value < 0 else 100)
        if value >= 0:
            self.progress.setValue(value)

    def cancel_job(self):
        if self.job is not None:
            self.job.cancel.set()
            self.show_progress("Отмена…", -1)
            self.update_controls()

    @Slot(object)
    def job_completed(self, text):
        if self.job.cancel.is_set():
            self.job_cancelled()
        else:
            self.on_success(text)

    @Slot()
    def job_cancelled(self):
        if self.active_item is not None:
            self.requeue_active()
        self.show_progress("Операция отменена", 0)

    def requeue_active(self):
        self.active_item.setText(1, "Ожидает")
        self.active_item.setData(2, TrackDelegate.available_role, True)
        if not self.active_item.toolTip(2):
            self.active_item.setToolTip(2, "Выбрать аудиодорожку")
        self.pending.appendleft(self.active_item)

    @Slot(str)
    def model_error(self, text):
        self.model_invalid = True
        if self.active_item is not None:
            self.requeue_active()
        self.show_progress(text, 0)

    @Slot(str)
    def job_failed(self, text):
        if self.job.cancel.is_set():
            self.job_cancelled()
            return
        self.show_progress("Ошибка", 0)
        if self.active_item is not None:
            self.active_item.setText(1, "Ошибка")
            self.active_item.setForeground(1, QColor("#ffb1ab"))
            self.active_item.setToolTip(1, text)
        elif not self.closing:
            QMessageBox.warning(self, "Не удалось выполнить операцию", text)

    @Slot()
    def job_finished(self):
        advance = self.active_item is not None and not self.job.cancel.is_set() and not self.model_invalid
        if self.active_item is not None:
            self.active_item = None
            self.save_queue()
        self.job.deleteLater()
        self.job = None
        self.on_success = None
        self.eta_timer.stop()
        self.eta.hide()
        self.percent.clear()
        self.progress.setVisible(self.progress.value() > 0)
        self.update_controls()
        if self.closing:
            self.close()
        elif advance and self.pending:
            self.start_recognition()
        elif advance:
            self.show_progress("Обработка очереди завершена", 100)

    def show_result(self, text, path):
        if not text:
            self.active_item.setText(1, "Нет речи")
            self.show_progress("Речь не обнаружена", 100)
            return
        try:
            saved = self.history.save_many(
                self.output_dir, path, suffixes(self.format_box), text,
                include_timecodes=self.timecodes.isChecked(),
            )
        except Exception as error:
            self.active_item.setText(1, "Ошибка сохранения")
            self.active_item.setForeground(1, QColor("#ffb1ab"))
            self.active_item.setToolTip(1, f"{error}\nДважды нажмите, чтобы сохранить текст в другую папку.")
            self.active_item.setData(1, Qt.ItemDataRole.UserRole, text if isinstance(text, str) else sentence_lines(text))
            return
        self.active_item.setToolTip(1, "\n".join(map(str, saved)))
        if self.history.last_row:
            self.active_item.setText(1, "Готово")
            self.active_item.setForeground(1, QColor("#84dfca"))
            self.add_history_row(self.history.last_row, newest=True)
            self.show_progress("Сохранено в истории", 100)
        else:
            self.active_item.setText(1, "Сохранено без истории")
            self.active_item.setData(1, Qt.ItemDataRole.UserRole + 1, str(saved[0]))

    def recover_result(self, item, column):
        saved = item.data(1, Qt.ItemDataRole.UserRole + 1)
        if saved:
            self.open_history_path(Path(saved))
            return
        text = item.data(1, Qt.ItemDataRole.UserRole)
        if text:
            self.text_dialog(item.text(0), text)

    def text_dialog(self, title, text):
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.resize(720, 480)
        layout = QVBoxLayout(dialog)
        editor = QTextEdit()
        editor.setPlainText(text)
        layout.addWidget(editor)
        actions = QHBoxLayout()
        copy = QPushButton("Копировать")
        copy.clicked.connect(lambda: QApplication.clipboard().setText(editor.toPlainText()))
        actions.addWidget(copy)
        def save():
            filters = ";;".join(f"{ext[1:].upper()} (*{ext})" for ext in SUFFIXES)
            chosen, fmt = QFileDialog.getSaveFileName(dialog, "Сохранить расшифровку", str(self.output_dir / Path(title).stem), filters)
            if not chosen:
                return
            destination = Path(chosen)
            if destination.suffix.lower() not in SUFFIXES:
                destination = Path(chosen + fmt[fmt.rfind("."):-1])
                if destination.exists() and QMessageBox.question(dialog, "Заменить файл?", str(destination)) != QMessageBox.StandardButton.Yes:
                    return
            try:
                export_file(destination, title, editor.toPlainText(),
                            include_timecodes=self.timecodes.isChecked())
            except Exception as error:
                QMessageBox.warning(dialog, "Ошибка сохранения", str(error))
                return
            dialog.accept()
        other = QPushButton("Сохранить как…")
        other.clicked.connect(save)
        actions.addWidget(other)
        layout.addLayout(actions)
        dialog.exec()

    def closeEvent(self, event):
        if self.job is None:
            self.scanner.shutdown()
            if self.persist_queue:
                self.queue_lock.unlock()
                self.persist_queue = False
            event.accept()
        else:
            self.closing = True
            self.cancel_job()
            event.ignore()


def run_window(model_dir: Path) -> int:
    application = QApplication([sys.argv[0]])
    configure_appearance(application)
    window = Window(model_dir)
    window.show()
    return application.exec()
