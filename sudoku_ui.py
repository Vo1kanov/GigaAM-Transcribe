import time
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QRectF, QPointF, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QIcon, QPixmap
from PySide6.QtWidgets import (QWidget, QDialog, QLabel, QPushButton, QVBoxLayout, QHBoxLayout,
                               QMessageBox, QSizePolicy)

from sudoku import Round, DIGITS, ROW, COL, BOX

CENTER = Qt.AlignmentFlag.AlignCenter


class PullTitle(QLabel):
    opened = Signal()

    def __init__(self, text):
        super().__init__(text, objectName="title")
        self.anchor = None
        self.offset = 0
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.anchor = event.globalPosition()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()

    def mouseMoveEvent(self, event):
        if self.anchor is not None:
            distance = (event.globalPosition() - self.anchor).manhattanLength()
            self.offset = min(16, int(distance / 4))
            self.setIndent(self.offset)

    def mouseReleaseEvent(self, event):
        if self.anchor is not None and event.button() == Qt.MouseButton.LeftButton:
            pulled = (event.globalPosition() - self.anchor).manhattanLength() >= 40
            self.anchor = None
            self.setIndent(0)
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            if pulled:
                self.opened.emit()


def clock_text(seconds):
    m, s = divmod(int(seconds), 60)
    return f"{m:02}:{s:02}"


def pencil_icon():
    icon = QIcon()
    for state, ink in ((QIcon.State.Off, "#eef4f5"), (QIcon.State.On, "#173a30")):
        image = QPixmap(32, 32)
        image.fill(Qt.GlobalColor.transparent)
        p = QPainter(image)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(QColor(ink), 2))
        p.drawPolyline([QPointF(x,y) for x,y in [(5,26),(7,19),(21,5),(26,10),(12,24),(5,26)]])
        p.drawLine(18,8,23,13)
        p.end()
        icon.addPixmap(image,QIcon.Mode.Normal,state)
    return icon


