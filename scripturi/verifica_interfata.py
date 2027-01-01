"""Trece prin interfață fără să recupereze nimic: scanare C: și F:, explicația pentru G:, căutare după conținut oprită."""
import time

from interfata import App
from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtTest import QTest

app = App()
w = app.w
for letter in ("F:", "C:"):
    if any(c.drive.letter == letter for c in w.cards):
        items = app.scan(letter)
        states = {}
        for d in items:
            states[d.source, d.state] = states.get((d.source, d.state), 0) + 1
        print("  ", states)
w.drive_box.setCurrentText("G:")
tick = QTimer()


def close():
    d = w.dialog
    if d and not w.busy():
        app.shot("explicatie", d)
        print(d.text.toPlainText())
        QTest.mouseClick(d.stop, Qt.LeftButton)


tick.timeout.connect(close)
tick.start(200)
QTest.mouseClick(w.why_button, Qt.LeftButton)
while w.busy() or w.dialog:
    QTest.qWait(50)
tick.stop()
t = time.time()
QTest.mouseClick(w.deep_button, Qt.LeftButton)
while w.busy() and time.time() - t < 15:
    QTest.qWait(50)
app.shot("cautare_continut")
QTest.mouseClick(w.stop_button, Qt.LeftButton)
app.wait()
found = [d for d in w.model.all if d.source == "semnatura"]
print(w.note.text(), [(d.name, d.size, d.state) for d in found[:8]], "oprit la", round(time.time() - t), "s")
w.close()
