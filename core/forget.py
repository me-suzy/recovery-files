"""Ștergerea definitivă a rândurilor alese: din Coș de pe disc, iar urmele din lista aplicației."""
import ctypes
import json
import os
import re
import shutil
import stat

from core import scan, win
from core.model import BIN

IN_BIN = re.compile(r"[A-Z]:\\\$Recycle\.Bin\\S-[\d-]+\\\$R[^\\]+", re.I)


def _path(letter):
    serial = ctypes.c_ulong()
    if not win.k32.GetVolumeInformationW(letter + "\\", None, 0, ctypes.byref(serial), None, None, None, 0):
        return None
    return os.path.join(scan.TRACES, f"ascunse_{serial.value:08x}.json")


def key(d):
    """Recunoaște aceeași ștergere la o scanare viitoare; o ștergere nouă are altă cheie."""
    if d.frn >= 0:
        return f"{d.frn:x}"  # cuprinde și secvența, deci un fișier nou are alt număr
    return "|".join((d.folder[2:], d.name, str(d.size), str(d.modified), str(d.deleted)))


def hidden(letter):
    path = _path(letter)
    try:
        with open(path, encoding="utf-8") as fh:
            return set(json.load(fh))
    except (OSError, ValueError, TypeError):
        return set()


def hide(letter, keys):
    """Scoate urmele din listă și la scanările viitoare. Pe disc nu schimbă nimic."""
    path = _path(letter)
    if not path:
        raise OSError(f"{letter} nu răspunde")
    os.makedirs(scan.TRACES, exist_ok=True)
    with open(path + ".nou", "w", encoding="ascii") as fh:
        json.dump(sorted(hidden(letter) | set(keys)), fh)
    os.replace(path + ".nou", path)


def show_again(letter):
    path = _path(letter)
    if path and os.path.exists(path):
        os.remove(path)


def _numbers(path):
    """Numerele MFT ale unui element din Coș și ale conținutului său, ca urmele lor să nu reapară în listă."""
    out, stack = set(), [win.long_path(path)]
    while stack:
        p = stack.pop()
        try:
            out.add(f"{os.lstat(p).st_ino & (1 << 64) - 1:x}")
            if os.path.isdir(p) and not os.path.islink(p) and not os.path.isjunction(p):
                stack += [e.path for e in os.scandir(p)]
        except OSError:
            continue
    return out


def _writable(call, path, error):
    if not isinstance(error, PermissionError):
        raise error
    os.chmod(path, stat.S_IWRITE)
    call(path)


def delete_from_bin(d):
    """Șterge de pe disc un element din Coș, împreună cu fișa lui $I."""
    if d.state != BIN or not IN_BIN.fullmatch(d.path):
        raise ValueError("Nu este un element din Coș")
    path = win.long_path(d.path)
    if os.path.isdir(path) and not os.path.islink(path) and not os.path.isjunction(path):
        shutil.rmtree(path, onexc=_writable)
    elif os.path.isjunction(path) or os.path.isdir(path):
        os.rmdir(path)  # doar legătura, nu și ce se află la capătul ei
    elif os.path.lexists(path):
        try:
            os.remove(path)
        except PermissionError as e:
            _writable(os.remove, path, e)
    folder, name = os.path.split(d.path)
    try:
        os.remove(os.path.join(folder, "$I" + name[2:]))
    except FileNotFoundError:
        pass


def delete(items, progress=lambda text, part: None, cancelled=lambda: False):
    """Întoarce (rânduri rezolvate, [(rând, eroare)])."""
    done, failed, keys = [], [], {}
    binned = [d for d in items if d.state == BIN]
    for i, d in enumerate(binned):
        if cancelled():
            break
        progress(f"Șterg din Coș: {d.name}", i / len(binned))
        try:
            old = _numbers(d.path)
            delete_from_bin(d)
            done.append(d)
            keys.setdefault(d.drive, set()).update(old)
        except (OSError, ValueError) as e:
            failed.append((d, str(e)))
    traces = {}
    for d in items if not cancelled() else ():
        if d.state != BIN:
            traces.setdefault(d.drive, []).append(d)
    for letter in {*traces, *keys}:
        group = traces.get(letter, [])
        try:
            hide(letter, keys.get(letter, set()) | {key(d) for d in group})
            done += group
        except OSError as e:
            failed += [(d, str(e)) for d in group]
    return done, failed
