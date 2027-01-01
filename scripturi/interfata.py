"""Conduce fereastra adevărată a aplicației prin clicuri, pentru probe."""
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
from PyQt5.QtCore import QItemSelectionModel, Qt, QTimer
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication

from ui.window import MainWindow

SHOTS = os.path.join(ROOT, "scripturi", "capturi")


class App:
    def __init__(self):
        self.app = QApplication(sys.argv)
        self.w = MainWindow()
        self.w.show()
        self.app.processEvents()

    def wait(self):
        while self.w.busy():
            self.app.processEvents()
            time.sleep(0.01)
        self.app.processEvents()

    def shot(self, name, widget=None):
        self.app.processEvents()
        (widget or self.w).grab().save(os.path.join(SHOTS, name + ".png"))

    def scan(self, letter):
        t = time.time()
        card = next(c for c in self.w.cards if c.drive.letter == letter)
        QTest.mouseClick(card, Qt.LeftButton)
        self.wait()
        print(f"scanare {letter} {time.time() - t:.0f} s: {self.w.note.text()}", flush=True)
        return [d for d in self.w.model.all if d.drive == letter]

    def recover(self, text, shot):
        """Scrie în căutare, alege toate rândurile și apasă Recuperează."""
        self.w.search.setText(text)
        QTest.qWait(400)
        for r, d in enumerate(self.w.model.rows):
            print("  în listă:", d.name, d.size, d.state, "|", d.detail, "|", d.folder)
            self.w.table.selectionModel().select(self.w.model.index(r, 0),
                                                 QItemSelectionModel.Select | QItemSelectionModel.Rows)
        self.shot(shot + "_lista")
        tick = QTimer()

        def close():
            d = self.w.dialog
            if d and not self.w.busy() and d.stop.text() == "Închide":
                self.shot(shot + "_rezultat", d)
                QTest.mouseClick(d.stop, Qt.LeftButton)
        tick.timeout.connect(close)
        tick.start(200)
        self.w.results = []
        t = time.time()
        QTest.mouseClick(self.w.main_button, Qt.LeftButton)
        tick.stop()
        print(f"recuperare {time.time() - t:.0f} s")
        for r in self.w.results:
            print("  ", "OK" if r.ok else "EȘEC", r.message, r.path, r.sha)
        return self.w.results
