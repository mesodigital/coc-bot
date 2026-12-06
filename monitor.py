#!/usr/bin/env python3
"""Monitor CWL CP Clan di server A5.

Polling API CoC tiap POLL_SECONDS, simpan status di Postgres (cocbot),
kirim 3 notifikasi WhatsApp via Evolution API per round:
  1. war mulai            -> detail lawan + posisi klasemen + transfer pemain
  2. H-2 jam sebelum akhir -> daftar peserta yang belum attack
  3. war selesai          -> skor + yang tidak attack + attack 0-1 bintang

Semua pengiriman dicatat di tabel notifications (anti-dobel, tahan restart).
Jalan: venv/bin/python monitor.py   (atau via systemd coc-bot.service)
"""
import argparse
import logging
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from logging.handlers import RotatingFileHandler
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def load_dotenv(path):
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))


load_dotenv(os.path.join(HERE, ".env"))

import coc          # noqa: E402
import db           # noqa: E402
import notify       # noqa: E402

WIB = ZoneInfo("Asia/Jakarta")
DAYS = ["Sen", "Sel", "Rab", "Kam", "Jum", "Sab", "Min"]
MONTHS = ["Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu",
          "Sep", "Okt", "Nov", "Des"]
MONTHS_FULL = ["Januari", "Februari", "Maret", "April", "Mei", "Juni",
               "Juli", "Agustus", "September", "Oktober", "November",
               "Desember"]

CLAN_TAG = os.environ.get("CLAN_TAG", "#2RVG8U0J0")
POLL_SECONDS = int(os.environ.get("POLL_SECONDS", "600"))
REMINDER_HOURS = float(os.environ.get("REMINDER_HOURS_BEFORE_END", "2"))
WA_TARGET = os.environ.get("GROUP_TARGET", "") or os.environ.get("WA_TARGET", "")

log = logging.getLogger("coc-bot")

# ---------------------------------------------------------------- waktu ---


def parse_api_time(s):
    """'20261202T105301.000Z' -> datetime WIB."""
    if not s:
        return None
    for fmt in ("%Y%m%dT%H%M%S.%fZ", "%Y%m%dT%H%M%SZ"):
        try:
            return datetime.strptime(s, fmt).replace(
                tzinfo=timezone.utc).astimezone(WIB)
        except ValueError:
            continue
    return None


def fmt_time(dt):
    if not dt:
        return "-"
    return "%s, %d %s %02d.%02d WIB" % (
        DAYS[dt.weekday()], dt.day, MONTHS[dt.month - 1], dt.hour, dt.minute)


def fmt_pct(x):
    if x is None:
        return "-"
    return ("%.1f" % x).replace(".", ",") + "%"


def season_label(season):
    try:
        y, m, _ = season.split("-")
        return "%s %s" % (MONTHS_FULL[int(m) - 1], y)
    except Exception:  # noqa: BLE001
        return season


def sides(war):
    """(klan kita, lawan) — posisi clan/opponent di payload bisa tertukar."""
    if war.get("clan", {}).get("tag") == CLAN_TAG:
        return war["clan"], war["opponent"]
    return war["opponent"], war["clan"]


# ------------------------------------------------------------- pesan ---


def build_start_message(league_name, label, round_no, total_rounds, war,
                        rank, rank_total, rank_stars, transfers):
    ours, opp = sides(war)
    lines = [
        "⚔️ CWL Dimulai — Round %d/%d" % (round_no, total_rounds),
        "🏆 %s • %s" % (league_name, label),
        "",
        "%s (Lv %s) vs %s (Lv %s)" % (
            ours["name"], ours.get("clanLevel"),
            opp["name"], opp.get("clanLevel")),
        "👥 %s vs %s" % (war.get("teamSize"), war.get("teamSize")),
    ]
    if rank:
        lines.append("📊 Klasemen: peringkat %d dari %d (%d⭐)"
                     % (rank, rank_total, rank_stars))
    else:
        lines.append("📊 Klasemen: belum terbentuk — round pertama")
    lines.append("🕐 Battle: %s – %s" % (
        fmt_time(parse_api_time(war.get("startTime"))),
        fmt_time(parse_api_time(war.get("endTime")))))
    if transfers is not None:
        out_names, in_names = transfers
        lines += ["", "🔄 Transfer pemain:"]
        if out_names or in_names:
            if out_names:
                lines.append("Keluar: " + ", ".join(
                    "%s (TH%d)" % (n, th) for n, th in out_names))
            if in_names:
                lines.append("Masuk: " + ", ".join(
                    "%s (TH%d)" % (n, th) for n, th in in_names))
        else:
            lines.append("Tidak ada perubahan.")
    return "\n".join(lines)


