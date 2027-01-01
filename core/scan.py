"""Scanarea unui disc: Coș, MFT, jurnal USN, copii shadow sau FAT."""
import json
import os
import struct

from core import bin as recycle
from core import content, fat, ntfs, win
from core.model import BIN, LOST, OK, PARTIAL, UNSURE, Deleted, judge

HEADS = 1000       # la câte fișiere se verifică și începutul, cele mai recente; pe HDD fiecare cere o căutare
SHADOW_MAX = 20000
TRACES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "urme")
TRACES_MAX = 20000
FIELDS = ("name", "folder", "size", "runs", "cluster", "valid", "created", "modified", "deleted", "lsn", "frn", "unit")


def scan_drive(drive, progress=lambda text, part=None: None, cancelled=lambda: False, previous=()):
    """Scanează și lasă deoparte urmele scoase din listă de utilizator."""
    from core import forget
    items, notes = _scan(drive, progress, cancelled, previous)
    hidden = forget.hidden(drive.letter)
    return [d for d in items if d.state == BIN or forget.key(d) not in hidden] if hidden else items, notes


def _scan(drive, progress, cancelled, previous):
    """Întoarce (fișiere, [observații]). previous: lista scanării dinainte, a aceluiași disc."""
    notes, items = [], recycle.listing(drive.letter)
    if not win.is_admin():
        return items, ["Fără drepturi de administrator se vede doar Coșul de reciclare."]
    win.flush_volume(drive.letter)
    try:
        read = content.volume(drive.letter)
    except OSError as e:
        return items, [f"{drive.letter} nu se poate citi direct: {e}"]
    try:
        if drive.fs == "NTFS":
            found = _ntfs(drive, read, progress, cancelled, previous)
        elif drive.fs in ("FAT32", "exFAT"):
            found = fat.Fat(read, drive.letter).scan(progress, cancelled)
        else:
            found = []
            notes.append(f"{drive.letter} folosește {drive.fs}: se vede doar Coșul.")
    finally:
        read.close()
    if drive.trim:
        notes.append(f"{drive.letter} e pe un SSD cu TRIM: ce nu e în Coș e de obicei golit la scurt timp după ștergere.")
    return items + found, notes


def _ntfs(drive, read, progress, cancelled, previous):
    letter = drive.letter
    bits = win.bitmap(letter)
    _, found, folders = ntfs.scan(read, letter, progress, cancelled)
    found = [d for d in found if not (d.frn & ntfs.MASK < 24)]
    found = add_journal(found, win.usn_records(letter, cancelled), folders, letter)
    found = recycle.rename_emptied(found)
    serial = struct.unpack_from("<Q", read(0, 512), 72)[0]
    known = {d.frn: d for d in [*load_traces(serial, letter), *previous]}
    found += remembered(found, known.values())
    progress(f"{letter} verific clusterele", None)
    judge(found, bits, drive.trim)
    check_heads(found, read, drive.trim, progress, cancelled)
    if not cancelled():
        save_traces(serial, found)
    copies = win.shadows(letter)
    if copies and not cancelled():
        progress(f"{letter} caut în copiile shadow", None)
        use_shadows(found, copies)
    return found


def save_traces(serial, found):
    """Ține minte unde stau pe disc fișierele încă recuperabile: nume și numere de clustere, fără conținut."""
    keep = sorted((d for d in found if d.source == "mft" and d.runs and d.size and d.state != LOST),
                  key=lambda d: -d.lsn)[:TRACES_MAX]
    try:
        os.makedirs(TRACES, exist_ok=True)
        path = os.path.join(TRACES, f"{serial:016x}.json")
        with open(path + ".nou", "w", encoding="utf-8") as fh:
            json.dump([[getattr(d, f) for f in FIELDS] for d in keep], fh, ensure_ascii=False)
        os.replace(path + ".nou", path)
    except (OSError, UnicodeError):
        pass  # fără loc pe disc rămâne doar lista din fereastră


def load_traces(serial, letter):
    try:
        with open(os.path.join(TRACES, f"{serial:016x}.json"), encoding="utf-8") as fh:
            rows = json.load(fh)
        out = []
        for row in rows:
            d = Deleted(letter, source="mft", **dict(zip(FIELDS, row, strict=True)))
            d.runs = [tuple(r) for r in d.runs]
            d.folder = d.folder and letter + d.folder[2:]
            out.append(d)
        return out
    except (OSError, ValueError, TypeError):
        return []


