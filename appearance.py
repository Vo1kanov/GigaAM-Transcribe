"""Shared desktop colours, symbols and lightweight views for the two file lists."""
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QSize
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPalette, QPixmap, QRadialGradient
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QHeaderView, QLabel, QSizePolicy, QStyledItemDelegate,
    QStyle, QStyleOptionButton, QTreeWidget, QWidget,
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
    def __init__(self):
        super().__init__(objectName="status")
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def show_message(self, message):
        self.setToolTip(message)
        self.setText(self.fontMetrics().elidedText(message, Qt.TextElideMode.ElideRight, self.width()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.show_message(self.toolTip())


class FormatBox(QComboBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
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
        header.setMinimumSectionSize(132)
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
