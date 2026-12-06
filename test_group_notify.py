#!/usr/bin/env python3
"""Kirim pesan percobaan notifikasi CWL ke grup (GROUP_TARGET).

Mengirim ulang format pesan start round 3 dan result round 2 sebagai TES,
dibangun dengan fungsi pesan produksi yang sama (build_start_message /
build_result_message) dari data live API + DB. Sengaja TIDAK memanggil
send_notification: tidak menyentuh tabel notifications, jadi tidak
menandai apa pun sebagai terkirim dan tidak mengganggu jadwal notifikasi
asli. Jalankan: venv/bin/python test_group_notify.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import monitor  # noqa: E402  (load .env + import coc/db/notify)
import coc  # noqa: E402
import db  # noqa: E402
import notify  # noqa: E402

GROUP = os.environ.get("GROUP_TARGET", "")
assert GROUP, "GROUP_TARGET kosong di .env"

client = coc.CocClient()
db.init_schema()

lg = client.get_leaguegroup(monitor.CLAN_TAG)
season = lg.get("season", "")
rounds = lg.get("rounds", [])
total = len(rounds)
clan_info = client.get_clan(monitor.CLAN_TAG) or {}
league_name = (clan_info.get("warLeague") or {}).get("name", "?")
label = monitor.season_label(season)


def our_war(round_no):
    tags = [t for t in rounds[round_no - 1].get("warTags", [])
            if t and t != "#0"]
    for tag in tags:
        w = client.get_war(tag)
        if not w:
            continue
        if monitor.CLAN_TAG in {w.get("clan", {}).get("tag"),
                                w.get("opponent", {}).get("tag")}:
            return w
    return None


# --- 1. CWL Selesai (round 2, vs KUDUZ TEAM) ---
war2 = our_war(2)
assert war2 and war2.get("state") == "warEnded", \
    "war round 2 tidak ditemukan / belum selesai"
result_text = monitor.build_result_message(league_name, label, 2, total, war2)
test_result = ("🔧 [TES] Pesan percobaan — format notifikasi CWL Selesai "
               "(tes kirim ke grup, bukan notifikasi asli):\n\n" + result_text)
resp1 = notify.send_whatsapp(test_result, number=GROUP)
print("RESULT round 2 -> grup:", resp1.get("key", {}).get("id"),
      resp1.get("status"))
print("----- ISI PESAN RESULT -----")
print(test_result)
print("----------------------------")

# --- 2. CWL Dimulai (round 3, vs blink) ---
war3 = our_war(3)
assert war3 and war3.get("state") == "inWar", \
    "war round 3 tidak ditemukan / bukan inWar"
ours3, _opp3 = monitor.sides(war3)
standings = db.standings_rows(season)
rank = rank_total = rank_stars = None
for i, r in enumerate(standings, start=1):
    if r["clan_tag"] == monitor.CLAN_TAG:
        rank, rank_total, rank_stars = i, len(standings), r["stars"]
        break
transfers = monitor.compute_transfers(season, 3, ours3.get("members", []))
start_text = monitor.build_start_message(
    league_name, label, 3, total, war3, rank, rank_total, rank_stars,
    transfers)
test_start = ("🔧 [TES] Pesan percobaan — format notifikasi CWL Dimulai "
              "(tes kirim ke grup, bukan notifikasi asli):\n\n" + start_text)
resp2 = notify.send_whatsapp(test_start, number=GROUP)
print("START round 3 -> grup:", resp2.get("key", {}).get("id"),
      resp2.get("status"))
print("----- ISI PESAN START -----")
print(test_start)
print("---------------------------")
print("SELESAI: 2 pesan tes terkirim ke grup.")
