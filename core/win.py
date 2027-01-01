"""Apelurile Windows folosite: volume, clustere, jurnal USN, drepturi. Nimic nu scrie direct pe volum."""
import ctypes
import os
import struct
import subprocess
import sys
from ctypes import wintypes
from dataclasses import dataclass

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
adv = ctypes.WinDLL("advapi32", use_last_error=True)
HANDLE, DWORD, BOOL, LPVOID = wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, ctypes.c_void_p
I64 = ctypes.c_longlong
k32.CreateFileW.restype = HANDLE
k32.CreateFileW.argtypes = [wintypes.LPCWSTR, DWORD, DWORD, LPVOID, DWORD, DWORD, HANDLE]
k32.DeviceIoControl.argtypes = [HANDLE, DWORD, LPVOID, DWORD, LPVOID, DWORD, ctypes.POINTER(DWORD), LPVOID]
k32.SetFilePointerEx.argtypes = [HANDLE, I64, LPVOID, DWORD]
k32.SetFileValidData.argtypes = [HANDLE, I64]
k32.SetFileTime.argtypes = [HANDLE, LPVOID, LPVOID, LPVOID]
k32.WriteFile.argtypes = [HANDLE, LPVOID, DWORD, ctypes.POINTER(DWORD), LPVOID]
k32.ReadFile.argtypes = [HANDLE, LPVOID, DWORD, ctypes.POINTER(DWORD), LPVOID]
for _f in (k32.CloseHandle, k32.SetEndOfFile, k32.FlushFileBuffers):
    _f.argtypes = [HANDLE]
k32.GetCurrentProcess.restype = HANDLE
adv.OpenProcessToken.argtypes = [HANDLE, DWORD, ctypes.POINTER(HANDLE)]
adv.AdjustTokenPrivileges.argtypes = [HANDLE, BOOL, LPVOID, DWORD, LPVOID, LPVOID]
INVALID = HANDLE(-1).value
READ, WRITE, DELETE = 0x80000000, 0x40000000, 0x10000
MORE_DATA = 234


def fail(path=None):
    code = ctypes.get_last_error()
    raise OSError(0, ctypes.FormatError(code), path, code)


def is_admin():
    return bool(ctypes.windll.shell32.IsUserAnAdmin())


def long_path(path):
    path = os.path.abspath(path)
    return path if path.startswith("\\\\") else "\\\\?\\" + path


class Handle:
    def __init__(self, path, access, share=7, creation=3, flags=0):
        self.path = path
        self.h = k32.CreateFileW(path, access, share, None, creation, flags, None)
        if self.h == INVALID:
            self.h = None
            fail(path)

    def close(self):
        if self.h is not None:
            k32.CloseHandle(self.h)
            self.h = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def ioctl(self, code, data=b"", size=0, allow=()):
        """Întoarce (octeți, mai_sunt_date)."""
        out = ctypes.create_string_buffer(size) if size else None
        got = DWORD()
        ok = k32.DeviceIoControl(self.h, code, data or None, len(data), out, size, ctypes.byref(got), None)
        err = 0 if ok else ctypes.get_last_error()
        if not ok and err != MORE_DATA and err not in allow:
            ctypes.set_last_error(err)
            fail(self.path)
        return (out.raw[:got.value] if out else b""), err

    def seek(self, pos):
        if not k32.SetFilePointerEx(self.h, pos, None, 0):
            fail(self.path)

    def set_end(self, size):
        self.seek(size)
        if not k32.SetEndOfFile(self.h):
            fail(self.path)

    def write(self, data):
        got = DWORD()
        if not k32.WriteFile(self.h, data, len(data), ctypes.byref(got), None) or got.value != len(data):
            fail(self.path)

    def read(self, count):
        buf, got = ctypes.create_string_buffer(count), DWORD()
        if not k32.ReadFile(self.h, buf, count, ctypes.byref(got), None):
            fail(self.path)
        return buf.raw[:got.value]

    def set_valid(self, size):
        if not k32.SetFileValidData(self.h, size):
            fail(self.path)

    def flush(self):
        if not k32.FlushFileBuffers(self.h):
            fail(self.path)

    def set_times(self, created, modified):
        """Timpi FILETIME; 0 îi lasă neschimbați."""
        c, m = ctypes.c_ulonglong(created), ctypes.c_ulonglong(modified)
        k32.SetFileTime(self.h, ctypes.byref(c) if created else None, None, ctypes.byref(m) if modified else None)

    def extents(self, vcn=0):
        """[(vcn, lcn sau None, număr)] de la vcn încolo."""
        out = []
        while True:
            raw, err = self.ioctl(0x90073, struct.pack("<q", vcn), 1 << 16, allow=(38,))
            if err == 38 or not raw:  # fără clustere de la vcn încolo
                return out
            count, start = struct.unpack_from("<I4xq", raw)
            for i in range(count):
                nxt, lcn = struct.unpack_from("<qq", raw, 16 + 16 * i)
                out.append((start, None if lcn == -1 else lcn, nxt - start))
                start = nxt
            if err != MORE_DATA:
                return out
            vcn = start


