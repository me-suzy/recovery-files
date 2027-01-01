"""Recuperarea propriu-zisă.

Pe același volum NTFS fișierul e refăcut pe loc: un fișier nou primește exact clusterele celui șters,
fără ca datele să fie citite în alt loc sau scrise din nou. Nu e nevoie de spațiu liber în plus.
Altfel conținutul trece bucată cu bucată din disc în fișierul de destinație, fără fișiere intermediare."""
import hashlib
import mmap
import ctypes
import os
import shutil
import time
from ctypes import wintypes
from dataclasses import dataclass

from core import content, fat, ntfs, win
from core.model import BIN, LOST, foreign, used_count

CANARY = 256          # clustere mutate întâi, de probă
BLOCK = 16384         # clustere într-un pas
MARGIN = 16 << 20
IN_MEMORY = 256 << 20


class Cancelled(Exception):
    pass


class Refused(Exception):
    """Recuperarea ar fi nesigură sau imposibilă; mesajul e pentru utilizator."""


@dataclass
class Result:
    entry: object
    ok: bool
    path: str = ""
    message: str = ""
    sha: str = ""
    in_place: bool = False


def free_name(folder, name):
    """O cale care nu există încă; nu suprascriem nimic."""
    path, n = os.path.join(folder, name), 1
    stem, ext = os.path.splitext(name)
    while os.path.lexists(win.long_path(path)):
        path = os.path.join(folder, f"{stem} (recuperat{'' if n == 1 else ' ' + str(n)}){ext}")
        n += 1
    return path


def hash_file(path, progress=lambda part: None, cancelled=lambda: False):
    """SHA-256 citit de pe disc, nu din memoria cache a Windows."""
    digest, size, done = hashlib.sha256(), os.path.getsize(win.long_path(path)), 0
    buf = mmap.mmap(-1, content.CHUNK)  # adresă aliniată, cerută de citirea fără cache
    view = (ctypes.c_char * content.CHUNK).from_buffer(buf)
    got = wintypes.DWORD()
    try:
        with win.Handle(win.long_path(path), win.READ, 7, 3, 0x20000000 | 0x08000000) as h:
            while done < size:
                if cancelled():
                    raise Cancelled
                if not win.k32.ReadFile(h.h, view, content.CHUNK, ctypes.byref(got), None):
                    win.fail(path)
                if not got.value:
                    break
                digest.update(memoryview(buf)[:got.value])
                done += got.value
                progress(done / size)
    finally:
        del view
    return digest.hexdigest()


