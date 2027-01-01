"""Șterge UN fișier dat explicit și îl recuperează din interfață, apoi compară SHA-256:
    python scripturi\\test_fisier.py "CALE" MĂRIME SHA256
Pornește doar dacă mărimea și hash-ul dinainte se potrivesc și dacă volumul e HDD fără TRIM.
Înainte de ștergere citește fișierul și direct din clustere; poziția lor (câteva numere) e scrisă pe C:,
ca recuperarea să fie posibilă și dacă înregistrarea MFT ar fi refolosită între timp."""
import hashlib
import json
import os
import sys
import tempfile
import time

from interfata import App
from core import content, recover, win
from core.model import OK, Deleted

path, size, sha = sys.argv[1], int(sys.argv[2]), sys.argv[3].lower()
letter, name = path[:2].upper(), os.path.basename(path)
app = App()
drive = next(d for d in win.drives() if d.letter == letter)
if drive.fs != "NTFS" or drive.trim or not (win.rotation(letter) or 0) > 1:
    raise SystemExit("Nu e un HDD NTFS fără TRIM; nu șterg nimic.")
st = os.stat(path)
with win.Handle(path, win.READ) as h:
    runs = [(l, n) for _, l, n in h.extents()]
entry = Deleted(letter, name, os.path.dirname(path), size, "mft", runs, state=OK)
read = content.volume(letter)
win.flush_volume(letter)
raw = hashlib.sha256()
for data in content.stream(entry, read):
    raw.update(data)
print("înainte: mărime", st.st_size, "bucăți", len(runs), "SHA-256 citit din clustere", raw.hexdigest())
if st.st_size != size or raw.hexdigest() != sha or recover.hash_file(path) != sha:
    raise SystemExit("Mărimea sau hash-ul nu se potrivesc; nu șterg nimic.")
with open(os.path.join(tempfile.gettempdir(), "recovery_harta.json"), "w") as fh:
    json.dump({"cale": path, "marime": size, "sha256": sha, "clustere": runs}, fh)

t = time.time()
os.remove(path)
print("ȘTERS; mai există:", os.path.exists(path), "| în Coș:",
      any(d.name == name for d in __import__("core.bin").bin.listing(letter)), flush=True)
app.scan(letter)
results = app.recover(name, "test_fisier")
if not os.path.exists(path):
    print("Interfața nu l-a refăcut; folosesc harta clusterelor")
    r = recover.recover(entry, [], read=read)
    print(r.ok, r.message, r.path)
print(f"de la ștergere la recuperare: {time.time() - t:.0f} s")
after = os.stat(path)
ok = after.st_size == size and recover.hash_file(path) == sha
print("după: mărime", after.st_size, "dată păstrată", after.st_mtime_ns // 1000 == st.st_mtime_ns // 1000, "SHA-256",
      recover.hash_file(path))
print("IDENTIC" if ok else "DIFERIT")
read.close()
app.w.close()
raise SystemExit(not ok)
