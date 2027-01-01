import os
import shutil
import subprocess
import time
from datetime import datetime

from PyQt5.QtCore import QAbstractTableModel, QModelIndex, Qt, QThread, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QKeySequence
from PyQt5.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QFileDialog, QFrame, QHBoxLayout,
                             QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox, QProgressBar, QPushButton,
                             QShortcut, QTableView, QTextEdit, QVBoxLayout, QWidget)

from core import bin as recycle
from core import forget, recover, scan, why, win
from core.model import BIN, LOST, OK, PARTIAL, STATES, UNSURE, unix
from ui.style import QSS

COLORS = {BIN: "#0b7a68", OK: "#0b7a68", UNSURE: "#a06a00", PARTIAL: "#a06a00", LOST: "#b23a28",
          "Recuperat": "#1d4f9c"}
TYPES = {
    "Documente": {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".odt", ".txt", ".rtf", ".epub", ".csv",
                  ".djvu", ".mobi"},
    "Imagini": {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".tif", ".tiff", ".psd", ".heic", ".svg"},
    "Video": {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm", ".m4v", ".mpg", ".ts"},
    "Audio": {".mp3", ".wav", ".flac", ".m4a", ".ogg", ".wma", ".aac"},
    "Arhive": {".zip", ".rar", ".7z", ".gz", ".tar", ".iso"},
}
AGES = {"Oricând": 0, "Ultimele 24 de ore": 1, "Ultimele 7 zile": 7, "Ultimele 30 de zile": 30, "Ultimul an": 365}


def human(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}".replace(".", ",")
        n /= 1024
    return f"{n:.1f} TB".replace(".", ",")


def when(filetime):
    t = unix(filetime)
    try:
        return datetime.fromtimestamp(t).strftime("%d.%m.%Y %H:%M") if t else ""
    except (ValueError, OSError, OverflowError):
        return ""


class Worker(QThread):
    progress = pyqtSignal(str, float)
    found = pyqtSignal(object)
    done = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, fn, parent):
        super().__init__(parent)
        self.fn, self._last = fn, 0

    def report(self, text, part=None):
        now = time.monotonic()
        if now - self._last > 0.08:
            self._last = now
            self.progress.emit(text, -1 if part is None else part)

    def run(self):
        try:
            self.done.emit(self.fn(self))
        except Exception as e:
            self.failed.emit(f"{type(e).__name__}: {e}")


