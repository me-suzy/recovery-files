import io
import os
import struct
import zipfile

import pytest

from core import bin as recycle
from core import carve, content, fat, forget, ntfs, recover, scan, why
from core.model import BIN, LOST, OK, PARTIAL, UNSURE, Deleted, foreign, judge, used_count

CL = 4096


def attr(kind, value=b"", runs=None, size=0, valid=None, first=0, unit=0):
    if runs is None:
        body = struct.pack("<IIBBHHHIHH", kind, 0, 0, 0, 24, 0, 0, len(value), 24, 0) + value
    else:
        body = struct.pack("<IIBBHHHQQHHIQQQ", kind, 0, 1, 0, 64, 1 if unit else 0, 0, first, 0, 64, unit, 0,
                           size, size, size if valid is None else valid) + runs
    body = body.ljust(len(body) + 7 & ~7, b"\0")
    return body[:4] + struct.pack("<I", len(body)) + body[8:]


def name_attr(name, parent, space=1):
    raw = name.encode("utf-16-le")
    return attr(0x30, struct.pack("<Q56xBB", parent, len(raw) // 2, space) + raw)


def record(attrs, seq=2, flags=0, lsn=100, base=0):
    body = b"".join(attrs) + b"\xff\xff\xff\xff"
    rec = bytearray((b"FILE" + struct.pack("<HHQHHHHIIQHHI", 48, 3, lsn, seq, 1, 56, flags, 56 + len(body), 1024, base,
                                           0, 0, 0)).ljust(56, b"\0") + body).ljust(1024, b"\0")
    rec = bytearray(rec)
    rec[48:50] = b"\x07\x00"
    for i in (1, 2):
        rec[48 + 2 * i:50 + 2 * i] = rec[512 * i - 2:512 * i]
        rec[512 * i - 2:512 * i] = b"\x07\x00"
    return bytes(rec)


def runlist(*runs):
    out, prev = b"", 0
    for lcn, n in runs:
        if lcn is None:
            out += b"\x04" + struct.pack("<I", n)
        else:
            out += b"\x44" + struct.pack("<Ii", n, lcn - prev)
            prev = lcn
    return out + b"\0"


def volume(records, total=4096):
    """O imagine NTFS mică: sector de pornire, MFT la clusterul 4."""
    img = bytearray(total * CL)
    img[3:7] = b"NTFS"
    struct.pack_into("<HB", img, 11, 512, 8)
    struct.pack_into("<QQ", img, 40, total * 8, 4)
    img[64] = 0xF6
    count = max(records) + 1
    clusters = -(-count * 1024 // CL)
    records[0] = record([attr(0x80, runs=runlist((4, clusters)), size=count * 1024)], 1, 1)
    for i, r in records.items():
        img[4 * CL + i * 1024:4 * CL + (i + 1) * 1024] = r
    return img


def reader(img):
    return lambda pos, n: bytes(img[pos:pos + n])


def ref(num, seq):
    return num | seq << 48


def test_runs_and_fixup():
    assert ntfs.decode_runs(runlist((100, 5), (None, 3), (50, 2))) == [(100, 5), (None, 3), (50, 2)]
    with pytest.raises(ValueError):
        ntfs.decode_runs(b"\x88\x01")
    good = record([])
    assert ntfs.fixup(good)
    torn = bytearray(good)
    torn[1022] ^= 1
    assert ntfs.fixup(bytes(torn)) is None


def test_scan_ntfs():
    img = volume({
        5: record([name_attr(".", ref(5, 5))], 5, 3),
        30: record([name_attr("Poze", ref(5, 5))], 3, 3),
        31: record([name_attr("vechi", ref(30, 3))], 9, 2),            # folder șters
        32: record([name_attr("viu.txt", ref(30, 3)), attr(0x80, b"x")], 1, 1),
        33: record([name_attr("a.pdf", ref(30, 3)), attr(0x80, runs=runlist((500, 2)), size=5000)], 2, 0, 300),
        34: record([name_attr("mic.txt", ref(31, 8)), attr(0x80, b"salut")], 2, 0, 200),
        35: record([name_attr("orfan.txt", ref(30, 1)), attr(0x80, b"?")], 2),
        36: record([name_attr("LUNG~1.BIN", ref(5, 5), 2), name_attr("lung nume.bin", ref(5, 5), 1)], 2),
        37: record([attr(0x80, runs=runlist((700, 4)), size=3 * CL)], 2, 0, 1, ref(36, 1)),   # extensie
        38: record([name_attr("rupt.bin", ref(5, 5)), attr(0x80, runs=runlist((800, 1)), size=3 * CL)], 2),
    })
    img[500 * CL:500 * CL + 5000] = b"%PDF" + b"z" * 4996
    read = reader(img)
    _, items, _ = ntfs.scan(read, "G:")
    got = {d.name: d for d in items}
    assert set(got) == {"a.pdf", "mic.txt", "orfan.txt", "lung nume.bin", "rupt.bin"}
    assert got["a.pdf"].folder == "G:\\Poze" and got["a.pdf"].runs == [(500, 2)]
    assert got["a.pdf"].frn == ref(33, 1)
    assert b"".join(content.stream(got["a.pdf"], read)) == b"%PDF" + b"z" * 4996
    assert got["mic.txt"].folder == "G:\\Poze\\vechi" and b"".join(content.stream(got["mic.txt"], read)) == b"salut"
    assert got["orfan.txt"].folder == ""
    assert got["lung nume.bin"].runs == [(700, 4)] and got["lung nume.bin"].size == 3 * CL
    assert got["rupt.bin"].state == LOST


def entry(name, runs, lsn=1, size=None, **kw):
    return Deleted("G:", name, "G:\\", sum(n for _, n in runs) * CL if size is None else size, "mft", runs, lsn=lsn,
                   **kw)


def test_states_follow_bitmap_and_order():
    bits = bytearray(100)
    bits[2] = 0xFF                                                  # clusterele 16..23 sunt ocupate
    a, b, c, d = (entry("a", [(0, 8)], 1), entry("b", [(4, 8)], 2), entry("c", [(16, 4)], 3),
                  entry("d", [(40, 8)], 4))
    judge([a, b, c, d], bytes(bits), False)
    assert (a.state, a.good) == (PARTIAL, 0.5)                      # b a fost scris peste a
    assert b.state == UNSURE and c.state == LOST and d.state == UNSURE
    assert foreign(a, [a, b, c, d], bytes(bits)) == [(4, 4)]
    assert foreign(b, [a, b, c, d], bytes(bits)) == []
    assert foreign(entry("e", [(14, 4), (30, 2)], 9), [], bytes(bits)) == [(2, 2)]
    e = entry("e", [(60, 1)])
    judge([e], bytes(bits), True)
    assert e.state == UNSURE
    assert used_count(bytes(bits), 15, 3) == 2


def test_only_verified_is_recoverable():
    img = bytearray(64 * CL)
    img[:4], img[CL:CL + 4], img[3 * CL:3 * CL + 4] = b"%PDF", b"alta", b"text"
    items = [entry("bun.pdf", [(0, 1)], 1), entry("rau.pdf", [(1, 1)], 2), entry("gol.pdf", [(2, 1)], 3),
             entry("a.txt", [(3, 1)], 4)]
    judge(items, bytes(8), False)
    scan.check_heads(items, reader(img), False)
    assert [d.state for d in items] == [OK, LOST, LOST, UNSURE]


def test_remembered_after_record_reuse():
    a, b, c = entry("a", [(1, 1)]), entry("b", [(2, 1)]), entry("c", [(3, 1)])
    a.frn, b.frn, c.frn, b.state = 1, 2, 3, "Recuperat"
    now = entry("c", [(3, 1)])
    now.frn = 3
    assert scan.remembered([now], [a, b, c]) == [a]


def test_traces_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(scan, "TRACES", str(tmp_path / "urme"))
    a, b = entry("ș.pdf", [(5, 2), (None, 1)], 7), entry("pierdut", [(9, 1)])
    a.frn, b.state = ref(33, 1), LOST
    scan.save_traces(77, [a, b])
    c, = scan.load_traces(77, "H:")
    assert (c.name, c.folder, c.runs, c.lsn, c.frn, c.size) == ("ș.pdf", "H:\\", a.runs, 7, a.frn, a.size)
    assert scan.load_traces(78, "H:") == []
    (tmp_path / "urme" / f"{77:016x}.json").write_text("[[1]]")
    assert scan.load_traces(77, "H:") == []


def test_stream_valid_length_holes_and_lost():
    img = bytearray(b"a" * CL + b"b" * CL + b"c" * CL)
    d = entry("x", [(2, 1), (None, 1), (0, 1)], size=3 * CL - 10, valid=2 * CL + 5)
    out = b"".join(content.stream(d, reader(img)))
    assert out == b"c" * CL + bytes(CL) + b"a" * 5 + bytes(CL - 15)
    assert b"".join(content.stream(d, reader(img), [(0, 1)]))[:CL] == bytes(CL)


def test_check_head():
    d = entry("a.pdf", [(0, 1)])
    assert content.check_head(d, b"%PDF-1.7" + b"x" * 600) is True
    assert content.check_head(d, b"altceva" * 100) is False
    assert content.check_head(entry("a.xyz", [(0, 1)]), b"altceva") is None
    assert content.check_head(entry("a.xyz", [(0, 1)]), bytes(4096)) is False


def info_file(path, size=10, when=5):
    raw = (path + "\0").encode("utf-16-le")
    return struct.pack("<qqqI", 2, size, when, len(raw) // 2) + raw


def test_bin_info_and_emptied_names():
    assert recycle.parse_info(info_file("G:\\a\\ș.pdf")) == ("G:\\a\\ș.pdf", 10, 5)
    old = struct.pack("<qqq", 1, 7, 9) + "G:\\b.txt".encode("utf-16-le").ljust(520, b"\0")
    assert recycle.parse_info(old) == ("G:\\b.txt", 7, 9)
    assert recycle.parse_info(b"scurt") is None
    bin_dir = "G:\\$Recycle.Bin\\S-1"

    def d(name, folder=bin_dir, resident=None):
        return Deleted("G:", name, folder, 1, "mft", resident=resident)
    out = recycle.rename_emptied([d("$IABC123.pdf", resident=info_file("G:\\x\\carte.pdf")), d("$RABC123.pdf"),
                                  d("$IDIR999", resident=info_file("G:\\poze")), d("1.jpg", bin_dir + "\\$RDIR999\\vara"),
                                  d("liber.txt", "G:\\")])
    assert [(x.folder, x.name) for x in out] == [("G:\\x", "carte.pdf"), ("G:\\poze\\vara", "1.jpg"),
                                                 ("G:\\", "liber.txt")]


def test_empty_refuses_anything_but_one_drive():
    for wrong in ("", "G", "G:\\", "G:\\x", None):
        with pytest.raises((ValueError, TypeError)):
            recycle.empty(wrong)


def test_forget_deletes_only_bin_items(tmp_path, monkeypatch):
    monkeypatch.setattr(scan, "TRACES", str(tmp_path / "urme"))
    live = tmp_path / "viu.txt"
    live.write_text("x")
    d = Deleted("C:", "viu.txt", "C:\\", 1, "cos", state=BIN, path=str(live))
    done, failed = forget.delete([d])
    assert not done and len(failed) == 1 and live.exists()
    trace = entry("a", [(1, 1)], 7)
    trace.drive, trace.frn = "C:", 5
    assert forget.delete([trace]) == ([trace], [])
    assert forget.key(trace) in forget.hidden("C:")
    trace.frn = 6                                                    # o ștergere nouă apare din nou
    assert forget.key(trace) not in forget.hidden("C:")
    forget.show_again("C:")
    assert forget.hidden("C:") == set()


def test_journal_adds_dates_and_lost_names():
    kept = entry("a.txt", [(1, 1)])
    kept.frn = ref(33, 1)
    close = 0x80000000
    out = scan.add_journal([kept], [
        (ref(33, 1), ref(5, 5), 111, 0x200 | close, 32, "a.txt"),
        (ref(40, 1), ref(5, 5), 112, 0x1000, 32, "b.pdf"),
        (ref(40, 1), ref(6, 1), 112, 0x2000, 32, "$RZZZZZZ.pdf"),
        (ref(40, 1), ref(6, 1), 113, 0x200 | close, 32, "$RZZZZZZ.pdf"),
        (ref(41, 1), ref(5, 5), 114, 0x100 | close, 32, "viu.txt"),
    ], {}, "G:")
    assert kept.deleted == 111
    assert [(d.folder, d.name, d.deleted, d.state) for d in out[1:]] == [("G:\\", "b.pdf", 113, LOST)]


def test_why_counts():
    close = 0x80000000
    assert why.journal([(1, 5, 10, 0x2000, 32, "$RABCDEF.pdf"), (2, 5, 11, 0x200 | close, 32, "direct.pdf"),
                        (3, 5, 12, 0x200 | close, 32, "x.tmp"), (4, 5, 13, 0x200 | close, 32, "$RQWERTY.jpg"),
                        ]) == (1, [(11, "direct.pdf")], 1)


def test_fat32_deleted_with_zeroed_high_word():
    spc, reserved, clusters = 1, 32, 70000
    fat_sectors = -(-(clusters + 2) * 4 // 512)
    heap = reserved + 2 * fat_sectors
    img = bytearray((heap + clusters) * 512)
    struct.pack_into("<HBHB", img, 11, 512, spc, reserved, 2)
    struct.pack_into("<II", img, 32, heap + clusters, fat_sectors)
    struct.pack_into("<I", img, 44, 2)
    img[82:90] = b"FAT32   "
    table = reserved * 512
    struct.pack_into("<III", img, table, 0x0FFFFFF8, 0x0FFFFFFF, 0x0FFFFFFF)
    base = (heap - 2) * 512
    first, data = 65536 + 100, b"%PDF" + os.urandom(1500)
    img[base + first * 512:base + first * 512 + len(data)] = data
    struct.pack_into("<I", img, table + 100 * 4, 0x0FFFFFFF)           # varianta joasă e ocupată
    long = "raport.pdf\0".encode("utf-16-le").ljust(26, b"\xff")
    lfn = b"\xe5" + long[:10] + b"\x0f\0\0" + long[10:22] + b"\0\0" + long[22:26]
    short = b"\xe5APORT  PDF" + b"\x20" + bytes(8) + struct.pack("<HHHHI", 0, 0, 0x5A21, 100, len(data))
    img[base + 2 * 512:base + 2 * 512 + 64] = lfn + short
    read = reader(img)
    d, = fat.Fat(read, "F:").scan()
    assert (d.name, d.state, d.runs) == ("raport.pdf", OK, [(first, 3)])
    assert b"".join(content.stream(d, read)) == data


def test_exfat_deleted():
    clusters, heap, fat_at = 300, 64, 24
    img = bytearray((heap + clusters * 8) * 512)
    img[3:11] = b"EXFAT   "
    struct.pack_into("<5I", img, 80, fat_at, 8, heap, clusters, 4)
    img[108], img[109] = 9, 3
    struct.pack_into("<I", img, fat_at * 512 + 16, 0xFFFFFFFF)
    base = heap * 512 - 2 * CL
    img[base + 2 * CL] = 0b111                                       # harta: clusterele 2..4 ocupate
    data = b"\x89PNG" + os.urandom(6000)
    img[base + 50 * CL:base + 50 * CL + len(data)] = data
    name = "poză.png".encode("utf-16-le")
    root = (b"\x81" + bytes(19) + struct.pack("<IQ", 2, 38)
            + b"\x05\x02" + struct.pack("<HH", 0, 32) + bytes(26)
            + b"\x40\x03\0" + bytes([len(name) // 2]) + bytes(16) + struct.pack("<IQ", 50, len(data))
            + b"\x41\0" + name.ljust(30, b"\0"))
    img[base + 4 * CL:base + 4 * CL + len(root)] = root
    read = reader(img)
    d, = fat.Fat(read, "F:").scan()
    assert (d.name, d.state, d.runs) == ("poză.png", OK, [(50, 2)])
    assert b"".join(content.stream(d, read)) == data


def _png():
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + b"CRCC"
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", bytes(13)) + chunk(b"IDAT", os.urandom(9000)) + chunk(b"IEND", b"")


def _docx():
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("word/document.xml", os.urandom(3000))
    return out.getvalue()


def _pdf():
    body = b"%PDF-1.4\n" + os.urandom(20000).replace(b"%", b"x")
    return body + b"startxref\n100\n%%EOF\n"


def test_carving():
    mp4 = struct.pack(">I4s8x", 16, b"ftyp") + struct.pack(">I4s", 5008, b"mdat") + b"v" * 5000 + \
        struct.pack(">I4s", 108, b"moov") + b"m" * 100
    jpg = b"\xff\xd8\xff\xe0\x00\x10" + bytes(14) + b"\xff\xda\x00\x04ab" + b"\x12\xff\x00\xff\xd0" * 900 + b"\xff\xd9"
    files = {10: ("png", _png()), 20: ("docx", _docx()), 30: ("pdf", _pdf()), 50: ("mp4", mp4), 60: ("jpg", jpg)}
    img = bytearray(100 * CL)
    for at, (_, data) in files.items():
        img[at * CL:at * CL + len(data)] = data
    bits = bytearray(13)
    bits[0] = 0xFF
    bits[11] = 0xF0
    assert list(carve.free_regions(bytes(bits), 100)) == [(8, 84), (96, 4)]
    found = carve.scan(reader(img), "G:", CL, carve.free_regions(bytes(bits), 100), known=[60])
    assert {d.runs[0][0]: (d.ext[1:], d.size) for d in found} == \
        {at: (ext, len(data)) for at, (ext, data) in files.items() if at != 60}
    assert carve.measure("jpg", carve.Window(reader(img), 60 * CL, 20 * CL)) == ("jpg", len(jpg))


class FakeBitmap(recover.Space):
    def __init__(self, bits):
        self.bits, self.cursor, self.live = bytearray(bits), 0, {}

    def refresh(self, at, n):
        busy = [i for i in range(at, at + n) if i in self.live]
        for i in busy:
            self.bits[i] |= self.live[i]
        return not busy


def test_space_avoids_marked():
    busy = FakeBitmap(bytes(4))
    busy.live = {0: 1, 1: 128}
    assert busy.take(8) == (16, 8)                                   # ocupat între timp: îl ocolește
    s = FakeBitmap(bytes(4))
    s.mark(3, 10)
    lcn, n = s.take(8)
    assert lcn == 16 and n == 8
    assert s.take(64) == (24, 8)
    with pytest.raises(recover.Refused):
        s.take(8)
    s.mark(3, 21, False)
    assert bytes(s.bits) == b"\x00\x00\x00\xff"


def test_lznt1_roundtrip():
    import ctypes
    nt = ctypes.windll.ntdll
    a, b = ctypes.c_ulong(), ctypes.c_ulong()
    nt.RtlGetCompressionWorkSpaceSize(2, ctypes.byref(a), ctypes.byref(b))
    plain = b"text repetat " * 5000
    plain = plain[:16 * CL]
    out, got = ctypes.create_string_buffer(70000), ctypes.c_ulong()
    assert nt.RtlCompressBuffer(2, plain, len(plain), out, 70000, 4096, ctypes.byref(got),
                                ctypes.create_string_buffer(a.value)) == 0
    need = -(-got.value // CL)
    img = bytearray(64 * CL)
    img[5 * CL:5 * CL + got.value] = out.raw[:got.value]
    d = entry("c.txt", [(5, need), (None, 16 - need)], size=len(plain) - 7)
    d.unit = 16
    assert b"".join(content.stream(d, reader(img))) == plain[:-7]


def test_free_name(tmp_path):
    (tmp_path / "a.pdf").write_bytes(b"1")
    assert recover.free_name(str(tmp_path), "a.pdf").endswith("a (recuperat).pdf")


def test_window_filters():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt5.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from ui.window import MainWindow
    w = MainWindow()
    a, b, c = entry("Vacanță.PDF", [(1, 1)]), entry("poza.jpg", [(2, 1)]), entry("x.pdf", [(3, 1)])
    c.state = LOST
    w.model.all = [a, b, c]
    w.apply_filters()
    assert set(w.model.rows) == {a, b}
    w.search.setText("vacanță pdf")
    w.apply_filters()
    assert w.model.rows == [a]
    w.search.clear()
    w.type_box.setCurrentText("Documente")
    w.hide_lost.setChecked(False)
    assert set(w.model.rows) == {a, c}
    w.age_box.setCurrentText("Ultimele 7 zile")
    assert not w.model.rows
    w.close()
    app.processEvents()
