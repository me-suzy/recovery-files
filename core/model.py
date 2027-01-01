"""Fișierul șters, așa cum îl vede aplicația, și stările lui."""
import heapq
import os
from dataclasses import dataclass, field

OK, PARTIAL, LOST, UNSURE, BIN = "Recuperabil", "Parțial", "Suprascris", "Nesigur", "În Coș"
STATES = [BIN, OK, UNSURE, PARTIAL, LOST]
EPOCH = 116444736000000000


def unix(filetime):
    return (filetime - EPOCH) / 1e7 if filetime and filetime > EPOCH else None


@dataclass(slots=True, eq=False)
class Deleted:
    drive: str
    name: str
    folder: str                     # „G:\\Folder”; gol dacă nu se mai știe
    size: int
    source: str                     # mft, cos, fat, semnatura, jurnal, shadow
    runs: list = field(default_factory=list)   # [(lcn sau None, clustere)], în ordinea din fișier
    cluster: int = 4096
    base: int = 0                   # unde începe clusterul 0 pe volum (FAT)
    resident: bytes | None = None   # date mici, păstrate chiar în înregistrarea MFT
    valid: int = -1                 # cât s-a scris cu adevărat; restul sunt zerouri
    created: int = 0                # FILETIME
    modified: int = 0
    deleted: int = 0                # 0 = necunoscut
    lsn: int = 0                    # ordinea ștergerii pe același volum
    frn: int = -1                   # numărul înregistrării MFT, cu secvența de dinainte de ștergere
    unit: int = 0                   # clustere într-o unitate comprimată
    state: str = OK
    good: float = 1.0               # partea de clustere încă libere
    detail: str = ""
    path: str = ""                  # fișierul $R din Coș sau copia shadow
    is_dir: bool = False

    @property
    def ext(self):
        return os.path.splitext(self.name)[1].lower()


def used_count(bits, start, count):
    """Câte clustere din [start, start+count) sunt ocupate."""
    first, last = start >> 3, (start + count + 7) >> 3
    value = int.from_bytes(bits[first:last], "little") >> (start & 7)
    return (value & ((1 << count) - 1)).bit_count()


def judge(items, bits, trim):
    """Pune starea fiecărui fișier după harta clusterelor și după fișierele șterse mai târziu.

    Un cluster liber cerut de două fișiere șterse aparține celui șters ultimul (LSN mai mare):
    primul fusese deja suprascris."""
    edges = sorted({p for d in items for l, n in d.runs if l is not None for p in (l, l + n)})
    spans = sorted(((l, l + n, -d.lsn, i) for i, d in enumerate(items) for l, n in d.runs if l is not None),
                   key=lambda s: s[0])
    won, active, k = [0] * len(items), [], 0
    for a, b in zip(edges, edges[1:]):
        while k < len(spans) and spans[k][0] <= a:
            heapq.heappush(active, (spans[k][2], spans[k][1], spans[k][3]))
            k += 1
        while active and active[0][1] <= a:
            heapq.heappop(active)
        if active:
            won[active[0][2]] += b - a - used_count(bits, a, b - a)
    for i, d in enumerate(items):
        if d.source in ("cos", "jurnal") or d.state == LOST:
            continue
        total = sum(n for l, n in d.runs if l is not None)
        if not total:
            continue
        d.good = won[i] / total
        if won[i] == total:
            # clusterele libere nu dovedesc nimic singure: check_heads() urcă starea la Recuperabil
            d.state = UNSURE
            d.detail = ("SSD cu TRIM: datele pot fi deja golite" if trim else
                        "Clustere libere, conținut neverificat")
        elif won[i]:
            d.state, d.detail = PARTIAL, f"{min(won[i] / total, 0.999):.1%} din clustere sunt încă libere"
        else:
            d.state, d.detail = LOST, "Clusterele au fost refolosite"


def foreign(entry, items, bits):
    """Porțiunile din fișier (cluster, număr) care aparțin acum altcuiva."""
    later = [(l, l + n) for d in items if d is not entry and d.drive == entry.drive and d.lsn > entry.lsn
             for l, n in d.runs if l is not None]
    later.sort()
    out, vcn = [], 0
    for lcn, count in entry.runs:
        if lcn is not None:
            bad = []
            if used_count(bits, lcn, count):
                bad += [c for c in range(lcn, lcn + count) if bits[c >> 3] >> (c & 7) & 1]
            marks = set(bad)
            for a, b in later:
                if a >= lcn + count:
                    break
                if b > lcn:
                    marks.update(range(max(a, lcn), min(b, lcn + count)))
            for c in sorted(marks):
                v = vcn + c - lcn
                if out and out[-1][0] + out[-1][1] == v:
                    out[-1][1] += 1
                else:
                    out.append([v, 1])
        vcn += count
    return [tuple(x) for x in out]
