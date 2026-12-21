"""Shared desktop colours, symbols and lightweight views for the two file lists."""
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt, QSize, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPalette, QPixmap, QRadialGradient
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QGridLayout, QHeaderView, QLabel, QPushButton, QSizePolicy,
    QStyledItemDelegate, QStyle, QStyleOptionButton, QStyleOptionComboBox, QStylePainter,
    QTreeWidget, QWidget,
)


STYLE = """
QMainWindow, QDialog { background: #191c20; }
QWidget { font-size: 13px; }
QLabel, QCheckBox { color: #eef1f4; }
QLabel#title { font-size: 22px; font-weight: 650; }
QLabel#gameTitle { font-size: 23px; font-weight: 650; }
QLabel#hint, QLabel#modelStatus, QLabel#status { color: #b6bfc9; }
QLabel#section { font-size: 17px; font-weight: 600; }
QLabel#lives { color: #ffb1b8; font-size: 18px; }
QPushButton, QComboBox { background: #2b3036; color: #f2f4f6; border: 1px solid #444a51;
  border-radius: 5px; padding: 7px 12px; font-weight: 500; }
QComboBox { padding-right: 24px; }
QComboBox::drop-down { border: 0; width: 22px; }
QComboBox::down-arrow { image: none; }
QComboBox QAbstractItemView { background: #252a30; color: #eef1f4; selection-background-color: #30524f; }
QPushButton:hover, QComboBox:hover { background: #373d44; border-color: #58616a; }
QPushButton:pressed { background: #24292f; }
QPushButton:disabled, QComboBox:disabled { background: #23272c; color: #909aa5; border-color: #333940; }
QCheckBox { spacing: 8px; }
QCheckBox:disabled { color: #909aa5; }
QCheckBox::indicator { width: 15px; height: 15px; border: 1px solid #939da9; border-radius: 3px; }
QCheckBox::indicator:checked { background: #84dfca; border-color: #84dfca; }
QCheckBox::indicator:checked:disabled { background: #909aa5; border-color: #909aa5; }
QCheckBox::indicator:focus, QCheckBox::indicator:hover { border-color: white; }
QPushButton#primary:enabled, QPushButton:checked { background: #84dfca; color: #0e2925; border-color: #84dfca; font-weight: 600; }
QPushButton#primary:hover:enabled { background: #a0ebda; }
QPushButton#primary:pressed:enabled { background: #64c8b3; }
QPushButton#digit { padding: 6px 1px; font-size: 18px; }
QTreeWidget, QTextEdit { background: #21252a; color: #edf0f3; border: 1px solid #373d44;
  border-radius: 5px; selection-background-color: #30524f; selection-color: #f1fffb; }
QTreeWidget { outline: none; }
QTreeWidget::item { padding: 7px 10px; min-height: 18px; }
QTreeWidget::item:hover { background: #2b3137; }
QTreeWidget::item:selected { background: #30524f; }
QHeaderView { background: #2b3036; }
QHeaderView::section { color: #c1cad3; background: #2b3036; padding: 7px 12px; border: 0; font-weight: 500; }
QTextEdit { padding: 10px; }
QProgressBar { background: #363c43; border: 0; border-radius: 2px; }
QProgressBar::chunk { background: #84dfca; border-radius: 2px; }
QPushButton:focus, QComboBox:focus, QTreeWidget:focus { border-color: #99c5c0; }
QPushButton#primary:enabled:focus { border-color: white; }
QToolTip { color: #f1f6f7; background: #283237; border: 1px solid #59686e; padding: 4px; }
"""

_PATHS = {
    "add": "M12 5v14M5 12h14",
    "remove": "M5 12h14",
    "folder": "M2 7V5a1 1 0 0 1 1-1h6l2 2h10a1 1 0 0 1 1 1v11a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2ZM2 9h20",
    "play": "M6 4v16l13-8Z",
    "down": "M6 9l6 6 6-6",
    "check": "M5 12l5 5 9-10",
    "audio": "M3 10v4m4-8v12m5-15v18m5-14v10m4-7v4",
    "video": "M5 5h9q2 0 2 2v10q0 2-2 2H5q-2 0-2-2V7q0-2 2-2ZM16 10l5-3v10l-5-3",
}


