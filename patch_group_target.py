#!/usr/bin/env python3
"""Tambah rule notifikasi COC-BOT: tujuan default = GROUP_TARGET (grup WA)
bila diisi di .env, fallback ke WA_TARGET (DM) bila kosong.
Dipakai di notify.py (default pengiriman) dan monitor.py (target tercatat
di tabel notifications)."""
import sys


def patch(path, old, new):
    s = open(path, encoding="utf-8").read()
    if old not in s:
        print("POLA TIDAK DITEMUKAN di " + path + ": " + old)
        sys.exit(1)
    open(path, "w", encoding="utf-8").write(s.replace(old, new, 1))
    print("patched " + path)


patch("notify.py",
      '    number = number or os.environ.get("WA_TARGET", "")',
      '    # Tujuan default: grup (GROUP_TARGET) bila diisi, kalau tidak DM (WA_TARGET).\n'
      '    number = number or os.environ.get("GROUP_TARGET", "") or os.environ.get("WA_TARGET", "")')
patch("monitor.py",
      'WA_TARGET = os.environ.get("WA_TARGET", "")',
      'WA_TARGET = os.environ.get("GROUP_TARGET", "") or os.environ.get("WA_TARGET", "")')
print("OK")