class Table(QAbstractTableModel):
    HEADERS = ["Nume", "Folder", "Mărime", "Șters la", "Modificat la", "Stare", "Detalii"]
    KEYS = [lambda d: d.name.lower(), lambda d: d.folder.lower(), lambda d: d.size, lambda d: (d.deleted, d.lsn),
            lambda d: d.modified, lambda d: (STATES + ["Recuperat"]).index(d.state), lambda d: d.detail]

    def __init__(self):
        super().__init__()
        self.all, self.rows, self.order, self.test = [], [], (3, Qt.DescendingOrder), lambda d: True

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.HEADERS)

    def headerData(self, i, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            return self.HEADERS[i]

    def data(self, index, role=Qt.DisplayRole):
        d, c = self.rows[index.row()], index.column()
        if role in (Qt.DisplayRole, Qt.ToolTipRole):
            unknown = d.source == "jurnal"
            return [d.name, d.folder or d.drive + " (folder necunoscut)", "" if unknown else human(d.size),
                    when(d.deleted), when(d.modified), d.state, d.detail][c]
        if role == Qt.ForegroundRole and c == 5:
            return QColor(COLORS[d.state])
        if role == Qt.TextAlignmentRole and c == 2:
            return int(Qt.AlignRight | Qt.AlignVCenter)

    def sort(self, column, order=Qt.AscendingOrder):
        self.order = column, order
        self.refresh()

    def refresh(self):
        self.beginResetModel()
        column, order = self.order
        self.rows = sorted(filter(self.test, self.all), key=self.KEYS[column], reverse=order == Qt.DescendingOrder)
        self.endResetModel()


def label(text="", name=None, wrap=False):
    w = QLabel(text)
    if name:
        w.setObjectName(name)
    w.setWordWrap(wrap)
    return w


def button(text, slot, primary=False, tip=""):
    b = QPushButton(text)
    if primary:
        b.setObjectName("primary")
    b.setCursor(Qt.PointingHandCursor)
    b.setToolTip(tip)
    b.clicked.connect(lambda: slot())
    return b


class DriveCard(QFrame):
    clicked = pyqtSignal(object)

    def __init__(self, drive):
        super().__init__()
        self.drive = drive
        self.setObjectName("card")
        self.setProperty("drive", True)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Clic: caută fișierele șterse de pe acest disc")
        box = QVBoxLayout(self)
        box.setContentsMargins(14, 10, 14, 10)
        box.addWidget(label(f"{drive.letter} {drive.label}".strip(), "cardTitle"))
        self.space = label("", "muted")
        box.addWidget(self.space)
        self.kind = label("", "muted")
        box.addWidget(self.kind)
        self.show_kind()

    def show_kind(self):
        d = self.drive
        self.space.setText(f"{human(d.free)} liberi din {human(d.size)}")
        kind = "HDD" if d.hdd else "SSD" if d.hdd is False else "stick/USB" if d.removable else "USB"
        self.kind.setText(f"{d.fs} · {kind}" + (" cu TRIM" if d.trim else ""))

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.pos()):
            self.clicked.emit(self.drive)


