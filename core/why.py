"""De ce un fișier șters nu a ajuns în Coș: setările Windows, Total Commander și jurnalul discului."""
import ctypes
import os
import re
import winreg
from collections import Counter

from core import bin as recycle
from core import win
from core.model import unix

NOISE = re.compile(r"^(~|\$|\.)|\.(tmp|temp|crdownload|part|lock|log|etl|pyc|lnk|automaticdestinations-ms)$", re.I)


def guid(letter):
    buf = ctypes.create_unicode_buffer(64)
    ctypes.windll.kernel32.GetVolumeNameForVolumeMountPointW(letter + "\\", buf, 64)
    return buf.value[11:47]


def journal(records):
    """Cum au dispărut fișierele: (în Coș, [(timp, nume)] șterse direct, golite din Coș)."""
    trashed, purged, direct = set(), set(), {}
    for frn, _, when, why, attrs, name in records:
        if attrs & 16:
            continue
        binned = re.match(r"\$R[0-9A-Z]{6}", name)
        if why & 0x2000 and binned:
            trashed.add(frn)
        elif why & 0x200 and why & 0x80000000:
            if binned:
                purged.add(frn)
            elif not NOISE.search(name):
                direct[frn] = (when, name)
    return len(trashed), sorted(direct.values(), reverse=True), len(purged)


def total_commander():
    """Setarea UseTrash din Total Commander sau None."""
    places = [os.path.expandvars(r"%APPDATA%\GHISLER\wincmd.ini")]
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, r"Software\Ghisler\Total Commander") as k:
                places.insert(0, os.path.expandvars(winreg.QueryValueEx(k, "IniFileName")[0]))
        except OSError:
            pass
    import psutil
    for p in psutil.process_iter(["name", "exe"]):
        if (p.info["name"] or "").lower().startswith("totalcmd") and p.info["exe"]:
            places.insert(0, os.path.join(os.path.dirname(p.info["exe"]), "wincmd.ini"))
    for path in places:
        try:
            text = open(path, encoding="utf-8-sig", errors="replace").read()
        except OSError:
            continue
        m = re.search(r"^UseTrash=(\d)", text, re.M)
        return m is None or m.group(1) != "0"
    return None


def report(drive, limit=12):
    """Text pentru utilizator."""
    if drive.hdd is None:
        drive.hdd = win.media_types([drive.letter]).get(drive.letter)
    out = [f"{drive.letter} {drive.fs}, " + ("HDD" if drive.hdd else "SSD" if drive.hdd is False else "tip necunoscut")
           + (", cu TRIM" if drive.trim else ", fără TRIM" if drive.trim is False else "")]
    conf = recycle.settings(guid(drive.letter))
    content = recycle.listing(drive.letter)
    if drive.removable:
        out.append("• Windows nu folosește Coșul pe discuri amovibile (stick, card): ștergerea e directă.")
    elif conf is None:
        out.append("• Windows nu are o setare de Coș pentru acest disc; se aplică valoarea implicită.")
    else:
        mb, nuke = conf
        out.append("• Coșul e oprit: „Nu mută fișierele în Coș” e bifat pentru acest disc." if nuke else
                   f"• Coșul e pornit, cu limita de {mb / 1024:.1f} GB. Un fișier mai mare e șters direct.")
    out.append(f"• În Coșul acestui disc sunt acum {len(content)} elemente.")
    tc = total_commander()
    if tc is not None:
        out.append("• Total Commander: F8/Delete trimite în Coș; Shift+F8 sau Shift+Delete șterge direct." if tc else
                   "• Total Commander e setat să șteargă direct, fără Coș.")
    if win.is_admin() and drive.fs == "NTFS":
        try:
            seen = []

            def keep():
                for r in win.usn_records(drive.letter):
                    if not seen:
                        seen.append(r[2])
                    yield r
            trashed, direct, purged = journal(keep())
            if seen:
                from datetime import datetime
                day = lambda t: datetime.fromtimestamp(unix(t)).strftime("%d.%m.%Y %H:%M")
                out.append(f"\nJurnalul discului, din {day(seen[0])}:\n• trimise în Coș: {trashed}\n"
                           f"• șterse direct, fără Coș: {len(direct)}\n• golite din Coș: {purged}")
                kinds = Counter(os.path.splitext(n)[1].lower() or "fără extensie" for _, n in direct)
                if direct:
                    out.append("• șterse direct, pe tipuri: " + ", ".join(f"{k} {n}" for k, n in kinds.most_common(8)))
                    out.append("\nUltimele șterse direct:")
                    out += [f"  {day(t)}  {n}" for t, n in direct[:limit]]
        except OSError as e:
            out.append(f"• Jurnalul nu se poate citi: {e}")
    out.append("\nNu trec prin Coș: Shift+Delete, fișierele șterse de programe și scripturi (del, rm, aplicații), "
               "fișierele înlocuite la copiere, cele mutate pe alt disc și cele mai mari decât limita.")
    return "\n".join(out)