def build_reminder_message(round_no, total_rounds, war, missing, end_time):
    ours, opp = sides(war)
    now = datetime.now(WIB)
    mins = max(0, int((end_time - now).total_seconds() // 60))
    if mins >= 60:
        when = "%d jam" % (mins // 60)
        if mins % 60 >= 15:
            when += " %d menit" % (mins % 60)
    else:
        when = "%d menit" % mins
    lines = [
        "⏰ CWL Round %d/%d — %s lagi berakhir!" % (
            round_no, total_rounds, when),
        "%s vs %s" % (ours["name"], opp["name"]),
        "",
        "Belum attack (%d orang):" % len(missing),
    ]
    for m in missing:
        lines.append("• %s (TH%d)" % (m["name"], m.get("townhallLevel")))
    lines += ["", "Segera attack sebelum %s!" % fmt_time(end_time)]
    return "\n".join(lines)


def build_result_message(league_name, label, round_no, total_rounds, war):
    ours, opp = sides(war)
    our_stars = ours.get("stars", 0)
    opp_stars = opp.get("stars", 0)
    if our_stars > opp_stars:
        result = "MENANG ✅"
    elif our_stars < opp_stars:
        result = "KALAH ❌"
    else:
        result = "SERI 🤝"
    team = war.get("teamSize")
    lines = [
        "🏆 CWL Selesai — Round %d/%d" % (round_no, total_rounds),
        "🏆 %s • %s" % (league_name, label),
        "",
        "%s %d⭐ (%s) vs %s %d⭐ (%s)" % (
            ours["name"], our_stars, fmt_pct(ours.get("destructionPercentage")),
            opp["name"], opp_stars, fmt_pct(opp.get("destructionPercentage"))),
        "Serangan: %d/%d vs %d/%d" % (
            ours.get("attacks", 0), team, opp.get("attacks", 0), team),
        "Hasil: %s" % result,
    ]
    members = ours.get("members", [])
    no_attack = [m for m in members if not m.get("attacks")]
    low = []
    for m in members:
        atks = m.get("attacks") or []
        if atks and atks[0].get("stars", 0) <= 1:
            low.append((m, atks[0]))
    lines += ["", "❌ Tidak attack (%d orang):" % len(no_attack)]
    if no_attack:
        for m in no_attack:
            lines.append("• %s (TH%d)" % (m["name"], m.get("townhallLevel")))
    else:
        lines.append("Tidak ada — semua sudah attack.")
    lines += ["", "⚠️ Attack 0–1 bintang (%d orang):" % len(low)]
    if low:
        for m, a in low:
            lines.append("• %s (TH%d) — ⭐%d (%s)" % (
                m["name"], m.get("townhallLevel"), a.get("stars", 0),
                fmt_pct(a.get("destructionPercentage"))))
    else:
        lines.append("Tidak ada.")
    return "\n".join(lines)


# --------------------------------------------------------- pengiriman ---


def send_notification(kind, round_id, text, trigger_time, dry_run=False):
    """Kirim sekali; kalau sudah pernah terkirim untuk round+kind, skip.

    Kalau notifikasi terlambat >15 menit dari waktu pemicunya (misal A5
    sempat mati), tambahkan catatan keterlambatan di akhir pesan.
    """
    if db.is_notified(round_id, kind):
        log.info("Notifikasi %s round_id=%s sudah terkirim, skip.",
                 kind, round_id)
        return False
    if (trigger_time is not None
            and datetime.now(WIB) > trigger_time + timedelta(minutes=15)):
        text += ("\n\nℹ️ Notifikasi ini terlambat "
                 "(A5 sempat mati/restart).")
    if dry_run:
        print("----- DRY RUN [%s] -----" % kind)
        print(text)
        print("------------------------")
        return True
    try:
        resp = notify.send_whatsapp(text)
    except Exception as exc:  # noqa: BLE001 - retry di cycle berikut
        log.error("Gagal kirim notifikasi %s: %s", kind, exc)
        return False
    log.info("Notifikasi %s terkirim: %s", kind, resp)
    db.mark_notified(round_id, kind, WA_TARGET, text)
    return True


# ------------------------------------------------------------- siklus ---


def store_round_results(client, season, round_no, war_tags):
    """Simpan hasil semua war di satu round (kedua sisi tiap war)."""
    for tag in war_tags:
        if not tag or tag == "#0":
            continue
        war = client.get_war(tag)
        if not war or war.get("state") != "warEnded":
            continue
        for side in (war.get("clan", {}), war.get("opponent", {})):
            db.save_war_result(
                season, round_no, tag, side.get("tag"), side.get("name"),
                side.get("stars", 0), side.get("destructionPercentage"),
                side.get("attacks", 0))


def compute_transfers(season, round_no, current_members):
    """(keluar, masuk) vs roster round sebelumnya; None untuk round 1."""
    if round_no <= 1:
        return None
    prev_row = db.get_round(season, round_no - 1)
    if not prev_row:
        return None
    prev = {(r["player_tag"]): (r["player_name"], r["town_hall"])
            for r in db.get_roster(prev_row["id"])}
    curr = {(m.get("tag")): (m.get("name"), m.get("townhallLevel"))
            for m in current_members}
    out = [prev[t] for t in prev if t not in curr]
    inn = [curr[t] for t in curr if t not in prev]
    return (sorted(out), sorted(inn))


def run_cycle(client, dry_run=False):
    lg = client.get_leaguegroup(CLAN_TAG)
    if lg is None:
        log.info("Klan sedang tidak ikut CWL (leaguegroup 404).")
        return
    season = lg.get("season", "")
    rounds = lg.get("rounds", [])
    total_rounds = len(rounds)
    if not season or not rounds:
        log.info("Leaguegroup kosong untuk musim ini.")
        return
    clan_info = client.get_clan(CLAN_TAG) or {}
    league = clan_info.get("warLeague") or {}
    league_name = league.get("name", "?")
    league_id = league.get("id")
    db.upsert_season(season, league_id, league_name, lg.get("state"))
    label = season_label(season)

    # Round aktif = round pertama (berurutan) yang war-nya belum selesai
    # (atau selesai tapi hasil belum dikirim).
    current = None
    for idx, rnd in enumerate(rounds, start=1):
        tags = [t for t in rnd.get("warTags", []) if t and t != "#0"]
        if not tags:
            continue
        row = db.get_round(season, idx)
        if row and row["state"] == "warEnded" \
                and db.is_notified(row["id"], "result"):
            continue
        current = (idx, tags)
        break
    if current is None:
        log.info("Semua round musim %s selesai.", season)
        return
    round_no, war_tags = current

    # Backfill hasil round-round sebelumnya yang kelewat saat monitor mati.
    for prev_no in range(1, round_no):
        prev_tags = [t for t in rounds[prev_no - 1].get("warTags", [])
                     if t and t != "#0"]
        if prev_tags and not db.has_war_results(season, prev_no):
            log.info("Backfill hasil round %d...", prev_no)
            store_round_results(client, season, prev_no, prev_tags)

    # Cari war klan kita di round ini (bisa di sisi clan atau opponent).
    # Payload war tidak selalu membawa field "tag", jadi pegang tag yang
    # dipakai untuk fetch sebagai identitas war.
    row = db.get_round(season, round_no)
    war = None
    war_tag = None
    if row and row["war_tag"]:
        war = client.get_war(row["war_tag"])
        war_tag = row["war_tag"]
    if war is None:
        for tag in war_tags:
            w = client.get_war(tag)
            if not w:
                continue
            tags_here = {w.get("clan", {}).get("tag"),
                         w.get("opponent", {}).get("tag")}
            if CLAN_TAG in tags_here:
                war = w
                war_tag = tag
                break
    if war is None:
        log.warning("War klan tidak ditemukan di round %d.", round_no)
        return

    ours, opp = sides(war)
    state = war.get("state")
    start_time = parse_api_time(war.get("startTime"))
    end_time = parse_api_time(war.get("endTime"))
    round_id = db.upsert_round(
        season, round_no, war_tag or war.get("tag"), CLAN_TAG,
        opp.get("tag"), opp.get("name"), opp.get("clanLevel"),
        war.get("teamSize"), state,
        parse_api_time(war.get("preparationStartTime")),
        start_time, end_time)
    db.save_roster(round_id, ours.get("members", []))
    log.info("Round %d/%d state=%s (%s vs %s).",
             round_no, total_rounds, state, ours["name"], opp["name"])

    if state == "preparation":
        return
    if state == "inWar":
        if not db.is_notified(round_id, "start"):
            standings = db.standings_rows(season)
            rank = rank_total = rank_stars = None
            for i, r in enumerate(standings, start=1):
                if r["clan_tag"] == CLAN_TAG:
                    rank, rank_total, rank_stars = (
                        i, len(standings), r["stars"])
                    break
            transfers = compute_transfers(
                season, round_no, ours.get("members", []))
            text = build_start_message(
                league_name, label, round_no, total_rounds, war,
                rank, rank_total, rank_stars, transfers)
            send_notification("start", round_id, text, start_time, dry_run)
        elif (end_time is not None
                and not db.is_notified(round_id, "reminder")
                and datetime.now(WIB) >= end_time - timedelta(hours=REMINDER_HOURS)):
            missing = [m for m in ours.get("members", [])
                       if not m.get("attacks")]
            text = build_reminder_message(
                round_no, total_rounds, war, missing, end_time)
            send_notification("reminder", round_id, text,
                              end_time - timedelta(hours=REMINDER_HOURS),
                              dry_run)
        return
    if state == "warEnded":
        if not db.is_notified(round_id, "result"):
            store_round_results(client, season, round_no, war_tags)
            db.update_round_scores(
                round_id, ours.get("stars", 0),
                ours.get("destructionPercentage"), ours.get("attacks", 0),
                opp.get("stars", 0), opp.get("destructionPercentage"),
                opp.get("attacks", 0))
            text = build_result_message(
                league_name, label, round_no, total_rounds, war)
            send_notification("result", round_id, text, end_time, dry_run)
        return
    log.warning("State war tidak dikenal: %s", state)


# ---------------------------------------------------------------- main ---


def main():
    ap = argparse.ArgumentParser(description="Monitor CWL Clash of Clans")
    ap.add_argument("--once", action="store_true",
                    help="satu cycle lalu keluar")
    ap.add_argument("--dry-run", action="store_true",
                    help="jangan kirim WA, tampilkan pesan saja")
    ap.add_argument("--test-notify", action="store_true",
                    help="kirim satu pesan tes ke WA lalu keluar")
    args = ap.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.StreamHandler(),
                  RotatingFileHandler(os.path.join(HERE, "monitor.log"),
                                      maxBytes=1024 * 1024, backupCount=3)])
    log.info("COC-BOT mulai (clan %s, poll %ds).", CLAN_TAG, POLL_SECONDS)

    if args.test_notify:
        resp = notify.send_whatsapp(
            "🔧 Tes notifikasi COC-BOT — monitor CWL CP Clan aktif di server A5.")
        print("Test terkirim:", resp)
        return

    client = coc.CocClient()
    db.init_schema()
    log.info("Skema database cocbot OK.")

    last_auth_alert = 0.0
    while True:
        try:
            run_cycle(client, dry_run=args.dry_run)
        except coc.AuthError as exc:
            log.error("Auth API CoC gagal: %s", exc)
            now = time.time()
            if now - last_auth_alert > 3600:
                try:
                    notify.send_whatsapp(
                        "⚠️ Token API CoC bermasalah (HTTP 403). "
                        "Monitor CWL tetap jalan, notifikasi tertunda "
                        "sampai token diperbaiki.")
                    last_auth_alert = now
                except Exception:  # noqa: BLE001
                    log.error("Gagal kirim peringatan token.")
        except Exception:  # noqa: BLE001 - jangan matikan loop
            log.exception("Cycle gagal.")
        if args.once:
            break
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