class ProgressDialog(QDialog):
    """Fereastra de progres; la final arată rezultatul verificat al fiecărui fișier."""

    def __init__(self, parent, title):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(640)
        self.worker = None
        box = QVBoxLayout(self)
        self.step = label("Pregătesc…", wrap=True)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.text = QTextEdit()
        self.text.setReadOnly(True)
        self.text.hide()
        self.stop = button("Oprește", self._stop)
        self.open = button("Deschide folderul", self._open, True)
        self.open.hide()
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(self.open)
        row.addWidget(self.stop)
        for w in (self.step, self.bar, self.text):
            box.addWidget(w)
        box.addLayout(row)
        self.path = ""

    def update_step(self, text, part):
        self.step.setText(text)
        self.bar.setValue(int(part * 1000))

    def _stop(self):
        if self.worker and self.worker.isRunning():
            self.worker.requestInterruption()
            self.step.setText("Opresc…")
        else:
            self.accept()

    def _open(self):
        subprocess.Popen(["explorer", "/select,", self.path])

    def reject(self):
        self._stop()

    def finish(self, title, text, path=""):
        self.step.setText(title)
        self.bar.setValue(1000)
        self.text.setPlainText(text)
        self.text.show()
        self.resize(760, 420)
        self.path = path
        self.open.setVisible(bool(path))
        self.stop.setText("Închide")


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Recovery Files")
        self.resize(1280, 800)
        self.setStyleSheet(QSS)
        self.worker = self.current = self.dialog = None
        self.model = Table()
        page = QWidget()
        page.setObjectName("page")
        self.setCentralWidget(page)
        box = QVBoxLayout(page)
        box.setContentsMargins(24, 18, 24, 18)
        box.setSpacing(12)
        box.addWidget(label("Recuperare fișiere șterse", "title"))
        self.note = label("Apasă pe un disc ca să vezi ce a fost șters de pe el.", "muted", True)
        box.addWidget(self.note)

        cards = QHBoxLayout()
        self.cards = [DriveCard(d) for d in win.drives()]
        for c in self.cards:
            c.clicked.connect(self.scan)
            cards.addWidget(c)
        cards.addStretch()
        box.addLayout(cards)

        filters = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Caută după nume sau folder; mai multe cuvinte se pot combina")
        self.search.setClearButtonEnabled(True)
        self.timer = QTimer(self, singleShot=True, interval=250)
        self.timer.timeout.connect(self.apply_filters)
        self.search.textChanged.connect(lambda: self.timer.start())
        filters.addWidget(self.search, 1)
        self.drive_box = self._combo(filters, ["Toate discurile", *(c.drive.letter for c in self.cards)])
        self.type_box = self._combo(filters, ["Toate tipurile", *TYPES, "Altele"])
        self.age_box = self._combo(filters, list(AGES))
        self.age_box.setToolTip("După data ștergerii. Când nu se știe, fișierul apare doar la Oricând.")
        self.state_box = self._combo(filters, ["Toate stările", *STATES])
        self.hide_lost = QCheckBox("Ascunde ce e pierdut")
        self.hide_lost.setChecked(True)
        self.hide_lost.stateChanged.connect(lambda: self.apply_filters())
        filters.addWidget(self.hide_lost)
        box.addLayout(filters)

        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(30)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(3, Qt.DescendingOrder)
        for i, w in enumerate((290, 280, 90, 150, 150, 110, 300)):
            self.table.setColumnWidth(i, w)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.menu)
        self.table.doubleClicked.connect(lambda *_: self.recover())
        self.table.selectionModel().selectionChanged.connect(lambda *_: self.show_count())
        box.addWidget(self.table, 1)

        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.hide()
        box.addWidget(self.bar)
        chosen = QHBoxLayout()
        self.count = label("", "muted")
        self.all_button = button("Selectează tot", self.table.selectAll,
                                 tip="Alege toate rândurile afișate (Ctrl+A). Cu filtrele de sus restrângi lista.")
        self.delete_button = button("Șterge definitiv", self.delete_forever,
                                    tip="Din Coș: șterge de pe disc. Restul nu ocupă loc: dispar din listă.")
        QShortcut(QKeySequence(Qt.Key_Delete), self.table, self.delete_forever, context=Qt.WidgetShortcut)
        chosen.addWidget(self.count, 1)
        chosen.addWidget(self.all_button)
        chosen.addWidget(self.delete_button)
        box.addLayout(chosen)
        bottom = QHBoxLayout()
        bottom.addStretch()
        self.stop_button = button("Oprește", self.stop)
        self.stop_button.hide()
        self.why_button = button("De ce nu e în Coș?", self.explain, tip="Setările Coșului și jurnalul discului ales")
        self.deep_button = button("Căutare după conținut", self.deep,
                                  tip="Citește tot spațiul liber al discului ales; poate dura ore")
        self.empty_button = button("Golește Coșul", self.empty_bin,
                                   tip="Șterge definitiv ce e în Coșul discului ales și eliberează spațiul")
        self.save_button = button("Salvează în alt folder…", lambda: self.recover(True))
        self.main_button = button("Recuperează", self.recover, True,
                                  "Pune fișierul la loc, în folderul lui, fără spațiu în plus")
        for b in (self.stop_button, self.why_button, self.deep_button, self.empty_button, self.save_button, self.main_button):
            bottom.addWidget(b)
        box.addLayout(bottom)
        if not win.is_admin():
            self.note.setText("Aplicația nu are drepturi de administrator: se vede doar Coșul de reciclare. "
                              "Pornește-o din nou și acceptă întrebarea Windows.")
        self.show_count()
        unknown = [c.drive.letter for c in self.cards if c.drive.hdd is None and not c.drive.removable]
        self.kinds = Worker(lambda w: win.media_types(unknown), self)
        self.kinds.done.connect(self._kinds)
        self.kinds.start()

    def _combo(self, layout, values):
        c = QComboBox()
        c.addItems(values)
        c.currentIndexChanged.connect(lambda: self.apply_filters())
        layout.addWidget(c)
        return c

    def _kinds(self, found):
        for c in self.cards:
            if c.drive.hdd is None and c.drive.letter in found:
                c.drive.hdd = found[c.drive.letter]
                c.show_kind()

    # ------------------------------------------------------------ lucru în fundal

    def busy(self):
        return self.worker is not None

    def start(self, fn, done, on_progress=None, on_found=None):
        self.worker = Worker(fn, self)
        self.worker.progress.connect(on_progress or self._progress)
        if on_found:
            self.worker.found.connect(on_found)

        def end(call, value):
            self.worker.wait()
            self.worker = None
            self.bar.hide()
            self.stop_button.hide()
            call(value)
            self.show_count()
        self.worker.done.connect(lambda v: end(done, v))
        self.worker.failed.connect(lambda m: end(self._failed, m))
        self.bar.setVisible(on_progress is None)
        self.stop_button.setVisible(on_progress is None)
        self.worker.start()
        self.show_count()

    def _progress(self, text, part):
        self.count.setText(text)
        self.bar.setRange(0, 0 if part < 0 else 1000)
        if part >= 0:
            self.bar.setValue(int(part * 1000))

    def _failed(self, message):
        if self.dialog:
            self.dialog.finish("Nu a mers", message)
        else:
            QMessageBox.warning(self, "Nu a mers", message)

    def stop(self):
        if self.worker:
            self.worker.requestInterruption()

    def closeEvent(self, event):
        self.stop()
        for w in (self.worker, self.kinds):
            if w:
                w.wait()
        super().closeEvent(event)

    # ------------------------------------------------------------ scanare

    def scan(self, drive):
        if self.busy():
            return
        self.current = drive
        self.note.setText(f"Caut ce a fost șters de pe {drive.letter}")

        def done(result):
            items, notes = result
            self.model.all = [d for d in self.model.all if d.drive != drive.letter] + items
            good = sum(d.state in (BIN, OK) for d in items)
            unsure = sum(d.state == UNSURE for d in items)
            notes.insert(0, f"{drive.letter} {len(items)} fișiere șterse găsite: {good} recuperabile, {unsure} nesigure "
                            "(se verifică la recuperare).")
            self.note.setText(" ".join(notes))
            self.drive_box.setCurrentText(drive.letter)
            self.apply_filters()
        previous = [d for d in self.model.all if d.drive == drive.letter]
        self.start(lambda w: scan.scan_drive(drive, w.report, w.isInterruptionRequested, previous), done)

    def deep(self):
        drive = self.chosen_drive()
        if not drive or self.busy():
            return
        self.hide_lost.setChecked(True)
        known = [d for d in self.model.all if d.source != "semnatura"]
        self.model.all = [d for d in self.model.all if not (d.source == "semnatura" and d.drive == drive.letter)]
        before = len(self.model.all)
        self.note.setText(f"Caut după conținut în spațiul liber de pe {drive.letter} Lista se completează pe parcurs.")

        def done(_):
            self.apply_filters()
            self.note.setText(f"{drive.letter} {len(self.model.all) - before} fișiere găsite după conținut.")

        def add(d):
            self.model.all.append(d)
            if not self.timer.isActive():
                self.timer.start()
        self.start(lambda w: scan.deep_scan(drive, known, w.report, w.isInterruptionRequested, w.found.emit), done,
                   on_found=add)

    def chosen_drive(self):
        letter = self.drive_box.currentText()
        drive = next((c.drive for c in self.cards if c.drive.letter == letter), self.current)
        if not drive:
            self.note.setText("Alege întâi un disc din lista de lângă căutare.")
        return drive

    def explain(self):
        drive = self.chosen_drive()
        if not drive or self.busy():
            return

        def done(text):
            self.dialog = ProgressDialog(self, f"De ce nu e în Coș? {drive.letter}")
            self.dialog.finish("Ce spun setările și jurnalul discului", text)
            self.dialog.exec_()
            self.dialog = None
        self.start(lambda w: why.report(drive), done)

    def delete_forever(self):
        chosen = [d for d in self.selected() if d.state != "Recuperat"]
        if not chosen or self.busy():
            return
        binned = [d for d in chosen if d.state == BIN]
        traces = len(chosen) - len(binned)
        lines = []
        if binned:
            lines.append(f"Din Coș: {len(binned)} elemente, {human(sum(d.size for d in binned))}. "
                         "Se șterg de pe disc și nu se poate anula.")
        if traces:
            lines.append(f"Urme ale fișierelor deja șterse: {traces}. Nu ocupă loc; dispar din listă și nu mai apar "
                         "la scanare. Conținutul lor rămâne pe disc până când Windows scrie peste el.")
        box = QMessageBox(QMessageBox.Warning, "Șterge definitiv", f"Șterg definitiv {len(chosen)} rânduri alese?",
                          parent=self)
        box.setInformativeText("\n\n".join(lines))
        yes = box.addButton("Șterge", QMessageBox.AcceptRole)
        box.setDefaultButton(box.addButton("Renunță", QMessageBox.RejectRole))
        box.exec_()
        if box.clickedButton() is not yes:
            return

        def done(result):
            gone, failed = result
            ids = {id(d) for d in gone}
            self.model.all = [d for d in self.model.all if id(d) not in ids]
            self.apply_filters()
            self.refresh_space()
            freed = sum(d.size for d in gone if d.state == BIN)
            text = f"{len(gone)} rânduri șterse" + (f", {human(freed)} eliberați din Coș." if freed else ".")
            if failed:
                text += f" {len(failed)} nu s-au putut șterge: {failed[0][0].name} ({failed[0][1]})"
            self.note.setText(text)
        self.start(lambda w: forget.delete(chosen, w.report, w.isInterruptionRequested), done)

    def show_again(self):
        forget.show_again(self.current.letter)
        self.scan(self.current)

    def refresh_space(self):
        for c in self.cards:
            try:
                c.drive.free = shutil.disk_usage(c.drive.letter + "\\").free
            except OSError:
                continue
            c.show_kind()

    # ------------------------------------------------------------ golirea Coșului

    def empty_bin(self):
        drive = self.chosen_drive()
        if not drive or self.busy():
            return
        letter = drive.letter
        size, count = recycle.usage(letter)
        if not count:
            self.note.setText(f"Coșul de pe {letter} este deja gol.")
            return
        box = QMessageBox(QMessageBox.Warning, "Golește Coșul",
                          f"Golesc definitiv Coșul de pe {letter}?\n\n{count} elemente, {human(size)}", parent=self)
        box.setInformativeText("Nu se poate anula. " + (
            "Discul e un SSD: fișierele nu se vor mai putea recupera." if drive.trim else
            "După golire, recuperarea nu mai e garantată.") + " Celelalte discuri nu sunt atinse.")
        yes = box.addButton("Golește", QMessageBox.AcceptRole)
        box.setDefaultButton(box.addButton("Renunță", QMessageBox.RejectRole))
        box.exec_()
        if box.clickedButton() is not yes:
            return

        def work(w):
            w.report(f"Golesc Coșul de pe {letter}")
            return recycle.empty(letter)

        def done(left):
            self.model.all = [d for d in self.model.all
                              if d.drive != letter or d.state != BIN or os.path.lexists(d.path)]
            self.apply_filters()
            self.refresh_space()
            freed = human(max(0, size - left[0]))
            self.note.setText(f"Coșul de pe {letter} a fost golit: {freed} eliberați." if not left[1] else
                              f"Coșul de pe {letter}: {freed} eliberați, dar {left[1]} elemente nu s-au putut șterge.")
        self.start(work, done)

    # ------------------------------------------------------------ listă

    def apply_filters(self):
        words = self.search.text().lower().split()
        drive = self.drive_box.currentText() if self.drive_box.currentIndex() else None
        kind, state = self.type_box.currentText(), self.state_box.currentText()
        every = set().union(*TYPES.values())
        days, hide = AGES[self.age_box.currentText()], self.hide_lost.isChecked()
        since = time.time() - days * 86400

        def test(d):
            if drive and d.drive != drive:
                return False
            if self.state_box.currentIndex():
                if d.state != state:
                    return False
            elif hide and d.state == LOST:
                return False
            if kind in TYPES and d.ext not in TYPES[kind] or kind == "Altele" and d.ext in every:
                return False
            if days and (unix(d.deleted) or 0) < since:
                return False
            text = (d.folder + "\\" + d.name).lower()
            return all(w in text for w in words)
        self.model.test = test
        self.model.refresh()
        self.show_count()

    def selected(self):
        rows = set()
        for r in self.table.selectionModel().selection():  # pe intervale: rapid și la sute de mii de rânduri
            rows.update(range(r.top(), r.bottom() + 1))
        return [self.model.rows[i] for i in sorted(rows)]

    def show_count(self):
        chosen = self.selected()
        free = not self.busy()
        usable = any(d.state not in (LOST, "Recuperat") for d in chosen)
        self.main_button.setEnabled(free and usable)
        self.save_button.setEnabled(free and usable)
        self.deep_button.setEnabled(free and win.is_admin())
        self.why_button.setEnabled(free)
        self.all_button.setEnabled(free and bool(self.model.rows))
        self.delete_button.setEnabled(free and any(d.state != "Recuperat" for d in chosen))
        self.empty_button.setEnabled(free)
        if free:
            total = sum(d.size for d in chosen)
            self.count.setText(f"{len(self.model.rows)} fișiere afișate din {len(self.model.all)}"
                               + (f" · {len(chosen)} alese, {human(total)}" if chosen else ""))

    def menu(self, pos):
        m = QMenu(self)
        m.addAction("Recuperează la locul lui", self.recover).setEnabled(self.main_button.isEnabled())
        m.addAction("Salvează în alt folder…", lambda: self.recover(True)).setEnabled(self.save_button.isEnabled())
        m.addAction("Șterge definitiv", self.delete_forever).setEnabled(self.delete_button.isEnabled())
        m.addSeparator()
        m.addAction("Arată iar urmele scoase din listă", self.show_again).setEnabled(
            not self.busy() and self.current is not None)
        m.exec_(self.table.viewport().mapToGlobal(pos))

    # ------------------------------------------------------------ recuperare

    def recover(self, choose=False):
        chosen = [d for d in self.selected() if d.state not in (LOST, "Recuperat")]
        if not chosen or self.busy():
            return
        folder = None
        if choose:
            folder = QFileDialog.getExistingDirectory(self, "Unde salvez fișierele?")
            if not folder:
                return
        self.run_recover(chosen, folder)

    def run_recover(self, chosen, folder=None):
        trims = {c.drive.letter: c.drive.trim for c in self.cards}
        items = list(self.model.all)
        self.dialog = dialog = ProgressDialog(self, "Recuperare")

        def work(w):
            out = []
            for i, d in enumerate(chosen):
                if w.isInterruptionRequested():
                    break

                def step(text, part, i=i, d=d):
                    w.report(f"{i + 1} din {len(chosen)}: {d.name}\n{text}", (i + part) / len(chosen))
                out.append(recover.recover(d, items, folder, trims.get(d.drive), step, w.isInterruptionRequested))
            return out

        def done(results):
            self.results = results
            lines = []
            for r in results:
                if r.ok and not r.message.startswith("Parțial"):
                    r.entry.state, r.entry.detail = "Recuperat", r.path
                lines += [("✔ " if r.ok else "✘ ") + r.entry.name, "   " + r.message]
                lines += ["   " + r.path] if r.path else []
                lines += ["   SHA-256: " + r.sha] if r.sha else []
            good = [r for r in results if r.ok]
            title = f"{len(good)} din {len(chosen)} recuperate"
            dialog.finish(title, "\n".join(lines), good[0].path if good else "")
            self.model.refresh()
        self.start(work, done, dialog.update_step)
        dialog.worker = self.worker
        dialog.exec_()
        self.dialog = None
