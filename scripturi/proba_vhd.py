"""Probă completă pe un disc virtual temporar (NTFS + FAT32 + exFAT). Cere administrator:
    .\\elevat.ps1 scripturi\\proba_vhd.py
Nu atinge discurile tale; discul virtual e șters la final."""
import ctypes
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import content, recover, scan, win
from core.model import BIN, LOST, OK, PARTIAL, UNSURE

N, F, X = "R:", "S:", "T:"
VHD = os.path.join(tempfile.gettempdir(), "recovery_proba.vhd")
bad = []


def diskpart(text):
    path = os.path.join(tempfile.gettempdir(), "recovery_dp.txt")
    with open(path, "w") as fh:
        fh.write(text)
    r = subprocess.run(["diskpart", "/s", path], capture_output=True, text=True)
    os.remove(path)
    if r.returncode:
        raise SystemExit(r.stdout[-600:])


def check(name, ok, note=""):
    print("OK   " if ok else "PICAT", name, note)
    if not ok:
        bad.append(name)


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    return hashlib.sha256(data).hexdigest()


def sha(path):
    with open(path, "rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def look(letter):
    drive = next(d for d in win.drives() if d.letter == letter)
    items = scan.scan_drive(drive)[0]
    return {d.name: d for d in sorted(items, key=lambda d: d.lsn)}, items  # ultima ștergere a fiecărui nume


def ntfs_tests():
    for i in range(8):  # înregistrări MFT mici, eliberate mai târziu pentru fișierele ajutătoare
        write(N + f"\\loc{i}", b"")
    pdf = b"%PDF-1.4\n" + os.urandom(30 << 20)
    want = {"mare.pdf": write(N + "\\Acte\\mare.pdf", pdf), "mic.txt": write(N + "\\Acte\\mic.txt", b"salut"),
            "gol.txt": write(N + "\\Acte\\gol.txt", b"")}
    # fragmentat: două fișiere scrise pe rând, în bucăți
    a, b = os.urandom(12 << 20), os.urandom(12 << 20)
    with open(N + "\\Acte\\frag.bin", "wb", 0) as fa, open(N + "\\alt.bin", "wb", 0) as fb:
        for i in range(0, 12 << 20, 1 << 20):
            for fh, data in ((fa, a), (fb, b)):
                fh.write(data[i:i + (1 << 20)])
                fh.flush()
                os.fsync(fh.fileno())
    want["frag.bin"] = hashlib.sha256(a).hexdigest()
    text = b"linie repetata de text\r\n" * 60000
    write(N + "\\Acte\\comprimat.log", b"")
    subprocess.run(["compact", "/c", N + "\\Acte\\comprimat.log"], capture_output=True)
    want["comprimat.log"] = write(N + "\\Acte\\comprimat.log", text)
    write(N + "\\Acte\\cos.txt", b"c" * 9000)
    buf = ctypes.create_unicode_buffer(N + "\\Acte\\cos.txt\0")

    class Op(ctypes.Structure):
        _fields_ = [("h", ctypes.c_void_p), ("f", ctypes.c_uint), ("a", ctypes.c_void_p), ("b", ctypes.c_void_p),
                    ("fl", ctypes.c_ushort), ("x", ctypes.c_int), ("m", ctypes.c_void_p), ("t", ctypes.c_wchar_p)]
    ctypes.windll.shell32.SHFileOperationW(ctypes.byref(Op(None, 3, ctypes.addressof(buf), None, 0x454, 0, None, None)))
    with win.Handle(N + "\\Acte\\frag.bin", win.READ) as h:
        print("bucăți în frag.bin:", len(h.extents()))
    for name in want:
        os.remove(N + "\\Acte\\" + name)
    os.rmdir(N + "\\Acte")
    found, items = look(N)
    print({k: (v.state, v.folder, v.detail) for k, v in found.items()})
    check("toate găsite", set(want) | {"cos.txt"} <= set(found))
    check("folder refăcut din MFT", all(found[n].folder == N + "\\Acte" for n in want))
    check("cu dată din jurnal sau fără jurnal", True, str(bool(found["mare.pdf"].deleted)))
    check("în Coș", found["cos.txt"].state == BIN)
    read = content.volume(N)
    for name in ("mare.pdf", "frag.bin", "comprimat.log", "mic.txt", "gol.txt", "cos.txt"):
        r = recover.recover(found[name], items, trim=False, read=read)
        good = r.ok and (name == "cos.txt" or sha(r.path) == want[name])
        check("recuperat " + name, good, f"{r.message} {r.path}")
        if name in ("mare.pdf", "frag.bin"):
            check("  pe loc", r.in_place)
            with win.Handle(r.path, win.READ) as h:
                runs = [(l, n) for _, l, n in h.extents()]
            check("  exact pe clusterele vechi", sum(n for _, n in runs) == sum(n for _, n in found[name].runs)
                  and runs[0][0] == found[name].runs[0][0])

    # înregistrarea MFT refolosită: la rescanare rămâne ce se știa
    lone = write(N + "\\singur.bin", os.urandom(3 << 20))
    os.remove(N + "\\singur.bin")
    found, items = look(N)
    write(N + "\\nou.txt", b"n" * 100)
    with_notes, scan.TRACES = scan.TRACES, out + "\\altundeva"
    fresh, _ = look(N)
    check("urma din MFT a dispărut", fresh.get("singur.bin") is None or fresh["singur.bin"].state == LOST)
    scan.TRACES = with_notes
    kept, items2 = look(N)
    r = recover.recover(kept["singur.bin"], items2, read=read)
    check("recuperat după ce urma a dispărut", r.ok and sha(r.path) == lone, r.message)

    # regula pentru SSD: prin memorie, nu pe loc
    ssd = write(N + "\\ssd.bin", os.urandom(3 << 20))
    os.remove(N + "\\ssd.bin")
    found, items = look(N)
    r = recover.recover(found["ssd.bin"], items, trim=True, read=read)
    check("varianta pentru SSD", r.ok and not r.in_place and sha(r.path) == ssd, r.message)

    # parțial: peste jumătatea fișierului șters e așezat altul
    for n in ("mare.pdf", "frag.bin"):
        os.remove(N + "\\Acte\\" + n)
    os.remove(N + "\\alt.bin")
    for i in range(8):
        os.remove(N + f"\\loc{i}")
    found, items = look(N)
    d = found["mare.pdf"]
    lcn = d.runs[0][0]
    space = recover.Space(N, items)
    over = recover.Target(N + "\\peste.bin", 1 << 20, 4096, space)
    over.attach(0, lcn + 1000, 256)
    over.file.seek(0)
    over.file.write(b"Z" * (1 << 20))
    over.finish(d)
    found, items = look(N)
    d = found["mare.pdf"]
    check("stare parțială", d.state == PARTIAL, d.detail)
    r = recover.recover(d, items, read=read)
    expect = bytearray(pdf)
    expect[1000 * 4096:1256 * 4096] = bytes(1 << 20)
    check("parțial salvat, cu zerouri în lipsă", r.ok and sha(r.path) == hashlib.sha256(expect).hexdigest(), r.message)
    with win.Handle(r.path, win.READ) as h:
        new = [(l, l + n) for _, l, n in h.extents()]
    old = [(l, l + n) for x in (d, found["frag.bin"]) for l, n in x.runs]
    check("copia nu a atins fișierele șterse", not any(a < q and p < b for a, b in new for p, q in old))
    r = recover.recover(found["frag.bin"], items, read=read)
    check("vecinul încă recuperabil", r.ok and sha(r.path) == want["frag.bin"], r.message)

    # disc aproape plin: fișierul nu are loc de o copie, dar se reface pe loc
    os.remove(r.path)
    found, items = look(N)
    d = found["frag.bin"]
    space = recover.Space(N, [d])
    left = sum(8 - b.bit_count() for b in space.bits)
    fill = recover.Target(N + "\\umplutura.bin", (left - 1500) * 4096, 4096, space)
    at = 0
    while at < left - 1500:
        try:
            l, n = space.take(min(8192, left - 1500 - at))
            fill.attach(at, l, n)
        except recover.Refused:
            break  # mai rămân doar firimituri
        at += n
    fill.finish(d)
    free = next(x.free for x in win.drives() if x.letter == N)
    r = recover.recover(d, items, read=read)
    after = next(x.free for x in win.drives() if x.letter == N)
    check("spațiul liber nu ajungea pentru o copie", free < 2 * d.size, f"{free >> 20} MB")
    check("recuperat cu discul aproape plin", r.ok and r.in_place and sha(r.path) == want["frag.bin"],
          f"{r.message}; liber {free >> 20} MB, după {after >> 20} MB, fișier {d.size >> 20} MB")
    read.close()


def fat_tests(letter, root):
    data = b"\x89PNG" + os.urandom(3 << 20)
    want = write(letter + "\\Poze\\vară lungă.png", data)
    win.flush_volume(letter)
    os.remove(letter + "\\Poze\\vară lungă.png")
    found, items = look(letter)
    d = found.get("vară lungă.png")
    check(f"{letter} găsit", bool(d) and d.state in (OK, PARTIAL), d and f"{d.state} {d.detail} {d.folder}" or str(found))
    r = recover.recover(d, items)
    check(f"{letter} refuză salvarea pe el însuși", not r.ok, r.message)
    r = recover.recover(d, items, root)
    check(f"{letter} recuperat pe alt disc", r.ok and sha(r.path) == want, r.message)


if any(os.path.exists(d + "\\") for d in (N, F, X)) or os.path.exists(VHD):
    raise SystemExit("Literele R:, S:, T: trebuie să fie libere")
diskpart(f"""create vdisk file="{VHD}" maximum=420 type=fixed
select vdisk file="{VHD}"
attach vdisk
create partition primary size=200
format fs=ntfs quick label=PROBA
assign letter=R
create partition primary size=100
format fs=fat32 quick
assign letter=S
create partition primary
format fs=exfat quick
assign letter=T
""")
try:
    time.sleep(2)
    subprocess.run(["fsutil", "usn", "createjournal", "m=1048576", "a=262144", N], capture_output=True)
    out = tempfile.mkdtemp(prefix="recovery_")
    scan.TRACES = out + "\\urme"
    for run in (ntfs_tests, lambda: fat_tests(F, out), lambda: fat_tests(X, out)):
        try:
            run()
        except Exception:
            import traceback
            traceback.print_exc(file=sys.stdout)
            bad.append("excepție")
    shutil.rmtree(out)
finally:
    diskpart(f'select vdisk file="{VHD}"\ndetach vdisk\n')
    os.remove(VHD)
print("TOATE AU TRECUT" if not bad else f"PICATE: {bad}")
sys.exit(bool(bad))
