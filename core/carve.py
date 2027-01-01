"""Căutarea după semnătură în spațiul liber, pentru fișiere fără înregistrare MFT.

Numele și folderul nu se mai știu, iar fișierul e presupus dintr-o singură bucată."""
import re
import struct

from core.model import OK, UNSURE, Deleted

STEP = 4 << 20
MAX = 8 << 30
STARTS = {b"%PDF": "pdf", b"\x89PNG": "png", b"PK\x03\x04": "zip", b"RIFF": "riff", b"7z\xbc\xaf": "7z",
          b"\xff\xd8\xff\xe0": "jpg", b"\xff\xd8\xff\xe1": "jpg", b"\xff\xd8\xff\xdb": "jpg", b"\xff\xd8\xff\xee": "jpg"}


class Window:
    """O zonă liberă continuă, citită de la începutul fișierului găsit."""

    def __init__(self, read, start, size):
        self.read, self.start, self.size, self.at, self.data = read, start, min(size, MAX), 0, b""

    def get(self, pos, n):
        if pos < 0 or pos + n > self.size:
            return b""
        if not (self.at <= pos and pos + n <= self.at + len(self.data)):
            self.at = pos
            self.data = self.read(self.start + pos, min(max(n, 1 << 20), self.size - pos))
        return self.data[pos - self.at:pos - self.at + n]

    def find(self, pattern, pos, limit=None):
        """Prima potrivire a unei expresii (sub 64 de octeți) de la pos încolo: (poziție, text)."""
        end = self.size if limit is None else min(self.size, pos + limit)
        while pos < end:
            data = self.get(pos, min(1 << 20, end - pos))
            m = re.search(pattern, data, re.S)
            if m and (m.end() < len(data) or pos + len(data) >= end):
                return pos + m.start(), m.group()
            if pos + len(data) >= end:
                return None
            pos += m.start() if m and m.start() else len(data) - 64
        return None


def _png(w):
    pos = 8
    while True:
        head = w.get(pos, 8)
        if len(head) < 8 or not head[4:].isalpha():
            return 0
        pos += struct.unpack(">I", head[:4])[0] + 12
        if head[4:] == b"IEND":
            return pos


def _jpg(w):
    pos = 2
    while True:
        head = w.get(pos, 4)
        if len(head) < 4 or head[0] != 0xFF:
            return 0
        pos += 2 + struct.unpack(">H", head[2:])[0]
        if head[1] == 0xDA:
            hit = w.find(rb"\xff[^\x00\xd0-\xd7\xff]", pos, 200 << 20)
            if not hit:
                return 0
            pos = hit[0]
            if hit[1][1] == 0xD9:
                return pos + 2


def _zip(w):
    pos = 0
    while hit := w.find(rb"PK\x05\x06", pos):
        tail = w.get(hit[0], 22)
        if len(tail) < 22:
            return 0
        size, offset, note = struct.unpack_from("<IIH", tail, 12)
        if offset + size == hit[0] or 0xFFFFFFFF in (size, offset):
            return hit[0] + 22 + note
        pos = hit[0] + 4
    return 0


def _pdf(w):
    pos, end = 0, 0
    while hit := w.find(rb"startxref\s+\d+\s+%%EOF[\r\n]{0,2}", pos, (8 << 20) if end else None):
        if end and w.find(rb"%PDF-1", end, hit[0] - end):
            break
        pos = hit[0] + len(hit[1])
        if int(hit[1].split()[1]) and int(hit[1].split()[1]) < pos:
            end = pos  # cele cu 0 sunt începutul unui PDF liniarizat
    return end


def _mp4(w):
    pos, seen = 0, set()
    while True:
        head = w.get(pos, 16)
        if len(head) < 16 or not re.fullmatch(rb"[a-zA-Z0-9 ]{4}", head[4:8]):
            break
        size = struct.unpack(">I", head[:4])[0]
        if size == 1:
            size = struct.unpack(">Q", head[8:])[0]
        if size < 8:
            break
        seen.add(head[4:8])
        pos += size
    return pos if {b"moov", b"mdat"} <= seen else 0


def measure(kind, w):
    """(extensie, mărime); mărime 0 dacă structura nu se leagă."""
    if kind == "riff":
        head = w.get(0, 12)
        ext = {b"WAVE": "wav", b"AVI ": "avi", b"WEBP": "webp"}.get(head[8:12])
        return ext, struct.unpack_from("<I", head, 4)[0] + 8 if ext else 0
    if kind == "7z":
        a, b = struct.unpack_from("<QQ", w.get(0, 32), 12)
        return "7z", 32 + a + b
    size = {"png": _png, "jpg": _jpg, "zip": _zip, "pdf": _pdf, "mp4": _mp4}[kind](w)
    if kind == "zip" and size:
        names = w.get(0, min(size, 1 << 16)) + w.get(max(0, size - 65536), min(size, 65536))
        kind = next((e for mark, e in ((b"word/", "docx"), (b"xl/", "xlsx"), (b"ppt/", "pptx"),
                                       (b"application/epub", "epub")) if mark in names), "zip")
    return kind, size


def free_regions(bits, total):
    """[(primul cluster, număr)] pentru zonele libere."""
    for m in re.finditer(rb"[^\xff]+", bits):
        start = None
        for i in range(m.start(), m.end()):
            byte = bits[i]
            if byte == 0:
                start = i * 8 if start is None else start
                continue
            for b in range(8):
                if byte >> b & 1:
                    if start is not None:
                        yield start, min(i * 8 + b, total) - start
                        start = None
                elif start is None:
                    start = i * 8 + b
        if start is not None and start < total:
            yield start, min(m.end() * 8, total) - start


def scan(read, drive, cluster, regions, known=(), trim=False, base=0, progress=lambda t, p: None,
         cancelled=lambda: False, found=lambda d: None):
    """Caută în zonele libere; known: clustere de început deja găsite în MFT."""
    regions, out, known = list(regions), [], set(known)
    total, done = sum(n for _, n in regions) or 1, 0
    for first, count in regions:
        lcn, skip = first, 0
        while lcn < first + count:
            if cancelled():
                return out
            n = min(STEP // cluster, first + count - lcn)
            data = read(base + lcn * cluster, n * cluster)
            for o in range(0, len(data), cluster):
                kind = STARTS.get(data[o:o + 4]) or ("mp4" if data[o + 4:o + 8] == b"ftyp" else None)
                at = lcn + o // cluster
                if not kind or at < skip or at in known:
                    continue
                room = (first + count - at) * cluster
                ext, size = measure(kind, Window(read, base + at * cluster, room))
                if 0 < size <= room:
                    need = -(-size // cluster)
                    skip = at + need
                    d = Deleted(drive, f"gasit_{at}.{ext}", "", size, "semnatura", [(at, need)], cluster, base,
                                state=UNSURE if trim else OK, detail="Găsit după conținut; numele nu se mai știe")
                    out.append(d)
                    found(d)
            lcn, done = lcn + n, done + n
            progress(f"{drive} caut după conținut: {len(out)} găsite", done / total)
    return out
