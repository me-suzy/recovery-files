"""Conținutul unui fișier șters, citit pe bucăți direct de pe disc, și verificarea începutului."""
import ctypes
import os
import threading

CHUNK = 4 << 20

MAGIC = {
    ".pdf": [(0, b"%PDF")], ".png": [(0, b"\x89PNG")], ".gif": [(0, b"GIF8")], ".bmp": [(0, b"BM")],
    ".rar": [(0, b"Rar!")], ".7z": [(0, b"7z\xbc\xaf")], ".psd": [(0, b"8BPS")], ".flac": [(0, b"fLaC")],
    ".exe": [(0, b"MZ")], ".dll": [(0, b"MZ")], ".gz": [(0, b"\x1f\x8b")], ".ogg": [(0, b"OggS")],
    ".rtf": [(0, b"{\\rt")], ".mkv": [(0, b"\x1aE\xdf\xa3")], ".webm": [(0, b"\x1aE\xdf\xa3")],
}
MAGIC.update(dict.fromkeys((".jpg", ".jpeg"), [(0, b"\xff\xd8\xff")]))
MAGIC.update(dict.fromkeys((".zip", ".docx", ".xlsx", ".pptx", ".epub", ".odt", ".apk", ".jar"), [(0, b"PK")]))
MAGIC.update(dict.fromkeys((".doc", ".xls", ".ppt", ".msi"), [(0, b"\xd0\xcf\x11\xe0")]))
MAGIC.update(dict.fromkeys((".mp4", ".m4a", ".mov", ".m4v"),
                           [(4, b"ftyp"), (4, b"moov"), (4, b"mdat"), (4, b"wide"), (4, b"free")]))
MAGIC.update(dict.fromkeys((".avi", ".wav", ".webp"), [(0, b"RIFF")]))
MAGIC.update(dict.fromkeys((".tif", ".tiff"), [(0, b"II*\0"), (0, b"MM\0*")]))


class Raw:
    """Citire aliniată de pe volum (sau dintr-o imagine de disc)."""

    def __init__(self, path):
        self.fh = open(path, "rb", buffering=0)
        self.lock = threading.Lock()
        self.bad = 0  # octeți care nu s-au putut citi

    def __call__(self, pos, count):
        first = pos & ~4095
        need = (pos + count + 4095 & ~4095) - first
        with self.lock:
            out = self._read(first, need)
        return out[pos - first:pos - first + count]

    def _read(self, pos, count):
        parts = []
        try:
            self.fh.seek(pos)
            while count:
                data = self.fh.read(min(count, CHUNK))
                if not data:
                    break
                parts.append(data)
                pos, count = pos + len(data), count - len(data)
        except OSError:
            if count <= 4096:  # sector stricat: zerouri, numărate
                self.bad += count
                return b"".join(parts) + bytes(count)
            half = (count // 2 + 4095) & ~4095
            parts += [self._read(pos, half), self._read(pos + half, count - half)]
        return b"".join(parts)

    def close(self):
        self.fh.close()


def volume(drive):
    return Raw("\\\\.\\" + drive[:2])


def _decompress(data, size):
    out, got = ctypes.create_string_buffer(size), ctypes.c_ulong()
    status = ctypes.windll.ntdll.RtlDecompressBuffer(2, out, size, data, len(data), ctypes.byref(got))
    if status:
        raise OSError("Date comprimate NTFS deteriorate")
    return out.raw[:got.value].ljust(size, b"\0")


def _units(entry, read):
    """Fișier comprimat NTFS, câte o unitate odată."""
    flat = [(l, n) for l, n in entry.runs]
    size, i, used = entry.unit * entry.cluster, 0, 0
    while i < len(flat):
        need, parts, holes = entry.unit, [], 0
        while need and i < len(flat):
            lcn, count = flat[i]
            take = min(need, count - used)
            if lcn is None:
                holes += take
            else:
                parts.append(read((lcn + used) * entry.cluster, take * entry.cluster))
            need, used = need - take, used + take
            if used == count:
                i, used = i + 1, 0
        data = b"".join(parts)
        yield bytes(size) if not data else _decompress(data, size) if holes else data


def _plain(entry, read):
    for lcn, count in entry.runs:
        left, pos = count * entry.cluster, None if lcn is None else entry.base + lcn * entry.cluster
        while left:
            n = min(left, CHUNK)
            yield bytes(n) if pos is None else read(pos, n)
            left -= n
            pos = None if pos is None else pos + n


def stream(entry, read, lost=(), limit=None):
    """Bucăți din fișier, în ordine, exact cât mărimea lui. Zonele din lost ies ca zerouri."""
    size = entry.size if limit is None else min(limit, entry.size)
    if entry.resident is not None:
        yield entry.resident[:size]
        return
    valid = size if entry.valid < 0 else min(entry.valid, size)
    pos = 0
    holes = [(v * entry.cluster, (v + n) * entry.cluster) for v, n in lost]
    for data in (_units if entry.unit else _plain)(entry, read):
        if pos >= size:
            return
        data = data[:size - pos]
        if pos + len(data) > valid:
            keep = max(0, valid - pos)
            data = data[:keep] + bytes(len(data) - keep)
        for a, b in holes:
            if a < pos + len(data) and b > pos:
                a, b = max(a - pos, 0), min(b - pos, len(data))
                data = data[:a] + bytes(b - a) + data[b:]
        yield data
        pos += len(data)
    while pos < size:
        n = min(CHUNK, size - pos)
        yield bytes(n)
        pos += n


def head(entry, read):
    if entry.path and entry.source != "semnatura":
        with open(entry.path, "rb") as fh:
            return fh.read(4096)
    return b"".join(stream(entry, read, limit=4096))


def check_head(entry, data):
    """None: nu se poate spune; True/False: începutul se potrivește sau nu cu tipul fișierului."""
    if len(data) >= 512 and not any(data):
        return False
    known = MAGIC.get(os.path.splitext(entry.name)[1].lower())
    if not known or not data:
        return None
    if entry.name.lower().endswith(".pdf"):
        return b"%PDF" in data[:1024]
    return any(data[o:o + len(m)] == m for o, m in known)
