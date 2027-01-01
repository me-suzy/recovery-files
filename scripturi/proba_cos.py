"""Butonul „Golește Coșul”, probat pe un disc virtual temporar R:. Verifică și că celelalte Coșuri rămân la fel."""
import ctypes
import os
import shutil
import subprocess
import tempfile
import time

from interfata import App
from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QMessageBox

from core import bin as recycle
from core import scan, win

VHD = os.path.join(tempfile.gettempdir(), "recovery_cos.vhd")
bad = 0
scan.TRACES = tempfile.mkdtemp(prefix="recovery_urme_")


def diskpart(text):
    r = subprocess.run(["diskpart"], input=text + "\nexit\n", capture_output=True, text=True)
    if r.returncode:
        raise SystemExit(r.stdout[-500:])


class Op(ctypes.Structure):
    _fields_ = [("h", ctypes.c_void_p), ("f", ctypes.c_uint), ("a", ctypes.c_void_p), ("b", ctypes.c_void_p),
                ("fl", ctypes.c_ushort), ("x", ctypes.c_int), ("m", ctypes.c_void_p), ("t", ctypes.c_wchar_p)]


def trash(path):
    buf = ctypes.create_unicode_buffer(path + "\0")
    ctypes.windll.shell32.SHFileOperationW(ctypes.byref(Op(None, 3, ctypes.addressof(buf), None, 0x4454, 0, None, None)))


def check(name, ok, note=""):
    global bad
    bad += not ok
    print("OK   " if ok else "PICAT", name, note, flush=True)


def press(app, answer, target=None, shot="golire_cos"):
    """Apasă butonul și răspunde la întrebare."""
    seen = []

    def reply():
        box = app.app.activeModalWidget()
        if isinstance(box, QMessageBox):
            seen.append(box.text() + " " + box.informativeText())
            app.shot(shot, box)
            QTest.mouseClick(next(b for b in box.buttons() if b.text() == answer), Qt.LeftButton)
    timer = QTimer()
    timer.timeout.connect(reply)
    timer.start(200)
    QTest.mouseClick(target or app.w.empty_button, Qt.LeftButton)
    timer.stop()
    app.wait()
    return seen


if os.path.exists("R:\\") or os.path.exists(VHD):
    raise SystemExit("Litera R: trebuie să fie liberă")
diskpart(f'create vdisk file="{VHD}" maximum=100 type=fixed\nselect vdisk file="{VHD}"\nattach vdisk\n'
         "create partition primary\nformat fs=ntfs quick label=PROBA\nassign letter=R")
try:
    time.sleep(2)
    for n in ("unu.txt", "doi.txt"):
        with open("R:\\" + n, "wb") as fh:
            fh.write(b"x" * 1_000_000)
        trash("R:\\" + n)
    with open("R:\\viu.txt", "w") as fh:
        fh.write("ramane")
    others = [d.letter for d in win.drives() if d.letter != "R:"]
    before = {x: recycle.usage(x) for x in others}
    check("două fișiere în Coș", recycle.usage("R:")[1] == 2, recycle.usage("R:"))
    app = App()
    app.scan("R:")
    card = next(c for c in app.w.cards if c.drive.letter == "R:")
    free = card.drive.free
    seen = press(app, "Renunță")
    check("Renunță nu șterge nimic", len(seen) == 1 and recycle.usage("R:")[1] == 2, seen)
    press(app, "Golește")
    check("Coșul e gol", recycle.usage("R:") == (0, 0), app.w.note.text())
    check("spațiul de pe card s-a actualizat", card.drive.free - free > 1_500_000, card.space.text())
    check("rândurile au dispărut din listă", not any(d.drive == "R:" and d.state == "În Coș" for d in app.w.model.all))
    check("fișierul viu e neatins", os.path.exists("R:\\viu.txt"))
    check("celelalte Coșuri neschimbate", before == {x: recycle.usage(x) for x in others}, before)
    check("Coș gol: nu mai întreabă", press(app, "Golește") == [], app.w.note.text())

    # Selectează tot + Șterge definitiv: trei elemente în Coș (unul folder, unul doar-citire) și o urmă
    os.makedirs("R:\\dosar\\sub")
    for n in ("dosar\\sub\\a.txt", "ro.txt", "urma.txt", "pastrat.txt"):
        with open("R:\\" + n, "wb") as fh:
            fh.write(b"y" * 500_000)
    os.chmod("R:\\ro.txt", 0o444)
    os.chmod("R:\\dosar\\sub\\a.txt", 0o444)
    for n in ("dosar", "ro.txt", "pastrat.txt"):
        trash("R:\\" + n)
    os.remove("R:\\urma.txt")
    app.scan("R:")
    w = app.w
    names = lambda: {d.name for d in w.model.all if d.drive == "R:"}
    check("toate în listă", {"dosar", "ro.txt", "pastrat.txt", "urma.txt"} <= names(), names())
    w.hide_lost.setChecked(False)
    w.search.setText("ro.txt")
    QTest.qWait(400)
    QTest.mouseClick(w.all_button, Qt.LeftButton)
    check("Selectează tot respectă filtrul", {d.name for d in w.selected()} == {"ro.txt"}, w.count.text())
    press(app, "Renunță", w.delete_button)
    check("Renunță nu șterge", recycle.usage("R:")[1] == 3)
    press(app, "Șterge", w.delete_button)
    check("doar cel ales a dispărut", recycle.usage("R:")[1] == 2 and "pastrat.txt" in names(), w.note.text())
    w.search.clear()
    QTest.qWait(400)
    QTest.mouseClick(w.all_button, Qt.LeftButton)
    app.shot("selectie_toata")
    print(press(app, "Șterge", w.delete_button, "stergere_definitiva"))
    check("lista e goală", not w.model.rows, w.note.text())
    check("Coșul e gol după ștergere", recycle.usage("R:")[1] == 0)
    app.scan("R:")
    check("urma nu mai apare la scanare", "urma.txt" not in names(), names())
    check("nici ce s-a șters din Coș", not {"ro.txt", "a.txt", "pastrat.txt", "dosar"} & names(), names())
    with open("R:\\urma.txt", "wb") as fh:
        fh.write(b"z" * 500_000)
    os.remove("R:\\urma.txt")
    app.scan("R:")
    check("o ștergere nouă apare", "urma.txt" in names())
    w.show_again()
    app.wait()
    check("urmele se pot aduce înapoi", len([d for d in w.model.all if d.drive == "R:"]) > 1, names())
    check("fișierul viu e tot neatins", os.path.exists("R:\\viu.txt"))
    check("celelalte Coșuri tot neschimbate", before == {x: recycle.usage(x) for x in others})

    from core.model import Deleted
    w.model.all = [Deleted("G:", f"f{i}", "G:\\x", i, "mft", [(i, 1)], lsn=i) for i in range(120_000)]
    w.drive_box.setCurrentIndex(0)
    w.apply_filters()
    t = time.time()
    QTest.mouseClick(w.all_button, Qt.LeftButton)
    app.app.processEvents()
    check("120.000 de rânduri alese repede", len(w.selected()) == 120_000 and time.time() - t < 1.5, f"{time.time() - t:.1f} s")
    app.w.close()
finally:
    diskpart(f'select vdisk file="{VHD}"\ndetach vdisk')
    os.remove(VHD)
    shutil.rmtree(scan.TRACES, ignore_errors=True)
print("TOATE AU TRECUT" if not bad else "PICATE")
raise SystemExit(bool(bad))
