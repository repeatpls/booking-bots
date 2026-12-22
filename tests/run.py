# -*- coding: utf-8 -*-
"""Усі тести поспіль: python3 tests/run.py. Мережа, Telegram і Google не потрібні."""
import glob
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
good = total = 0
bad = []
for path in sorted(glob.glob(os.path.join(HERE, "test_*.py"))):
    name = os.path.basename(path)
    r = subprocess.run([sys.executable, "-B", path], capture_output=True, text=True, timeout=180)
    m = re.findall(r"(\d+) з (\d+)", r.stdout)
    if m:
        good, total = good + int(m[-1][0]), total + int(m[-1][1])
    if r.returncode:
        bad.append(name)
        print("ПАДІННЯ %s\n%s" % (name, "\n".join((r.stdout + r.stderr).splitlines()[-15:])))
    else:
        print("OK      %s %s" % (name, "%s з %s" % m[-1] if m else ""))
print("\n%d з %d перевірок, файлів із помилками: %d" % (good, total, len(bad)))
sys.exit(1 if bad else 0)
