"""Tipul discurilor: rotații raportate și timpul de căutare măsurat. Doar citește. Cere administrator."""
import os
import random
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import content, win

for d in win.drives():
    read, times = content.volume(d.letter), []
    for _ in range(60):
        pos = random.randrange(d.size >> 12) << 12
        t = time.perf_counter()
        read(pos, 4096)
        times.append((time.perf_counter() - t) * 1000)
    print(d.letter, d.fs, "TRIM:", d.trim, "| rotații/min:", win.rotation(d.letter), "| căutare mediană: %.1f ms" % sorted(times)[30])
    read.close()
