"""Citirea înregistrărilor șterse din MFT. Doar citește, direct de pe volum."""
import struct
from dataclasses import dataclass, field

from core.model import LOST, Deleted

ROOT = 5
MASK = (1 << 48) - 1


def fixup(rec, sector=512):
    """Reface ultimii 2 octeți din fiecare sector; None dacă înregistrarea e ruptă."""
    off, count = struct.unpack_from("<HH", rec, 4)
    if rec[:4] != b"FILE" or count < 2 or off + 2 * count > len(rec) or (count - 1) * sector > len(rec):
        return None
    rec = bytearray(rec)
    mark = rec[off:off + 2]
    for i in range(1, count):
        end = i * sector
        if rec[end - 2:end] != mark:
            return None
        rec[end - 2:end] = rec[off + 2 * i:off + 2 * i + 2]
    return rec


def decode_runs(data):
    """Lista de clustere: [(lcn sau None pentru zonă goală, număr)]."""
    out, pos, lcn = [], 0, 0
    while pos < len(data) and data[pos]:
        nlen, noff = data[pos] & 15, data[pos] >> 4
        if not nlen or pos + 1 + nlen + noff > len(data):
            raise ValueError("listă de clustere invalidă")
        count = int.from_bytes(data[pos + 1:pos + 1 + nlen], "little")
        pos += 1 + nlen
        if noff:
            lcn += int.from_bytes(data[pos:pos + noff], "little", signed=True)
            if lcn < 0:
                raise ValueError("cluster negativ")
            out.append((lcn, count))
        else:
            out.append((None, count))
        pos += noff
    return out


@dataclass(slots=True)
class Record:
    lsn: int = 0
    seq: int = 0
    flags: int = 0
    base: int = 0
    parent: int = 0
    name: str | None = None
    created: int = 0
    modified: int = 0
    attrs: int = 0
    size: int | None = None
    valid: int = 0
    unit: int = 0
    encrypted: bool = False
    resident: bytes | None = None
    pieces: list = field(default_factory=list)  # [(primul vcn, clustere)]


def parse(rec, names_only=False):
    """Înregistrarea MFT (după fixup) ca Record."""
    r = Record(*struct.unpack_from("<QH", rec, 8))
    pos, r.flags = struct.unpack_from("<HH", rec, 20)
    r.base = struct.unpack_from("<Q", rec, 32)[0]
    best, end = -1, min(len(rec), struct.unpack_from("<I", rec, 24)[0])
    while pos + 24 <= end:
        kind, length, nonres, namelen = struct.unpack_from("<IIBB", rec, pos)
        if kind == 0xFFFFFFFF or length < 24 or pos + length > len(rec):
            break
        if not nonres:
            vlen, voff = struct.unpack_from("<IH", rec, pos + 16)
            value = bytes(rec[pos + voff:pos + min(length, voff + vlen)])
            if kind == 0x10 and len(value) >= 36:
                r.created, r.modified = struct.unpack_from("<QQ", value)
                r.attrs = struct.unpack_from("<I", value, 32)[0]
            elif kind == 0x30 and len(value) >= 66:
                rank = {2: 0, 0: 1}.get(value[65], 2)  # numele scurt DOS doar dacă nu e altul
                if rank > best:
                    best, r.parent = rank, struct.unpack_from("<Q", value)[0]
                    r.name = value[66:66 + 2 * value[64]].decode("utf-16-le", "replace")
            elif kind == 0x80 and not namelen and not names_only:
                r.size = r.valid = vlen
                r.resident = value
        elif kind == 0x80 and not namelen and not names_only and length >= 64:
            first = struct.unpack_from("<Q", rec, pos + 16)[0]
            runoff = struct.unpack_from("<H", rec, pos + 32)[0]
            aflags = struct.unpack_from("<H", rec, pos + 12)[0]
            try:
                r.pieces.append((first, decode_runs(rec[pos + runoff:pos + length])))
            except ValueError:
                pass
            if first == 0:
                r.size, r.valid = struct.unpack_from("<qq", rec, pos + 48)
                r.encrypted = bool(aflags & 0x4000)
                if aflags & 0xFF:
                    r.unit = 1 << rec[pos + 34]
        pos += length
    return r


@dataclass
class Boot:
    cluster: int
    record: int
    mft: int
    total: int


def boot(read):
    b = read(0, 4096)
    if b[3:7] != b"NTFS":
        raise ValueError("Volumul nu este NTFS")
    sector, spc = struct.unpack_from("<HB", b, 11)
    cluster = sector * (spc if spc < 128 else 1 << (256 - spc))
    size = struct.unpack_from("<b", b, 64)[0]
    return Boot(cluster, size * cluster if size > 0 else 1 << -size,
                struct.unpack_from("<Q", b, 48)[0], struct.unpack_from("<Q", b, 40)[0] * sector)


