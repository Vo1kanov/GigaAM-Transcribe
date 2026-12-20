from __future__ import annotations

import json
import logging
import sys
from collections import deque
from pathlib import Path
from threading import Event
from datetime import datetime
import sqlite3
from urllib.error import URLError

from PySide6.QtCore import QSize, QThread, Qt, Signal, Slot, QSettings, QStandardPaths, QUrl, QSaveFile, QIODevice, QLockFile
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QHBoxLayout, QLabel, QMainWindow, QMessageBox,
    QPushButton, QProgressBar, QTextEdit, QVBoxLayout, QBoxLayout, QDialog,
    QTreeWidget, QTreeWidgetItem, QMenu, QInputDialog,
)

from model_store import Cancelled, default_model_dir, install_model, model_files_present, profile_directory, verify_model, ModelError
from transcription import Transcriber, track_names
from sudoku_ui import PullTitle, SudokuDialog
from records import History, export_file
from appearance import (FileList, FormatBox, StatusLabel, TimecodeBox, TrackDelegate, Workspace,
                        configure_appearance, symbol)


class Job(QThread):
    progress = Signal(str, int)
    completed = Signal(str)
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
            self.completed.emit(result or "")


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
        self.setWindowTitle("GigaAM Transcribe 2.2.2")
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
        self.remove_button = QPushButton(symbol("remove"), "Убрать")
        self.remove_button.clicked.connect(self.remove_selected)
        file_layout.addWidget(self.remove_button)
        layout.addLayout(file_layout)
        self.queue = FileList(["Файл", "Статус", "Аудиодорожка"], 0, "Перетащите сюда аудио или видео")
        self.queue.setAccessibleName("Очередь файлов")
        self.queue.setSelectionMode(QTreeWidget.SelectionMode.ExtendedSelection)
        self.track_delegate = TrackDelegate(self.queue)
        self.queue.setItemDelegateForColumn(2, self.track_delegate)
        self.queue.itemClicked.connect(self.choose_track)
        self.queue.itemSelectionChanged.connect(self.update_controls)
        self.queue.itemDoubleClicked.connect(self.recover_result)
        layout.addWidget(self.queue, 1)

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
        self.format_box.addItems(["TXT", "DOCX", "SRT"])
        self.format_box.setCurrentText(self.settings.value("format", "TXT"))
        self.format_box.currentTextChanged.connect(lambda value: self.settings.setValue("format", value))
        options.addWidget(self.format_box)
        options.addSpacing(8)
        self.timecodes = TimecodeBox("Таймкоды в тексте")
        self.timecodes.setChecked(self.settings.value("includeTimecodes", True, type=bool))
        self.timecodes.toggled.connect(lambda checked: self.settings.setValue("includeTimecodes", checked))
        self.timecodes.setVisible(self.format_box.currentText() != "SRT")
        self.format_box.currentTextChanged.connect(lambda fmt: self.timecodes.setVisible(fmt != "SRT"))
        options.addWidget(self.timecodes)
        options.addStretch()
        self.folder_button = QPushButton(symbol("folder"), "Папка сохранения…")
        self.folder_button.setToolTip(str(self.output_dir))
        self.folder_button.clicked.connect(self.choose_output_dir)
        options.addWidget(self.folder_button)
        layout.addLayout(options)

        controls = QHBoxLayout()
        self.start_button = QPushButton(symbol("play", "#0e2925"), "Запустить очередь", objectName="primary")
        for button in (self.start_button, self.open_button, self.remove_button, self.folder_button):
            button.setIconSize(QSize(21, 16))
        self.start_button.clicked.connect(self.start_recognition)
        self.start_button.setMinimumWidth(self.start_button.sizeHint().width())
        self.cancel_button = QPushButton("Отмена")
        self.cancel_button.clicked.connect(self.cancel_job)
        self.status = StatusLabel()
        self.percent = QLabel(objectName="hint")
        controls.setSpacing(10)
        controls.addWidget(self.start_button)
        controls.addWidget(self.cancel_button)
        controls.addSpacing(4)
        controls.addWidget(self.status, 1)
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
        self.listing.setToolTip("Двойной щелчок открывает расшифровку. Правая кнопка — действия с записью.")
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

    def update_controls(self):
        busy = self.job is not None
        ready = not self.model_invalid and model_files_present(self.model_dir)
        self.download_button.setText("Восстановить" if self.model_invalid else "Установить")
        self.download_button.setVisible(not ready)
        self.layout_model_controls()
        self.model_status.setStyleSheet("color: #ffb1ab" if self.model_invalid else "")
        self.track_delegate.enabled = not busy
        self.queue.viewport().update()
        self.start_button.setEnabled(not busy and ready and bool(self.pending))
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
        item = QTreeWidgetItem([date, str(name), path.suffix[1:].upper()])
        item.setData(0, Qt.ItemDataRole.UserRole, (record_id, filename))
        item.setToolTip(1, filename)
        if newest:
            self.listing.insertTopLevelItem(0, item)
        else:
            self.listing.addTopLevelItem(item)

    def open_history_item(self, item, column):
        _, filename = item.data(0, Qt.ItemDataRole.UserRole)
        self.open_history_path(Path(filename))

    def open_history_path(self, path, folder=False):
        if folder:
            path = path.parent
            available = path.is_dir()
        else:
            available = path.is_file() and path.suffix.lower() in (".txt", ".docx", ".srt")
        if not available or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            QMessageBox.warning(self, "Не удалось открыть папку" if folder else "Не удалось открыть расшифровку", str(path))

    def history_menu(self, pos):
        item = self.listing.itemAt(pos)
        if item is None:
            return
        self.listing.setCurrentItem(item)
        record_id, filename = item.data(0, Qt.ItemDataRole.UserRole)
        menu = QMenu(self)
        open_file = menu.addAction("Открыть")
        open_location = menu.addAction("Открыть расположение")
        menu.addSeparator()
        remove = menu.addAction("Удалить")
        action = menu.exec(self.listing.viewport().mapToGlobal(pos))
        menu.deleteLater()
        if action == open_file:
            self.open_history_path(Path(filename))
        elif action == open_location:
            self.open_history_path(Path(filename), folder=True)
        elif action == remove:
            self.delete_record(record_id, filename)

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
            self, "Добавить файлы в очередь", "", "Аудио и видео (*.wav *.mp3 *.m4a *.flac *.mp4);;Все файлы (*)",
        )
        self.add_files(Path(name) for name in names)

    def dragEnterEvent(self, event):
        if any(url.isLocalFile() and Path(url.toLocalFile()).is_file() for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        self.add_files(Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile())
        event.acceptProposedAction()

    def append_pending(self, path, track=0):
        item = QTreeWidgetItem([path.name, "Ожидает", f"№ {track + 1}"])
        if path.suffix.lower() in {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v"}:
            item.setIcon(0, symbol("video", "#b6bfc9"))
        elif path.suffix.lower() in {".mp3", ".wav", ".m4a", ".flac", ".ogg", ".opus", ".aac", ".wma"}:
            item.setIcon(0, symbol("audio", "#b6bfc9"))
        item.setData(2, TrackDelegate.available_role, True)
        item.setData(0, Qt.ItemDataRole.UserRole, str(path.absolute()))
        item.setData(2, Qt.ItemDataRole.UserRole, track)
        item.setToolTip(0, str(path))
        item.setToolTip(2, "Выбрать аудиодорожку")
        self.queue.addTopLevelItem(item)
        self.pending.append(item)

    def add_files(self, paths):
        for path in paths:
            if path.is_file():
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
        subtitles = self.format_box.currentText() == "SRT"
        self.start_job(
            lambda cancel, progress: self.engine.recognize(path, cancel, progress, subtitles=subtitles, track=track),
            lambda text: self.show_result(text, path),
            "Подготовка аудио…",
        )

    def start_job(self, action, on_success, label):
        if self.job is not None:
            return
        self.job = Job(action, self)
        self.on_success = on_success
        self.job.progress.connect(self.job_progress)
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

    def show_progress(self, text, value):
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

    @Slot(str)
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
            saved = self.history.save(
                self.output_dir, path, "." + self.format_box.currentText().lower(), text,
                include_timecodes=self.timecodes.isChecked(),
            )
        except Exception as error:
            self.active_item.setText(1, "Ошибка сохранения")
            self.active_item.setForeground(1, QColor("#ffb1ab"))
            self.active_item.setToolTip(1, f"{error}\nДважды нажмите, чтобы сохранить текст в другую папку.")
            self.active_item.setData(1, Qt.ItemDataRole.UserRole, text)
            return
        self.active_item.setToolTip(1, str(saved))
        if self.history.last_row:
            self.active_item.setText(1, "Готово")
            self.active_item.setForeground(1, QColor("#84dfca"))
            self.add_history_row(self.history.last_row, newest=True)
            self.show_progress("Сохранено в истории", 100)
        else:
            self.active_item.setText(1, "Сохранено без истории")
            self.active_item.setData(1, Qt.ItemDataRole.UserRole + 1, str(saved))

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
            chosen, fmt = QFileDialog.getSaveFileName(dialog, "Сохранить расшифровку", str(self.output_dir / Path(title).stem), "Word (*.docx);;Текст (*.txt);;Субтитры (*.srt)")
            if not chosen:
                return
            destination = Path(chosen)
            if destination.suffix.lower() not in (".txt", ".docx", ".srt"):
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