def remembered(found, previous):
    """Fișiere știute din scanarea dinainte, a căror înregistrare MFT a fost refolosită între timp.

    Orice fișier nou ia prima înregistrare liberă, deci și o recuperare poate șterge urma altui fișier;
    datele lui rămân însă la locul lor, iar judge() le verifică din nou clusterele."""
    known = {d.frn for d in found if d.source == "mft"}
    out = []
    for d in previous:
        if d.source == "mft" and d.frn not in known and d.state != "Recuperat" and (d.runs or d.resident is not None):
            if d.state != LOST:
                d.state, d.good = OK, 1.0
            out.append(d)
    return out


def add_journal(found, records, folders, letter):
    """Pune data ștergerii din jurnal și adaugă numele fișierelor ale căror înregistrări au fost refolosite."""
    by_frn = {d.frn: d for d in found}
    old, trashed, lost, cache = {}, {}, {}, {}
    for frn, parent, when, why, attrs, name in records:
        if why & 0x1000:                       # numele dinainte de redenumire
            old[frn] = (name, parent)
        elif why & 0x2000 and name.upper().startswith("$R") and frn in old:
            trashed[frn] = old[frn]
        if not why & 0x200 or attrs & 16 or not why & 0x80000000:
            continue
        hit = by_frn.get(frn)
        if hit:
            hit.deleted = when
            continue
        name, parent = trashed.get(frn, (name, parent))
        if name.upper().startswith("$I"):
            continue
        folder = ntfs.path_of(parent, folders, letter, cache)
        lost[folder.lower(), name.lower()] = Deleted(
            letter, name, folder, 0, "jurnal", frn=frn, deleted=when, state=LOST, good=0,
            detail="Înregistrarea MFT a fost refolosită; se mai știe doar numele")
    # un fișier cu același nume care se vede în MFT spune mai mult decât jurnalul
    seen = {(d.folder.lower(), d.name.lower()) for d in found}
    return found + [d for key, d in lost.items() if key not in seen]


def check_heads(found, read, trim, progress=lambda t, p: None, cancelled=lambda: False):
    """Citește începutul fișierelor recente și schimbă starea dacă nu mai e al lor."""
    todo = [d for d in found if d.runs and d.size and d.state in (OK, UNSURE, PARTIAL)
            and (trim or d.ext in content.MAGIC)]
    todo = sorted(sorted(todo, key=lambda d: -d.lsn)[:HEADS], key=lambda d: d.runs[0][0] or 0)
    for i, d in enumerate(todo):
        if cancelled():
            return
        if not i % 50:
            progress(f"{d.drive} verific începutul fișierelor", i / len(todo))
        check_one(d, read, trim)


def check_one(d, read, trim=False):
    try:
        data = content.head(d, read)
    except OSError:
        return
    match = content.check_head(d, data)
    if match is False:
        d.good, d.state = 0, LOST
        d.detail = ("Golit pe disc (TRIM)" if trim else "Pe disc sunt doar zerouri") if not any(data) else \
            f"Începutul nu mai este al unui fișier {d.ext}"
    elif match and d.state in (OK, UNSURE):
        d.state, d.detail = OK, "Clustere libere, început verificat"


def use_shadows(found, copies):
    weak = [d for d in found if d.folder and d.state in (PARTIAL, LOST, UNSURE)]
    for d in sorted(weak, key=lambda d: -d.lsn)[:SHADOW_MAX]:
        for root in copies:
            path = root + os.path.join(d.folder, d.name)[2:]
            try:
                size = os.stat(path).st_size
            except OSError:
                continue
            if d.source == "jurnal" or size == d.size:
                d.source, d.path, d.size, d.runs, d.resident, d.unit = "shadow", path, size, [], None, 0
                d.state, d.good, d.detail = OK, 1.0, "Întreg într-o copie shadow"
                break


def deep_scan(drive, known, progress, cancelled, found=lambda d: None):
    """Căutarea după semnătură în tot spațiul liber al unui disc."""
    from core import carve
    read = content.volume(drive.letter)
    try:
        if drive.fs == "NTFS":
            info, bits, base = ntfs.boot(read), win.bitmap(drive.letter), 0
            cluster, regions = info.cluster, carve.free_regions(bits, info.total // info.cluster)
        else:
            f = fat.Fat(read, drive.letter)
            cluster, base = f.cluster, f.base
            regions = _fat_regions(f)
        starts = {d.runs[0][0] for d in known if d.runs and d.drive == drive.letter and d.state in (OK, UNSURE, BIN)}
        return carve.scan(read, drive.letter, cluster, regions, starts, drive.trim, base, progress, cancelled, found)
    finally:
        read.close()


def _fat_regions(f):
    start = None
    for c in range(2, f.count + 3):
        if f.free(c):
            start = c if start is None else start
        elif start is not None:
            yield start, c - start
            start = None
