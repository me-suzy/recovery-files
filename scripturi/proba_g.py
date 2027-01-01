"""Probă pe G: cu fișiere create de script: .\\elevat.ps1 scripturi\\proba_g.py
Le așază pe clustere care nu aparțin fișierelor tale șterse, le șterge, le recuperează din interfață, apoi le elimină."""
import ctypes
import hashlib
import os
import time

from interfata import App
from core import recover, win



class Op(ctypes.Structure):
    _fields_ = [("h", ctypes.c_void_p), ("f", ctypes.c_uint), ("a", ctypes.c_void_p), ("b", ctypes.c_void_p),
                ("fl", ctypes.c_ushort), ("x", ctypes.c_int), ("m", ctypes.c_void_p), ("t", ctypes.c_wchar_p)]


def trash_path(path):
    buf = ctypes.create_unicode_buffer(path + "\0")
    ctypes.windll.shell32.SHFileOperationW(ctypes.byref(Op(None, 3, ctypes.addressof(buf), None, 0x4454, 0, None, None)))


ROOT = "G:\\_proba_recovery"
app = App()
items = app.scan("G:")
os.mkdir(ROOT)
space, want = recover.Space("G:", items), {}


def make(name, size, piece):
    """Fișier de probă din bucăți de câte piece clustere, puse în locuri diferite."""
    target, digest, at = recover.Target(os.path.join(ROOT, name), size, 4096, space), hashlib.sha256(), 0
    total = -(-size // 4096)
    while at < total:
        lcn, n = space.take(min(piece, total - at))
        target.attach(at, lcn, n)
        if piece < 16384:
            space.take(64)  # o pauză, ca bucățile să nu fie lipite
        data = os.urandom(min(n * 4096, size - at * 4096))
        if not at:
            data = b"%PDF-1.7" + data[8:]
        target.file.seek(at * 4096)
        target.file.write(data)
        digest.update(data)
        at += n
    target.file.flush()
    print(name, "bucăți:", len(target.file.extents()))
    target.close()
    want[name] = digest.hexdigest()


t = time.time()
make("proba mare.pdf", 511_350_465, 16384)
make("proba fragmentată.pdf", 100_000_001, 1000)
with open(ROOT + "\\proba coș.pdf", "wb") as fh:
    fh.write(data := b"%PDF" + os.urandom(3 << 20))
want["proba coș.pdf"] = hashlib.sha256(data).hexdigest()
trash_path(ROOT + "\\proba coș.pdf")
for name in list(want)[:2]:
    os.remove(os.path.join(ROOT, name))
print(f"create și șterse în {time.time() - t:.0f} s; în folder: {os.listdir(ROOT)}", flush=True)
app.scan("G:")
free = next(d.free for d in win.drives() if d.letter == "G:")
results = app.recover("_proba_recovery", "proba_g")
after = next(d.free for d in win.drives() if d.letter == "G:")
print(f"spațiu liber înainte {free:,}, după {after:,}")
good = 0
for name, sha in want.items():
    path = os.path.join(ROOT, name)
    same = os.path.exists(path) and recover.hash_file(path) == sha
    good += same
    print("IDENTIC" if same else "DIFERIT", name)
if good == len(want):
    for name in want:
        os.remove(os.path.join(ROOT, name))
    os.rmdir(ROOT)
app.w.close()
raise SystemExit(good != len(want))
