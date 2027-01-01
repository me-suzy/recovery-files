"""Coșul de reciclare: fișierele $I (nume, mărime, dată) și $R (conținutul)."""
import ctypes
import os
import re
import struct
import winreg

from core.model import BIN, Deleted


def parse_info(data):
    """(cale inițială, mărime, FILETIME ștergere) dintr-un fișier $I sau None."""
    if len(data) < 28:
        return None
    version, size, when = struct.unpack_from("<qqq", data)
    if version == 1:
        raw = data[24:24 + 520]
    elif version == 2:
        raw = data[28:28 + 2 * struct.unpack_from("<I", data, 24)[0]]
    else:
        return None
    path = raw.decode("utf-16-le", "replace").split("\0")[0]
    return (path, size, when) if path[1:3] == ":\\" else None


def listing(drive):
    out = []
    try:
        users = [e.path for e in os.scandir(drive + "\\$Recycle.Bin") if e.is_dir()]
    except OSError:
        return out
    for user in users:
        try:
            names = os.listdir(user)
        except OSError:
            continue
        for name in names:
            if not name.upper().startswith("$I"):
                continue
            data_path = os.path.join(user, "$R" + name[2:])
            try:
                with open(os.path.join(user, name), "rb") as fh:
                    info = parse_info(fh.read(70000))
            except OSError:
                continue
            if not info or not os.path.lexists(data_path):
                continue
            path, size, when = info
            st = os.stat(data_path)
            if not os.path.isdir(data_path):
                size = st.st_size  # în $I mărimea e uneori 0
            out.append(Deleted(drive, os.path.basename(path), os.path.dirname(path), size, "cos", deleted=when,
                               modified=int(st.st_mtime * 1e7) + 116444736000000000, state=BIN, path=data_path,
                               is_dir=os.path.isdir(data_path),
                               detail="Folder întreg în Coș" if os.path.isdir(data_path) else "Întreg în Coș"))
    return out


def rename_emptied(items):
    """Fișierele golite din Coș se numesc $Rxxxx; numele adevărat e în perechea $I, ștearsă și ea."""
    info = {}
    for d in items:
        if d.name.upper().startswith("$I") and d.resident and "$recycle.bin" in d.folder.lower():
            found = parse_info(d.resident)
            if found:
                info.setdefault((d.folder.lower(), d.name.upper()[2:]), (d.lsn, found))
    out = []
    for d in items:
        low = d.folder.lower()
        if "$recycle.bin" not in low:
            out.append(d)
            continue
        if d.name.upper().startswith("$I"):
            continue
        parts = d.folder.split("\\")
        if d.name.upper().startswith("$R") and len(parts) == 3:
            hit = info.get((low, d.name.upper()[2:]))
            if hit:
                path, _, when = hit[1]
                d.folder, d.name, d.deleted = os.path.dirname(path), os.path.basename(path), when
        elif len(parts) > 3 and parts[3].upper().startswith("$R"):
            hit = info.get(("\\".join(parts[:3]).lower(), parts[3].upper()[2:]))
            if hit:
                d.folder, d.deleted = "\\".join([hit[1][0], *parts[4:]]), hit[1][2]
        out.append(d)
    return out


class _Info(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_ulong), ("size", ctypes.c_longlong), ("count", ctypes.c_longlong)]


def _root(drive):
    if not re.fullmatch(r"[A-Za-z]:", drive):  # o cale goală ar însemna Coșul de pe toate discurile
        raise ValueError(f"Disc nevalid: {drive!r}")
    return drive + "\\"


def usage(drive):
    """(octeți, elemente) din Coșul tău de pe un singur disc."""
    info = _Info(cbSize=ctypes.sizeof(_Info))
    if ctypes.windll.shell32.SHQueryRecycleBinW(_root(drive), ctypes.byref(info)):
        return 0, 0
    return info.size, info.count


def empty(drive):
    """Golește definitiv Coșul unui disc. Cere acordul înainte: Windows nu mai întreabă. Întoarce ce a rămas."""
    ctypes.windll.shell32.SHEmptyRecycleBinW(None, _root(drive), 1 | 2 | 4)
    return usage(drive)


def settings(guid):
    """(limita în MB, șterge direct) pentru un volum sau None dacă Windows nu are setare pentru el."""
    key = r"Software\Microsoft\Windows\CurrentVersion\Explorer\BitBucket\Volume\{%s}" % guid
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            return winreg.QueryValueEx(k, "MaxCapacity")[0], bool(winreg.QueryValueEx(k, "NukeOnDelete")[0])
    except OSError:
        return None