class Board(QWidget):
    picked = Signal(int)
    typed = Signal(int)
    pencil_key = Signal()
    clear_key = Signal()

    def __init__(self):
        super().__init__()
        self.game = None
        self.cell = -1
        self.digit = 0
        self.error = -1
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(270, 270)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setAccessibleName("Поле судоку 9 на 9")

    def frame(self):
        side = min(self.width(), self.height()) - 6
        return QRectF((self.width()-side)/2, (self.height()-side)/2, side, side)

    def mousePressEvent(self, event):
        rect = self.frame()
        pos = event.position()
        if event.button() == Qt.MouseButton.LeftButton and rect.contains(pos):
            c = min(8, int((pos.x()-rect.x())*9/rect.width()))
            r = min(8, int((pos.y()-rect.y())*9/rect.height()))
            self.picked.emit(r*9+c)
            self.setFocus()

    def keyPressEvent(self, event):
        if event.text() in "123456789" and len(event.text()) == 1:
            self.typed.emit(int(event.text()))
            return
        k = event.key()
        if k in (Qt.Key.Key_P, Qt.Key.Key_Space):
            self.pencil_key.emit()
        elif k in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.clear_key.emit()
        elif k in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down):
            r, c = divmod(max(0, self.cell), 9)
            dr, dc = {Qt.Key.Key_Left:(0,-1),Qt.Key.Key_Right:(0,1),
                      Qt.Key.Key_Up:(-1,0),Qt.Key.Key_Down:(1,0)}[k]
            self.picked.emit(max(0,min(8,r+dr))*9+max(0,min(8,c+dc)))
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event):
        if self.game is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        f = self.frame()
        step = f.width()/9
        g = self.game
        font = QFont(self.font())
        for i, val in enumerate(g.values):
            r, c = divmod(i,9)
            x, y = f.x()+step*c, f.y()+step*r
            rect = QRectF(x,y,step,step)
            base = "#1c252c" if (r//3+c//3)%2 else "#20292f"
            if self.cell >= 0 and (ROW[self.cell]==r or COL[self.cell]==c or BOX[self.cell]==BOX[i]):
                base = "#273b42"
            if val and val == self.digit:
                base = "#316356"
            if i == self.cell:
                base = "#345d67"
            if i == self.error:
                base = "#793c4b"
            p.fillRect(rect,QColor(base))
            if val:
                p.setPen(QColor("#f1f5f7" if g.givens[i] else "#a5ebd7"))
                font.setPixelSize(int(step*.49))
                font.setWeight(QFont.Weight.DemiBold if g.givens[i] else QFont.Weight.Medium)
                p.setFont(font)
                p.drawText(rect,CENTER,str(val))
            elif g.notes[i]:
                font.setPixelSize(max(8,int(step*.21)))
                font.setWeight(QFont.Weight.Normal)
                p.setFont(font)
                p.setPen(QColor("#becad5"))
                for d in g.notes[i]:
                    nr,nc=divmod(d-1,3)
                    top=step*.04
                    h=(step-top-2)/3
                    p.drawText(QRectF(x+nc*step/3,y+top+nr*h,step/3,h),CENTER,str(d))
        for j in range(10):
            p.setPen(QPen(QColor("#81939d" if j%3==0 else "#42515b"), 1.8 if j%3==0 else .7))
            p.drawLine(QPointF(f.x()+j*step,f.top()),QPointF(f.x()+j*step,f.bottom()))
            p.drawLine(QPointF(f.left(),f.y()+j*step),QPointF(f.right(),f.y()+j*step))
        if self.cell >= 0:
            r,c=divmod(self.cell,9)
            p.setPen(QPen(QColor("#a1edda"),2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(QRectF(f.x()+step*c+1,f.y()+step*r+1,step-2,step-2))
        p.end()


class SudokuDialog(QDialog):
    def __init__(self, data_dir, parent):
        super().__init__(parent)
        self.setWindowTitle("Судоку · GigaAM")
        self.resize(540,665)
        self.setMinimumSize(398,510)
        self.data_dir=Path(data_dir)
        self.game=None
        self.elapsed=0.
        self.started=None
        self.brush=0
        layout=QVBoxLayout(self)
        layout.setContentsMargins(19,15,19,15)
        layout.setSpacing(7)
        head=QHBoxLayout()
        self.name=QLabel("Классическое",objectName="gameTitle")
        head.addWidget(self.name,1)
        self.lives=QLabel(objectName="lives")
        head.addWidget(self.lives)
        self.clock=QPushButton("00:00")
        self.clock.setToolTip("Рекорды")
        self.clock.clicked.connect(self.records)
        head.addWidget(self.clock)
        layout.addLayout(head)
        self.status=QLabel(objectName="hint")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.board=Board()
        self.board.picked.connect(self.pick)
        self.board.typed.connect(self.input_digit)
        layout.addWidget(self.board,1)
        pad=QHBoxLayout()
        pad.setSpacing(4)
        self.keys={}
        for d in DIGITS:
            slot=QWidget()
            row=QVBoxLayout(slot)
            row.setContentsMargins(0,0,0,0)
            btn=QPushButton(str(d),objectName="digit")
            btn.setCheckable(True)
            btn.setMinimumWidth(0)
            btn.clicked.connect(lambda _,v=d:self.input_digit(v))
            row.addWidget(btn)
            pad.addWidget(slot,1)
            self.keys[d]=btn
        layout.addLayout(pad)
        actions=QHBoxLayout()
        self.pencil=QPushButton("Карандаш")
        self.pencil.setIcon(pencil_icon())
        self.pencil.setToolTip("Заметки · пробел")
        self.pencil.setCheckable(True)
        self.pencil.clicked.connect(lambda: self.board.setFocus())
        self.board.pencil_key.connect(self.pencil.toggle)
        self.board.clear_key.connect(self.clear_notes)
        actions.addWidget(self.pencil)
        actions.addStretch()
        new=QPushButton("Новая игра")
        new.clicked.connect(self.new_game)
        actions.addWidget(new)
        layout.addLayout(actions)
        self.tick=QTimer(self)
        self.tick.setInterval(250)
        self.tick.timeout.connect(self.update_clock)
        self.flash=QTimer(self)
        self.flash.setSingleShot(True)
        self.flash.timeout.connect(self.clear_error)
        self.start()

    def clear_error(self):
        self.board.error=-1
        self.board.update()

    def start(self):
        self.pause()
        self.flash.stop()
        self.game=Round()
        self.board.game=self.game
        self.board.cell=-1
        self.board.digit=self.brush=0
        self.clear_error()
        self.pencil.setChecked(False)
        self.status.setText("В каждой строке, столбце и квадрате — цифры от 1 до 9.")
        self.elapsed=0.
        self.resume()
        self.sync()
        self.board.setFocus()

    def update_clock(self):
        seconds=self.elapsed+(time.monotonic()-self.started if self.started is not None else 0)
        self.clock.setText(clock_text(seconds))

    def pause(self):
        if self.started is not None:
            self.elapsed+=time.monotonic()-self.started
            self.started=None
        self.tick.stop()
        self.update_clock()

    def resume(self):
        if self.game and not self.game.finished and self.started is None and self.isVisible():
            self.started=time.monotonic()
            self.tick.start()

    def hideEvent(self,event):
        self.pause()
        super().hideEvent(event)

    def showEvent(self,event):
        super().showEvent(event)
        self.resume()

    def new_game(self):
        if not self.game.finished:
            if QMessageBox.question(self,"Новая игра","Завершить текущую партию и начать новую?") != QMessageBox.StandardButton.Yes:
                return
        self.start()

    def sync(self):
        self.lives.setText("♥ " * self.game.lives + "♡ " * (3-self.game.lives))
        for d,button in self.keys.items():
            button.setVisible(self.game.values.count(d)<9)
            button.setEnabled(not self.game.finished)
            button.setChecked(d==self.board.digit)
        self.pencil.setEnabled(not self.game.finished)
        self.board.update()
        self.update_clock()

    def pick(self,i):
        self.board.cell=i
        val=self.game.values[i]
        if val:
            self.brush=0
            self.board.digit=val
        elif self.brush and not self.game.finished:
            self.place(i,self.brush)
        else:
            self.board.digit=0
        self.sync()

    def input_digit(self,d):
        if self.game.finished or self.game.values.count(d)==9:
            return
        self.board.digit=d
        i=self.board.cell
        if i>=0 and not self.game.values[i]:
            self.brush=0
            self.place(i,d)
        else:
            self.brush=d
        self.sync()
        self.board.setFocus()

    def clear_notes(self):
        if not self.game.finished and self.board.cell>=0:
            self.game.notes[self.board.cell].clear()
            self.board.update()

    def place(self,i,d):
        result=self.game.enter(i,d,self.pencil.isChecked())
        if result=="wrong":
            self.board.error=i
            self.flash.start(550)
            self.status.setText("Эта цифра не подходит. Попробуйте другую.")
        elif result=="correct":
            self.status.setText("Верно.")
        if self.game.values.count(d)==9:
            self.brush=0
        if self.game.finished:
            self.pause()
            if self.game.lives:
                self.status.setText("Поле решено! Время партии — "+clock_text(self.elapsed))
                self.save_record()
            else:
                self.status.setText("Жизни закончились. Начните новую игру, чтобы попробовать ещё раз.")

    def database(self):
        self.data_dir.mkdir(parents=True,exist_ok=True)
        db=sqlite3.connect(self.data_dir/"sudoku.sqlite3")
        db.execute("CREATE TABLE IF NOT EXISTS wins (mode TEXT, seconds INTEGER, day TEXT)")
        return db

    def save_record(self):
        try:
            with closing(self.database()) as db, db:
                db.execute("INSERT INTO wins VALUES(?,?,?)",("classic",int(self.elapsed),datetime.now().strftime("%d.%m.%Y")))
        except (OSError, sqlite3.Error):
            self.status.setText("Поле решено. Сохранить рекорд на диске не удалось.")

    def records(self):
        dialog=QDialog(self)
        dialog.setWindowTitle("Рекорды судоку")
        dialog.setMinimumWidth(320)
        layout=QVBoxLayout(dialog)
        layout.addWidget(QLabel("Лучшее время",objectName="gameTitle"))
        try:
            with closing(self.database()) as db:
                rows=db.execute("SELECT seconds, day FROM wins WHERE mode=? ORDER BY seconds, rowid LIMIT 5",("classic",)).fetchall()
                if not rows:
                    layout.addWidget(QLabel("Пока нет побед",objectName="hint"))
                for rank,(seconds,day) in enumerate(rows,1):
                    layout.addWidget(QLabel(f"{rank}.    {clock_text(seconds)}      {day}"))
        except (OSError,sqlite3.Error):
            layout.addWidget(QLabel("Не удалось прочитать рекорды."))
        close=QPushButton("Закрыть")
        close.clicked.connect(dialog.accept)
        layout.addWidget(close)
        dialog.exec()