def open_volume(drive, access=READ | WRITE):
    return Handle("\\\\.\\" + drive[0] + ":", access)


def flush_volume(drive):
    """Trimite pe disc modificările ținute de Windows în memorie, ca să citim starea reală."""
    try:
        with open_volume(drive) as v:
            v.flush()
    except OSError:
        pass


def bitmap(drive):
    """Harta clusterelor ocupate, citită de la Windows: 1 bit de cluster."""
    parts, start = [], 0
    with open_volume(drive, READ) as v:
        while True:
            raw, err = v.ioctl(0x9006F, struct.pack("<q", start), 16 + (4 << 20))
            parts.append(raw[16:])
            if err != MORE_DATA:
                return b"".join(parts)
            start += (len(raw) - 16) * 8


def bitmap_part(drive, lcn, count):
    """(primul cluster, biți) pentru o porțiune din harta la zi."""
    with open_volume(drive, READ) as v:
        raw, _ = v.ioctl(0x9006F, struct.pack("<q", lcn), 16 + count // 8 + 9)
    return struct.unpack_from("<q", raw)[0], raw[16:]


def move_clusters(volume, file, vcn, lcn, count):
    volume.ioctl(0x90074, struct.pack("<QqqI4x", file.h, vcn, lcn, count))


def enable_privilege(name="SeManageVolumePrivilege"):
    token, luid = HANDLE(), ctypes.c_ulonglong()
    if not adv.OpenProcessToken(k32.GetCurrentProcess(), 0x28, ctypes.byref(token)):
        return False
    try:
        adv.LookupPrivilegeValueW(None, name, ctypes.byref(luid))
        data = struct.pack("<IQI", 1, luid.value, 2)
        ctypes.set_last_error(0)
        adv.AdjustTokenPrivileges(token, False, data, 0, None, None)
        return ctypes.get_last_error() == 0
    finally:
        k32.CloseHandle(token)


@dataclass
class Drive:
    letter: str          # „G:”
    fs: str
    label: str
    size: int
    free: int
    removable: bool
    hdd: bool | None     # None: discul nu spune
    trim: bool | None


def _property(handle, prop):
    """Un bit din IOCTL_STORAGE_QUERY_PROPERTY (7 = timp de căutare, 8 = TRIM)."""
    try:
        raw, _ = handle.ioctl(0x2D1400, struct.pack("<II4x", prop, 0), 16)
        return bool(raw[8])
    except (OSError, IndexError):
        return None


def drives():
    out = []
    mask = k32.GetLogicalDrives()
    for i in range(26):
        if not mask >> i & 1:
            continue
        letter = chr(65 + i) + ":"
        kind = k32.GetDriveTypeW(letter + "\\")
        if kind not in (2, 3):
            continue
        fs, label = ctypes.create_unicode_buffer(64), ctypes.create_unicode_buffer(261)
        if not k32.GetVolumeInformationW(letter + "\\", label, 261, None, None, None, fs, 64):
            continue
        free, total = ctypes.c_ulonglong(), ctypes.c_ulonglong()
        k32.GetDiskFreeSpaceExW(letter + "\\", None, ctypes.byref(total), ctypes.byref(free))
        seek = trim = None
        try:
            with open_volume(letter, 0) as v:
                seek, trim = _property(v, 7), _property(v, 8)
        except OSError:
            pass
        out.append(Drive(letter, fs.value, label.value, total.value, free.value, kind == 2, seek, trim))
    return out


def usn_records(drive, cancelled=lambda: False):
    """Jurnalul NTFS: (frn, parent, timp, motive, atribute, nume), de la cel mai vechi."""
    with open_volume(drive, READ) as v:
        raw, err = v.ioctl(0x900F4, b"", 80, allow=(1, 1178, 1179))
        if err in (1, 1178, 1179):
            return
        journal, usn = struct.unpack_from("<Qq", raw)
        while not cancelled():
            raw, _ = v.ioctl(0x900BB, struct.pack("<qIIQQQ", usn, 0xFFFFFFFF, 0, 0, 0, journal), 1 << 20)
            if len(raw) <= 8:
                return
            usn, pos = struct.unpack_from("<q", raw)[0], 8
            while pos + 60 <= len(raw):
                length, major = struct.unpack_from("<IH", raw, pos)
                if not length:
                    break
                if major == 2:
                    frn, parent, _, when, why, _, _, attrs, n, off = struct.unpack_from("<QQqqIIIIHH", raw, pos + 8)
                    name = raw[pos + off:pos + off + n].decode("utf-16-le", "replace")
                    yield frn, parent, when, why, attrs, name
                pos += length


def shadows(drive):
    """Căile copiilor shadow ale unui volum, cele mai noi primele."""
    script = ("$v=(Get-CimInstance Win32_Volume -Filter \"DriveLetter='%s'\").DeviceID;"
              "Get-CimInstance Win32_ShadowCopy | Where-Object VolumeName -eq $v | Sort-Object InstallDate -Descending |"
              " ForEach-Object DeviceObject" % drive)
    try:
        run = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, text=True,
                             timeout=60, creationflags=0x08000000)
        return [s.strip() for s in run.stdout.splitlines() if s.strip().startswith("\\\\?\\")]
    except (OSError, subprocess.SubprocessError):
        return []