@lru_cache(maxsize=32)
def symbol(name, color="#e4e9ef"):
    # Rasterise at 2x so Qt can also display these on high-DPI screens.
    icon = QIcon()
    for mode, ink in ((QIcon.Mode.Normal, color), (QIcon.Mode.Disabled, "#909aa5")):
        fill = ink if name == "play" else "none"
        weight = 3 if name == "check" else 1.8
        # Leave space between the glyph and its button caption.
        width = 42 if name in {"folder", "add", "remove", "play"} else 32
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="32" viewBox="0 0 {width * .75} 24">'
               f'<path d="{_PATHS[name]}" stroke="{ink}" stroke-width="{weight}" fill="{fill}" '
               'stroke-linecap="round" stroke-linejoin="round"/></svg>')
        image = QPixmap()
        image.loadFromData(svg.encode(), "SVG")
        image.setDevicePixelRatio(2)
        icon.addPixmap(image, mode)
    return icon


class Workspace(QWidget):
    """Paint the glow behind controls, without polling or intercepting clicks."""
    def __init__(self):
        super().__init__()
        self.pointer = None
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)

    def glow_radius(self):
        return min(440, max(260, self.width() * .39))

    def event(self, event):
        # Qt propagates hover events through child controls to their ancestors.
        if event.type() in (QEvent.Type.HoverMove, QEvent.Type.HoverLeave):
            point = event.position() if event.type() == QEvent.Type.HoverMove else None
            if self.pointer != point:
                radius = self.glow_radius()
                for center in (self.pointer, point):
                    if center is not None:
                        self.update(QRectF(center.x() - radius, center.y() - radius,
                                           radius * 2, radius * 2).toAlignedRect())
                self.pointer = point
        return super().event(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        base = QRadialGradient(QPointF(self.width() * .32, self.height() * .45),
                               max(self.width(), self.height()) * .65)
        base.setColorAt(0, QColor("#18372c"))
        base.setColorAt(.55, QColor("#192923"))
        base.setColorAt(1, QColor("#191c20"))
        painter.fillRect(event.rect(), base)
        if self.pointer is not None:
            glow = QRadialGradient(self.pointer, self.glow_radius())
            glow.setColorAt(0, QColor(53, 224, 123, 38))
            glow.setColorAt(.5, QColor(53, 224, 123, 15))
            glow.setColorAt(1, QColor(53, 224, 123, 0))
            painter.fillRect(event.rect(), glow)


class TimecodeBox(QCheckBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        if self.isChecked():
            option = QStyleOptionButton()
            self.initStyleOption(option)
            box = self.style().subElementRect(QStyle.SubElement.SE_CheckBoxIndicator, option, self)
            painter = QPainter(self)
            symbol("check", "#102825").paint(painter, box)


class StatusLabel(QLabel):
    def __init__(self, elide=Qt.TextElideMode.ElideRight):
        super().__init__(objectName="status")
        self.elide = elide
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def show_message(self, message):
        self.setToolTip(message)
        self.setText(self.fontMetrics().elidedText(message, self.elide, self.width()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.show_message(self.toolTip())


class _FormatCheck(TimecodeBox):
    def hitButton(self, pos):
        return self.rect().contains(pos)


class _FormatMenu(QFrame):
    """Keep the popup open while checking formats. The right button selects just one."""
    def __init__(self, owner, formats):
        super().__init__(owner, Qt.WindowType.Popup)
        self.owner = owner
        self.setObjectName("formatMenu")
        self.setStyleSheet("""
            QFrame#formatMenu { background: #252a30; border: 1px solid #444a51; }
            QCheckBox { padding: 4px; border: 1px solid transparent; border-radius: 4px; }
            QCheckBox:hover { background: #373d44; }
            QCheckBox:focus { border-color: #99c5c0; }
            QPushButton#only { color: #b6bfc9; background: transparent; padding: 4px 8px;
                border: 1px solid transparent; border-radius: 4px; }
            QPushButton#only:hover, QPushButton#only:focus { color: #eef1f4; background: #373d44; }
            QPushButton#only:focus { border-color: #99c5c0; }
            QPushButton#only:disabled { color: #909aa5; }
        """)
        grid = QGridLayout(self)
        grid.setContentsMargins(8, 8, 8, 8)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(3)
        labels = {"TXT": "Текст", "DOCX": "Word", "MD": "Markdown", "SRT": "Субтитры",
                  "VTT": "Веб-субтитры", "CSV": "Таблица"}
        self.checks = {}
        self.only = {}
        for i, fmt in enumerate(formats):
            check = _FormatCheck(fmt)
            check.setAccessibleName(f"{fmt} — {labels[fmt]}")
            check.clicked.connect(lambda checked, f=fmt: self.toggle(f, checked))
            self.checks[fmt] = check
            check.installEventFilter(self)
            grid.addWidget(check, i, 0, 1, 2)
            label = QLabel(labels[fmt], objectName="hint")
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            label.setBuddy(check)
            grid.addWidget(label, i, 1)
            only = QPushButton("Только", objectName="only")
            only.setAccessibleName(f"Только {fmt}")
            only.clicked.connect(lambda _, f=fmt: self.select_one(f))
            self.only[fmt] = only
            grid.addWidget(only, i, 2)
        grid.setColumnMinimumWidth(0, max(check.sizeHint().width() for check in self.checks.values()))
        grid.setColumnMinimumWidth(1, max(self.fontMetrics().horizontalAdvance(s) for s in labels.values()) + 16)
        done = QPushButton("Готово")
        done.clicked.connect(self.hide)
        grid.addWidget(done, len(formats), 0, 1, 3)

    def toggle(self, fmt, checked):
        selected = self.owner.formats()
        if checked:
            selected.append(fmt)
        elif len(selected) > 1:
            selected.remove(fmt)
        self.owner.set_formats(selected)

    def select_one(self, fmt):
        self.owner.set_formats([fmt])
        self.hide()

    def sync(self, selected):
        for fmt, check in self.checks.items():
            check.setChecked(fmt in selected)
            self.only[fmt].setEnabled(selected != [fmt])

    def mousePressEvent(self, event):
        # A second click on the selector should close it, not replay and reopen.
        if self.owner.rect().contains(self.owner.mapFromGlobal(event.globalPosition().toPoint())):
            self.setAttribute(Qt.WidgetAttribute.WA_NoMouseReplay)
        super().mousePressEvent(event)

    def eventFilter(self, widget, event):
        if event.type() == QEvent.Type.KeyPress and event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            choices = list(self.checks.values())
            step = 1 if event.key() == Qt.Key.Key_Down else -1
            choices[(choices.index(widget) + step) % len(choices)].setFocus()
            return True
        return super().eventFilter(widget, event)

    def keyPressEvent(self, event):
        key = event.key()
        if key in (Qt.Key.Key_Escape, Qt.Key.Key_F4):
            self.hide()
        elif key in (Qt.Key.Key_Enter, Qt.Key.Key_Return):
            focused = self.focusWidget()
            if focused in self.only.values():
                focused.click()
            else:
                self.hide()
        else:
            super().keyPressEvent(event)


class FormatBox(QComboBox):
    formatsChanged = Signal()

    def __init__(self, parent=None):
        from records import FORMATS
        super().__init__(parent)
        self._selected = []
        self.addItems(FORMATS)
        self.menu = _FormatMenu(self, FORMATS)
        self.setFixedWidth(max(120, self.fontMetrics().horizontalAdvance("DOCX, DOCX") + 42))
        self.currentIndexChanged.connect(self._select_current)
        self.set_formats(["TXT"])

    def formats(self):
        return self._selected.copy()

    def set_formats(self, formats):
        if isinstance(formats, str):
            formats = formats.split(",")
        selected = list(dict.fromkeys(str(f).strip().upper() for f in formats))
        selected = [f for f in selected if f in self.menu.checks] or ["TXT"]
        self.menu.sync(selected)
        if selected == self._selected:
            return
        self._selected = selected
        super().setCurrentText(selected[0])
        self.setToolTip("Выбранные форматы — " + ", ".join(selected))
        self.setAccessibleDescription(self.toolTip())
        self.update()
        self.formatsChanged.emit()

    def _select_current(self, index):
        if index >= 0 and self.itemText(index) != self._selected[0]:
            self.set_formats([self.itemText(index)])

    def setCurrentText(self, text):
        self.set_formats([text])

    def showPopup(self):
        if self.menu.isVisible():
            self.hidePopup()
            return
        if not self.isEnabled():
            return
        self.menu.adjustSize()
        position = self.mapToGlobal(QPoint(0, self.height() + 3))
        screen = self.screen().availableGeometry()
        if position.y() + self.menu.height() > screen.bottom() + 1:
            position.setY(self.mapToGlobal(QPoint(0, 0)).y() - self.menu.height() - 3)
        position.setY(max(position.y(), screen.top()))
        position.setX(max(screen.left(), min(position.x(), screen.right() - self.menu.width() + 1)))
        self.menu.move(position)
        self.menu.show()
        self.menu.checks[self._selected[0]].setFocus()

    def hidePopup(self):
        self.menu.hide()
        super().hidePopup()

    def keyPressEvent(self, event):
        key = event.key()
        # Keep Home → TXT and End → SRT, Up → DOCX from the old selector.
        quick = ("TXT", "MD", "VTT", "CSV", "DOCX", "SRT")
        if key in (Qt.Key.Key_Space, Qt.Key.Key_F4, Qt.Key.Key_Enter, Qt.Key.Key_Return) or (
                key == Qt.Key.Key_Down and event.modifiers() & Qt.KeyboardModifier.AltModifier):
            self.showPopup()
        elif key in (Qt.Key.Key_Home, Qt.Key.Key_End):
            self.setCurrentText(quick[0] if key == Qt.Key.Key_Home else quick[-1])
        elif key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            step = 1 if key == Qt.Key.Key_Down else -1
            self.setCurrentText(quick[max(0, min(len(quick) - 1, quick.index(self.currentText()) + step))])
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event):
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        if len(self._selected) > 2:
            option.currentText = f"{self._selected[0]} +{len(self._selected) - 1}"
        else:
            option.currentText = ", ".join(self._selected)
        painter = QStylePainter(self)
        painter.drawComplexControl(QStyle.ComplexControl.CC_ComboBox, option)
        painter.drawControl(QStyle.ControlElement.CE_ComboBoxLabel, option)
        symbol("down").paint(painter, self.width() - 24, (self.height() - 16) // 2, 16, 16,
                             Qt.AlignmentFlag.AlignCenter, QIcon.Mode.Normal if self.isEnabled() else QIcon.Mode.Disabled)


class FileList(QTreeWidget):
    def __init__(self, columns, stretch, placeholder):
        super().__init__()
        self.placeholder = placeholder
        self.setHeaderLabels(columns)
        self.setRootIsDecorated(False)
        self.setUniformRowHeights(True)
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.setIconSize(QSize(16, 16))
        header = self.header()
        # Qt stretches the last column by default, ignoring its resize mode.
        header.setStretchLastSection(False)
        header.setMinimumSectionSize(108 if len(columns) == 4 else 132)
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(stretch, QHeaderView.ResizeMode.Stretch)

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.topLevelItemCount():
            painter = QPainter(self.viewport())
            painter.setPen(QColor("#b6bfc9"))
            painter.drawText(self.viewport().rect(), Qt.AlignmentFlag.AlignCenter, self.placeholder)


class TrackDelegate(QStyledItemDelegate):
    """Show the selector only while a queued track can actually be changed."""
    enabled = True
    available_role = Qt.ItemDataRole.UserRole + 1

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        if self.enabled and index.data(self.available_role):
            x = option.rect.left() + option.fontMetrics.horizontalAdvance(index.data()) + 17
            symbol("down", "#84dfca").paint(painter, x, option.rect.center().y() - 7, 16, 16)


def configure_appearance(application):
    application.setApplicationName("GigaAM Transcribe")
    application.setStyle("Fusion")
    palette = application.palette()
    for role, color in {
        "Window": "#191c20", "WindowText": "#eef1f4", "Base": "#21252a", "Text": "#eef1f4",
        "Button": "#2b3036", "ButtonText": "#eef1f4", "Highlight": "#30524f",
        "HighlightedText": "#f1fffb", "Light": "#59616b", "Mid": "#444a51", "Dark": "#191c20",
    }.items():
        palette.setColor(getattr(QPalette.ColorRole, role), QColor(color))
    application.setPalette(palette)
    font_id = QFontDatabase.addApplicationFont(str(Path(__file__).with_name("Inter.ttf")))
    families = QFontDatabase.applicationFontFamilies(font_id)
    application.setFont(QFont(families[0] if families else "Segoe UI", 10))
    application.setStyleSheet(STYLE)
    application.setWindowIcon(QIcon(str(Path(__file__).with_name("app.ico"))))
