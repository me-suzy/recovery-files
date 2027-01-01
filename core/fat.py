"""FAT32 și exFAT: intrările șterse din foldere.

La ștergere lanțul de clustere dispare, deci fișierul e presupus dintr-o singură bucată."""
import datetime
import struct
from array import array

from core.model import EPOCH, LOST, OK, PARTIAL, UNSURE, Deleted
from core.content import check_head


def _dos(date, time):
    try:
        t = datetime.datetime(1980 + (date >> 9), date >> 5 & 15, date & 31, time >> 11, time >> 5 & 63,
                              (time & 31) * 2)
        return int(t.timestamp() * 1e7) + EPOCH
    except (ValueError, OSError):
        return 0


class Fat:
    def __init__(self, read, drive):
        self.read, self.drive, b = read, drive, read(0, 512)
        self.ex = b[3:11] == b"EXFAT   "
        if self.ex:
            fat, _, heap, self.count, self.root = struct.unpack_from("<5I", b, 80)
            sector = 1 << b[108]
            self.cluster = sector << b[109]
            length = (self.count + 2) * 4
        elif b[82:90] == b"FAT32   ":
            sector, spc, reserved, fats = struct.unpack_from("<HBHB", b, 11)
            total, each = struct.unpack_from("<II", b, 32)
            self.root = struct.unpack_from("<I", b, 44)[0]
            fat, heap, self.cluster = reserved, reserved + fats * each, sector * spc
            self.count, length = (total - heap) // spc, each * sector
        else:
            raise ValueError("Volumul nu este FAT32 sau exFAT")
        self.start = heap * sector
        raw = read(fat * sector, min(length, (self.count + 2) * 4))
        self.fat = array("I", raw[:len(raw) // 4 * 4])
        self.base = self.start - 2 * self.cluster
        self.bits = None
        if self.ex:
            data = self.data(self.root)
            for o in range(0, len(data), 32):
                if data[o] == 0x81:
                    first, size = struct.unpack_from("<IQ", data, o + 20)
                    self.bits = self.data(first, size, True)

    def free(self, c):
        if not 2 <= c < self.count + 2:
            return False
        if self.ex:
            return self.bits is not None and not self.bits[c - 2 >> 3] >> (c - 2 & 7) & 1
        return c < len(self.fat) and not self.fat[c] & 0x0FFFFFFF

    def data(self, first, size=None, contiguous=False):
        out, c, seen = [], first, 0
        while 2 <= c < self.count + 2 and seen < 65536 and (size is None or seen * self.cluster < size):
            out.append(self.read(self.base + c * self.cluster, self.cluster))
            seen += 1
            if contiguous:
                c += 1
            else:
                c = self.fat[c] & 0x0FFFFFFF if c < len(self.fat) else 0
        return b"".join(out)

    def entry(self, name, folder, size, first, created, modified):
        need = -(-size // self.cluster)
        d = Deleted(self.drive, name, folder, size, "fat", cluster=self.cluster, base=self.base,
                    created=created, modified=modified)
        if not size:
            d.detail = "Fișier gol (0 octeți)"
            return d
        firsts = [first]
        if not self.ex and first < 65536:
            # Windows șterge jumătatea de sus a clusterului de început: încercăm variantele posibile
            firsts = [first + (h << 16) for h in range((self.count + 2 >> 16) + 1)]
        ranked = []
        for f in firsts:
            if f < 2 or f + need > self.count + 2:
                continue
            good = sum(self.free(c) for c in range(f, f + need))
            if not good:
                continue
            d.runs = [(f, need)]
            match = check_head(d, self.read(self.base + f * self.cluster, 4096)[:size])
            if match is not False:
                ranked.append((match is True, good, f))
        if not ranked:
            d.runs, d.state, d.good, d.detail = [], LOST, 0, "Începutul fișierului a fost refolosit"
            return d
        ranked.sort(key=lambda r: (-r[0], -r[1]))
        sure, good, f = ranked[0]
        d.runs, d.good = [(f, need)], good / need
        unclear = len(firsts) > 1 and len([r for r in ranked if r[0] == sure]) > 1
        d.state = PARTIAL if good < need else OK if sure and not unclear else UNSURE
        d.detail = ("Poziția pe disc e o presupunere: verifică fișierul" if unclear
                    else "Corect doar dacă nu era fragmentat" if good == need
                    else f"{good / need:.0%} din clustere sunt libere")
        return d

    def scan(self, progress=lambda t, p: None, cancelled=lambda: False):
        out, stack, seen = [], [(self.root, self.drive + "\\", None, False)], set()
        while stack and not cancelled():
            first, folder, size, flat = stack.pop()
            if first in seen or not 2 <= first < self.count + 2:
                continue
            seen.add(first)
            progress(folder, None)
            walk = self._ex if self.ex else self._fat32
            for dead, is_dir, name, size, start, created, modified, flat in walk(self.data(first, size, flat)):
                if is_dir:
                    if not dead:
                        stack.append((start, folder.rstrip("\\") + "\\" + name, size if self.ex else None, flat))
                elif dead:
                    out.append(self.entry(name, folder, size, start, created, modified))
        return out

    def _fat32(self, data):
        long = []
        for o in range(0, len(data) - 31, 32):
            e = data[o:o + 32]
            if not e[0]:
                break
            if e[11] == 15:
                part = (e[1:11] + e[14:26] + e[28:32]).decode("utf-16-le", "replace").split("\0")[0].rstrip("\uffff")
                if e[0] != 0xE5 and e[0] & 0x40:
                    long = []
                long.insert(0, part)
                continue
            if e[11] & 8 or e[0] == 0x2E:
                long = []
                continue
            dead = e[0] == 0xE5
            stem = (b"_" + e[1:8] if dead else e[:8]).decode("cp852", "replace").rstrip()
            ext = e[8:11].decode("cp852", "replace").rstrip()
            name = "".join(long) or stem + ("." + ext if ext else "")
            long = []
            hi, mtime, mdate, lo, size = struct.unpack_from("<HHHHI", e, 20)
            ctime, cdate = struct.unpack_from("<HH", e, 14)
            yield (dead, bool(e[11] & 16), name, size, hi << 16 | lo, _dos(cdate, ctime), _dos(mdate, mtime), False)

    def _ex(self, data):
        o = 0
        while o + 32 <= len(data):
            kind, more = data[o], data[o + 1]
            if not kind:
                break
            if kind & 0x7F != 5 or not 2 <= more <= 18 or o + 32 * (more + 1) > len(data):
                o += 32
                continue
            s = data[o + 32:o + 64]
            if s[0] & 0x7F != 0x40:
                o += 32
                continue
            attrs = struct.unpack_from("<H", data, o + 4)[0]
            ctime, cdate, mtime, mdate = struct.unpack_from("<4H", data, o + 8)
            first, size = struct.unpack_from("<IQ", s, 20)
            raw = b"".join(data[o + 32 * i + 2:o + 32 * i + 32] for i in range(2, more + 1))
            yield (not kind & 0x80, bool(attrs & 16), raw[:2 * s[3]].decode("utf-16-le", "replace"), size, first,
                   _dos(cdate, ctime), _dos(mdate, mtime), bool(s[1] & 2))
            o += 32 * (more + 1)