def _scsi(disk, cdb, size):
    """O comandă care doar citește informații despre disc."""
    head = struct.pack("<HBBBBBBB3xII4xQI16s4x", 56, 0, 0, 0, 0, len(cdb), 32, 1, size, 10, 88, 56, cdb)
    raw, _ = disk.ioctl(0x4D004, head + bytes(32 + size), 88 + size)
    return raw[88:] if raw[2] == 0 else b""


def rotation(letter):
    """Rotații pe minut după disc; 1 = SSD, None = nu spune. Cere administrator."""
    try:
        with open_volume(letter, 0) as v:
            number = struct.unpack_from("<4xI", v.ioctl(0x2D1080, b"", 12)[0])[0]
        with Handle(f"\\\\.\\PhysicalDrive{number}", READ | WRITE) as disk:
            for cdb, size, at, order in ((b"\x12\x01\xb1\0\x40\0", 64, 4, ">H"),      # pagina SCSI B1h
                                         (b"\x85\x08\x0e" + bytes(3) + b"\x01" + bytes(7) + b"\xec\0", 512, 434, "<H")):
                try:
                    data = _scsi(disk, cdb, size)
                except OSError:
                    continue
                rate = struct.unpack_from(order, data, at)[0] if len(data) >= at + 2 else 0
                if rate == 1 or 0x400 < rate < 0xFFFF:
                    return rate
    except (OSError, struct.error):
        pass
    return None


def media_types(letters):
    """{„G:”: True pentru HDD, False pentru SSD} pentru discurile USB care nu răspund la întrebarea obișnuită."""
    return {x: rate > 1 for x in letters if (rate := rotation(x))}


def relaunch_as_admin(script, args=()):
    """Repornește aplicația cu drepturi de administrator. False dacă permisiunea e refuzată."""
    exe = sys.executable
    pythonw = os.path.join(os.path.dirname(exe), "pythonw.exe")
    exe = pythonw if os.path.exists(pythonw) else exe
    line = subprocess.list2cmdline([os.path.abspath(script), *args])
    return ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, line, os.path.dirname(os.path.abspath(script)), 1) > 32