class Space:
    """Clusterele unui volum: cele ocupate plus cele ale fișierelor șterse pe care le ferim."""

    def __init__(self, drive, items=()):
        self.drive, self.cursor = drive, 0
        self.bits = bytearray(win.bitmap(drive))
        for d in items:
            if d.drive == drive and d.state != LOST:
                for lcn, count in d.runs:
                    if lcn is not None:
                        self.mark(lcn, count)

    def mark(self, lcn, count, used=True):
        a, b = lcn, lcn + count
        while a < b and a & 7:
            self._bit(a, used)
            a += 1
        while b > a and b & 7:
            b -= 1
            self._bit(b, used)
        if b > a:
            self.bits[a >> 3:b >> 3] = (b"\xff" if used else b"\0") * (b - a >> 3)

    def _bit(self, c, used):
        if used:
            self.bits[c >> 3] |= 1 << (c & 7)
        else:
            self.bits[c >> 3] &= ~(1 << (c & 7))

    def take(self, count):
        """O zonă liberă de cel mult count clustere: (lcn, număr)."""
        size = count
        while size:
            n = (size + 7) // 8
            at = self.bits.find(bytes(n), self.cursor)
            at = at if at >= 0 else self.bits.find(bytes(n))
            if at < 0:
                size //= 2
            elif self.refresh(at, n):
                self.mark(at * 8, size)
                self.cursor = at
                return at * 8, size
        raise Refused("Nu există loc liber în afara fișierelor șterse. Alege un folder de pe alt disc.")


    def refresh(self, at, n):
        """Adaugă ce s-a ocupat între timp în octeții [at, at+n); True dacă au rămas liberi."""
        first, live = win.bitmap_part(self.drive, at * 8, n * 8)
        live = live[at - first // 8:][:n]
        for i, byte in enumerate(live):
            if byte:
                self.bits[at + i] |= byte
        return not any(live)


class Target:
    """Fișier nou ale cărui clustere le alegem noi înainte să fie scris vreun octet."""

    def __init__(self, path, size, cluster, space):
        self.path, self.size, self.cluster, self.space = path, size, cluster, space
        self.file = self.volume = None
        try:
            self.volume = win.open_volume(space.drive, win.READ)
            self.file = win.Handle(win.long_path(path), win.READ | win.WRITE | win.DELETE, 1, 1)
            attrs = win.k32.GetFileAttributesW(win.long_path(path))
            if attrs & 0x4000:
                raise Refused("Folderul e criptat cu EFS. Alege alt folder.")
            if attrs & 0x800:
                self.file.ioctl(0x9C040, b"\0\0")  # fără compresie: clusterele trebuie să corespundă
        except BaseException:
            self.discard()
            raise

    def attach(self, vcn, lcn, count):
        """Clusterele fișierului [vcn, +count) devin exact [lcn, +count) de pe volum."""
        self.file.set_end(min(self.size, (vcn + count) * self.cluster))
        spares = []
        for v, l, n in self._slice(vcn, count):
            if l - v != lcn - vcn and l < lcn + count and l + n > lcn:
                done = 0
                while done < n:  # Windows a ales chiar locul vizat, dar decalat: eliberăm întâi
                    spare, took = self.space.take(n - done)
                    spares.append((spare, took))
                    self._move(v + done, spare, took)
                    done += took
        for v, l, n in self._slice(vcn, count):
            if l - v != lcn - vcn:
                self._move(v, lcn + v - vcn, n)
        if any(l - v != lcn - vcn for v, l, n in self._slice(vcn, count)):
            raise Refused("Windows nu a așezat fișierul pe clusterele cerute.")
        for spare, took in spares:  # au fost doar ocupate o clipă, nescrise; take() le verifică din nou
            self.space.mark(spare, took, False)

    def shrink(self, vcn):
        self.file.set_end(vcn * self.cluster)
        win.flush_volume(self.space.drive)

    def _move(self, vcn, lcn, count):
        for left in (2, 1, 0):
            try:
                return win.move_clusters(self.volume, self.file, vcn, lcn, count)
            except PermissionError:  # clustere eliberate de curând: devin libere după golirea jurnalului
                if not left:
                    raise Refused("Windows a ocupat între timp clusterele cerute. Mai încearcă o dată.")
                win.flush_volume(self.space.drive)
                time.sleep(0.2)

    def _slice(self, vcn, count):
        out, end = [], vcn + count
        for v, l, n in self.file.extents(vcn):
            a, b = max(v, vcn), min(v + n, end)
            if a < b:
                out.append((a, l + a - v, b - a))
            if v + n >= end:
                break
        if sum(n for _, _, n in out) != count:
            raise Refused("Windows nu a alocat clusterele cerute.")
        return out

    def finish(self, entry):
        self.file.set_times(entry.created, entry.modified)
        self.file.flush()
        self.close()

    def close(self):
        for h in (self.file, self.volume):
            if h:
                h.close()
        self.file = self.volume = None

    def discard(self):
        made = self.file is not None
        self.close()
        if made:
            os.remove(win.long_path(self.path))


def _trimmed_runs(entry):
    need, out = -(-entry.size // entry.cluster), []
    for lcn, count in entry.runs:
        if need <= 0:
            break
        out.append((lcn, min(count, need)))
        need -= count
    return out


def lost_parts(entry, items, read):
    if entry.source == "fat" or entry.base:
        f = fat.Fat(read, entry.drive)
        first, count = entry.runs[0]
        return [(c - first, 1) for c in range(first, first + count) if not f.free(c)]
    lost, need = foreign(entry, items, win.bitmap(entry.drive)), -(-entry.size // entry.cluster)
    return [(v, min(n, need - v)) for v, n in lost if v < need]


def can_attach(entry, folder, lost):
    """Se poate reface pe loc, fără copiere?"""
    return (folder[:2].upper() == entry.drive and entry.source in ("mft", "semnatura") and not entry.base
            and entry.runs and not lost and not entry.unit and entry.size > entry.cluster
            and all(l is not None for l, _ in _trimmed_runs(entry)))


def attach(entry, path, items, read, progress, cancelled):
    """Recuperare pe loc. Întoarce SHA-256 sau ridică excepție fără să fi atins datele."""
    runs, size, cluster = _trimmed_runs(entry), entry.size, entry.cluster
    valid = size if entry.valid < 0 else min(entry.valid, size)
    digest, done = hashlib.sha256(), 0
    bad = read.bad
    for data in content.stream(entry, read):
        if cancelled():
            raise Cancelled
        digest.update(data)
        done += len(data)
        progress("Citesc fișierul șters de pe disc", 0.45 * done / size)
    if read.bad > bad:
        raise Refused("Discul are sectoare care nu se pot citi în acest fișier.")
    digest = digest.hexdigest()
    if not win.enable_privilege():
        raise Refused("Lipsește dreptul de administrare a volumului.")
    space = Space(entry.drive, items)
    target = Target(path, size, cluster, space)
    try:
        now = win.bitmap(entry.drive)
        if any(used_count(now, l, n) for l, n in runs):
            raise Refused("Windows tocmai a refolosit o parte din clustere.")
        probe = min(CANARY, runs[0][1])
        before = read(runs[0][0] * cluster, probe * cluster)
        target.attach(0, runs[0][0], probe)
        if read(runs[0][0] * cluster, probe * cluster) != before:
            target.file.seek(0)
            target.file.write(before[:min(len(before), size)])
            target.file.flush()
            raise Refused("Acest Windows copiază datele la mutare; recuperarea pe loc nu e sigură.")
        vcn, total, block = 0, sum(n for _, n in runs), BLOCK
        for lcn, count in runs:
            at = probe if vcn == 0 else 0
            while at < count:
                n = min(block, count - at)
                try:
                    target.attach(vcn + at, lcn + at, n)
                except (Refused, OSError):
                    if n == 1:
                        raise
                    target.shrink(vcn + at)  # disc aproape plin: pași mai mici, ca să încapă mutările
                    block = max(1, n // 8)
                    continue
                at += n
                block = min(BLOCK, block * 2)
                progress("Refac legătura cu clusterele", 0.45 + 0.05 * (vcn + at) / total)
            vcn += count
        target.file.set_valid(valid)
        target.finish(entry)
    except BaseException:
        target.discard()  # pe HDD clusterele eliberate își păstrează datele
        raise
    if hash_file(path, lambda p: progress("Verific fișierul recuperat", 0.5 + 0.5 * p)) != digest:
        raise Refused(f"Fișierul refăcut diferă de ce era pe disc. A rămas în {path} ca să-l poți verifica.")
    return digest


def copy(entry, path, items, read, lost, progress, cancelled, trim=False):
    """Copiere pe bucăți. Pe același volum alege întâi clustere care nu aparțin altor fișiere șterse."""
    folder, size = os.path.dirname(path), entry.size
    here = folder[:2].upper() == entry.drive
    usage = shutil.disk_usage(folder)
    if usage.free < size + MARGIN:
        raise Refused(f"Nu încape pe {folder[:2]}: ar trebui {size + MARGIN >> 20} MB, sunt {usage.free >> 20} MB.")
    letter = next((d for d in win.drives() if d.letter == folder[:2].upper()), None)
    if letter and letter.fs == "FAT32" and size >= 1 << 32:
        raise Refused(f"{folder[:2]} este FAT32 și nu primește fișiere de peste 4 GB.")
    if here and (not letter or letter.fs != "NTFS"):
        raise Refused("Pe acest tip de disc salvarea pe același disc ar putea suprascrie datele. Alege alt disc.")

    def source():
        if entry.source == "shadow":
            with open(entry.path, "rb") as fh:
                while data := fh.read(content.CHUNK):
                    yield data
        else:
            yield from content.stream(entry, read, lost)

    # Pe SSD orice cluster eliberat e golit prin TRIM, deci nu mutăm nimic: fișierul stă întâi în memorie.
    small = size <= (IN_MEMORY if trim and here else 65536)
    if trim and here and not small and entry.source != "shadow":
        raise Refused("Pe SSD, un fișier peste 256 MB se salvează sigur doar în alt folder, de pe alt disc.")
    data = b"".join(source()) if small else None  # cele mici stau în memorie înainte de creare
    target = None
    if here and not small:
        cluster = ntfs.boot(read).cluster
        target = Target(path, size, cluster, Space(entry.drive, [*items, entry]))
        out = target.file
    else:
        out = win.Handle(win.long_path(path), win.WRITE | win.DELETE, 1, 1)
    digest, done, placed = hashlib.sha256(), 0, 0
    try:
        for data in [data] if small else source():
            if cancelled():
                raise Cancelled
            if target:
                while placed * cluster < done + len(data):
                    want = min(BLOCK, -(-size // cluster) - placed)
                    lcn, n = target.space.take(want)
                    target.attach(placed, lcn, n)
                    placed += n
                out.seek(done)
            if data:
                out.write(data)
            digest.update(data)
            done += len(data)
            progress("Salvez", 0.6 * done / max(size, 1))
        out.set_times(entry.created, entry.modified)
        out.flush()
    except BaseException:
        if target:
            target.discard()
        else:
            out.close()
            os.remove(win.long_path(path))
        raise
    target.close() if target else out.close()
    digest = digest.hexdigest()
    if done != size or hash_file(path, lambda p: progress("Verific ce s-a salvat", 0.6 + 0.4 * p)) != digest:
        raise Refused(f"Ce s-a scris în {path} nu corespunde cu ce s-a citit.")
    return digest


def from_bin(entry, path, progress):
    """Din Coș pe același disc: doar o redenumire, fără spațiu în plus."""
    if path[:2].upper() == entry.drive:
        os.rename(entry.path, win.long_path(path))
        info = os.path.join(os.path.dirname(entry.path), "$I" + os.path.basename(entry.path)[2:])
        try:
            os.remove(info)
        except OSError:
            pass
        return
    size = entry.size
    if shutil.disk_usage(os.path.dirname(path)).free < size + MARGIN:
        raise Refused(f"Nu încape pe {path[:2]}.")
    progress("Copiez din Coș", 0.1)
    if entry.is_dir:
        shutil.copytree(entry.path, path)
    else:
        shutil.copy2(entry.path, path)


def recover(entry, items, folder=None, trim=False, progress=lambda text, part: None, cancelled=lambda: False,
            read=None):
    """Recuperează un fișier în folder sau, dacă lipsește, în locul lui inițial."""
    folder = os.path.abspath(folder or entry.folder or entry.drive + "\\Recuperate")
    own = None
    made = None
    try:
        if entry.state == LOST:
            raise Refused(entry.detail or "Datele nu mai există pe disc.")
        if not os.path.isdir(folder):
            made = folder
            os.makedirs(win.long_path(folder))
        path = free_name(folder, entry.name)
        if entry.state == BIN:
            from_bin(entry, path, progress)
            done = Result(entry, os.path.lexists(win.long_path(path)), path, "Scos din Coș", in_place=True)
        elif entry.source == "shadow":
            if folder[:2].upper() == entry.drive:
                read = read or (own := content.volume(entry.drive))
            sha = copy(entry, path, items, read, (), progress, cancelled)
            done = Result(entry, True, path, "Copiat din copia shadow", sha)
        else:
            read = read or (own := content.volume(entry.drive))
            lost = lost_parts(entry, items, read) if entry.runs else []
            if lost and sum(n for _, n in lost) >= -(-entry.size // entry.cluster):
                raise Refused("Toate clusterele au fost refolosite.")
            if content.check_head(entry, content.head(entry, read)) is False:
                raise Refused("Începutul fișierului nu mai există pe disc: a fost suprascris sau golit de TRIM.")
            if not trim and can_attach(entry, folder, lost):
                sha = attach(entry, path, items, read, progress, cancelled)
                done = Result(entry, True, path, "Refăcut pe loc, verificat", sha, True)
            else:
                bad = read.bad
                sha = copy(entry, path, items, read, lost, progress, cancelled, trim)
                done = Result(entry, True, path, "Copiat, verificat", sha)
                gaps = sum(n for _, n in lost) * entry.cluster + read.bad - bad
                if gaps:
                    done.message = f"Parțial: {gaps / 1024:,.0f} KB lipsesc și sunt înlocuiți cu zerouri"
        return done
    except Cancelled:
        return Result(entry, False, message="Oprit")
    except (Refused, OSError, ValueError) as e:
        if made and os.path.isdir(made):
            try:
                os.rmdir(made)
            except OSError:
                pass
        return Result(entry, False, message=str(e))
    finally:
        if own:
            own.close()