def mft_runs(read, info):
    """Clusterele MFT. Dacă MFT e foarte fragmentat, continuarea e căutată în înregistrările proprii."""
    rec = fixup(read(info.mft * info.cluster, max(info.record, 4096))[:info.record])
    if not rec:
        raise ValueError("Începutul MFT nu poate fi citit")
    main = parse(rec)
    pieces = dict(main.pieces)
    known = [r for _, runs in sorted(pieces.items()) for r in runs]
    lcn, count = known[0]
    data = read(lcn * info.cluster, min(count * info.cluster, 1 << 20))
    for pos in range(0, len(data) - info.record + 1, info.record):
        rec = fixup(data[pos:pos + info.record])
        if rec and struct.unpack_from("<Q", rec, 32)[0] & MASK == 0 and struct.unpack_from("<Q", rec, 32)[0]:
            if struct.unpack_from("<H", rec, 22)[0] & 1:
                pieces.update(parse(rec).pieces)
    return [r for _, runs in sorted(pieces.items()) for r in runs], main.valid


def same(ref_seq, rec):
    """La ștergere NTFS mărește numărul de secvență al înregistrării cu 1."""
    return rec.seq == ref_seq or (not rec.flags & 1 and rec.seq == ref_seq % 0xFFFF + 1)


def scan(read, drive, progress=lambda text, part: None, cancelled=lambda: False):
    """Întoarce (fișiere șterse, {nr. înregistrare: Record} pentru foldere, înregistrări ocupate)."""
    info = boot(read)
    runs, valid = mft_runs(read, info)
    folders, gone, extra, number, done = {}, {}, {}, 0, 0
    step = max(info.cluster, 4 << 20)
    size, unpack = info.record, struct.Struct("<H").unpack_from
    for lcn, count in runs:
        pos, end = lcn * info.cluster, (lcn + count) * info.cluster
        while pos < end and done < valid:
            if cancelled():
                break
            data = read(pos, min(step, end - pos))
            for off in range(0, len(data) - size + 1, size):
                if data[off:off + 4] == b"FILE":
                    flags = unpack(data, off + 22)[0]
                    if flags & 3 != 1:  # folder sau șters
                        rec = fixup(data[off:off + size])
                        if rec:
                            r = parse(rec, names_only=bool(flags & 1))
                            if flags & 2:
                                folders[number] = r
                            elif r.base:
                                extra.setdefault(r.base & MASK, []).append(r)
                            else:
                                gone[number] = r
                number += 1
            pos += len(data)
            done += len(data)
            progress(f"{drive} citesc MFT: {number:,} înregistrări".replace(",", "."), done / max(valid, 1))
    return info, _build(drive, info, folders, gone, extra), folders


def path_of(ref, folders, drive, cache):
    """Folderul unei referințe sau '' dacă lanțul s-a pierdut."""
    parts, seen, cur = [], [], ref
    while True:
        if cur in cache:
            head = cache[cur]
            break
        num = cur & MASK
        if num == ROOT:
            head = drive + "\\"
            break
        rec = folders.get(num)
        if not rec or not rec.name or not same(cur >> 48, rec) or len(parts) > 200:
            head = ""
            break
        seen.append(cur)
        parts.append(rec.name)
        cur = rec.parent
    for i, r in reversed(list(enumerate(seen))):
        head = head and head.rstrip("\\") + "\\" + parts[i]
        cache[r] = head
    return head


def _build(drive, info, folders, gone, extra):
    out, cache = [], {}
    for num, r in gone.items():
        pieces = list(r.pieces)
        for x in extra.get(num, ()):
            if same(x.base >> 48, r):
                pieces += x.pieces
                r.name = r.name or x.name
                r.parent = r.parent or x.parent
                if r.size is None and x.size is not None:
                    r.size, r.valid, r.unit, r.encrypted = x.size, x.valid, x.unit, x.encrypted
        if not r.name:
            continue
        d = Deleted(drive, r.name, path_of(r.parent, folders, drive, cache), r.size or 0, "mft",
                    cluster=info.cluster, resident=r.resident, valid=r.valid, created=r.created,
                    modified=r.modified, lsn=r.lsn, unit=r.unit,
                    frn=num | (r.seq - 1 if r.seq > 1 else 0xFFFF) << 48)
        vcn, limit = 0, info.total // info.cluster
        for first, runs in sorted(pieces, key=lambda p: p[0]):
            if first != vcn:
                break
            d.runs += runs
            vcn += sum(n for _, n in runs)
        need = -(-d.size // info.cluster)
        if r.encrypted:
            d.state, d.good, d.detail = LOST, 0, "Criptat cu EFS: cheia nu se poate recupera de aici"
        elif r.resident is not None:
            d.detail = "Păstrat întreg în MFT"
        elif not d.size:
            d.detail = "Fișier gol (0 octeți)"
            if r.size is None:
                d.state, d.good, d.detail = LOST, 0, "Înregistrarea nu mai are date"
        elif vcn < need:
            d.state, d.good, d.detail = LOST, 0, "Lista de clustere s-a pierdut"
        elif any(l is not None and l + n > limit for l, n in d.runs):
            d.state, d.good, d.detail, d.runs = LOST, 0, "Lista de clustere este coruptă", []
        out.append(d)
    return out
