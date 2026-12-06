"""Satu siklus polling: baca CoC, simpan status, dan proses event CWL."""
import logging
from datetime import datetime, timedelta

import db

from .messages import (
    build_reminder_message,
    build_result_message,
    build_start_message,
    season_label,
)
from .notifications import send_notification
from .season_summary import process_finished_season, record_finished_round
from .war import WIB, find_clan_war, parse_api_time, sides, valid_war_tags

log = logging.getLogger("coc-bot")


def store_round_results(client, season, round_no, war_tags):
    """Simpan hasil semua war di satu round (kedua sisi tiap war)."""
    for tag in valid_war_tags(war_tags):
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
    prev = {r["player_tag"]: (r["player_name"], r["town_hall"])
            for r in db.get_roster(prev_row["id"])}
    curr = {m.get("tag"): (m.get("name"), m.get("townhallLevel"))
            for m in current_members}
    out = [prev[t] for t in prev if t not in curr]
    inn = [curr[t] for t in curr if t not in prev]
    return sorted(out), sorted(inn)


def clan_standing(season, clan_tag):
    """(peringkat, jumlah klan, bintang) dari klasemen yang tersimpan."""
    standings = db.standings_rows(season)
    for rank, row in enumerate(standings, start=1):
        if row["clan_tag"] == clan_tag:
            return rank, len(standings), row["stars"]
    return None, None, None


def run_cycle(client, settings, dry_run=False) -> bool:
    """Jalankan CWL; True jika masih perlu polling dengan interval normal."""
    clan_tag = settings.clan_tag
    lg = client.get_leaguegroup(clan_tag)
    if lg is None or lg.get("state") == "notInWar":
        log.info("Klan sedang tidak ikut CWL.")
        return False
    season = lg.get("season", "")
    rounds = lg.get("rounds", [])
    total_rounds = len(rounds)
    if not season or not rounds:
        log.info("Leaguegroup kosong untuk musim ini.")
        return True
    clan_info = client.get_clan(clan_tag) or {}
    league = clan_info.get("warLeague") or {}
    league_name = league.get("name", "?")
    league_id = league.get("id")
    db.upsert_season(season, league_id, league_name, lg.get("state"))
    label = season_label(season)

    # Round aktif = round pertama (berurutan) yang war-nya belum selesai
    # (atau selesai tapi hasil belum dikirim).
    current = None
    completed = []
    for idx, rnd in enumerate(rounds, start=1):
        tags = valid_war_tags(rnd.get("warTags", []))
        if not tags:
            continue
        row = db.get_round(season, idx)
        if row and row["state"] == "warEnded" \
                and db.is_notified(row["id"], "result"):
            if (settings.summary_enabled and row["clan_tag"] == clan_tag
                    and row["war_tag"] in tags):
                completed.append(row)
            continue
        current = (idx, tags)
        break
    if current is None:
        if lg.get("state") != "ended":
            log.info("Menunggu ronde berikutnya atau akhir grup CWL %s.", season)
            return True
        log.info("Grup CWL %s selesai.", season)
        if not settings.summary_enabled:
            return False
        if len(completed) != total_rounds:
            return True
        return not process_finished_season(
            client, season, clan_tag, league_name, completed, dry_run=dry_run)
    round_no, war_tags = current

    # Backfill hasil round-round sebelumnya yang kelewat saat monitor mati.
    for prev_no in range(1, round_no):
        prev_tags = valid_war_tags(rounds[prev_no - 1].get("warTags", []))
        if prev_tags and not db.has_war_results(season, prev_no):
            log.info("Backfill hasil round %d...", prev_no)
            store_round_results(client, season, prev_no, prev_tags)

    # Payload war tidak selalu membawa tag; simpan tag yang dipakai untuk fetch.
    row = db.get_round(season, round_no)
    war_tag = row["war_tag"] if row else None
    war = client.get_war(war_tag) if war_tag else None
    if war is None:
        war_tag, war = find_clan_war(client, war_tags, clan_tag)
    if war is None:
        log.warning("War klan tidak ditemukan di round %d.", round_no)
        return True

    ours, opp = sides(war, clan_tag)
    state = war.get("state")
    start_time = parse_api_time(war.get("startTime"))
    end_time = parse_api_time(war.get("endTime"))
    round_id = db.upsert_round(
        season, round_no, war_tag or war.get("tag"), clan_tag,
        opp.get("tag"), opp.get("name"), opp.get("clanLevel"),
        war.get("teamSize"), state,
        parse_api_time(war.get("preparationStartTime")),
        start_time, end_time)
    db.save_roster(round_id, ours.get("members", []))
    log.info("Round %d/%d state=%s (%s vs %s).",
             round_no, total_rounds, state, ours["name"], opp["name"])

    if state == "preparation":
        return True
    if state == "inWar":
        if not db.is_notified(round_id, "start"):
            rank, rank_total, rank_stars = clan_standing(season, clan_tag)
            transfers = compute_transfers(
                season, round_no, ours.get("members", []))
            text = build_start_message(
                league_name, label, round_no, total_rounds, war,
                rank, rank_total, rank_stars, transfers, clan_tag=clan_tag)
            send_notification("start", round_id, text, start_time, dry_run)
        elif end_time is not None and not db.is_notified(round_id, "reminder"):
            reminder_time = end_time - timedelta(hours=settings.reminder_hours)
            if datetime.now(WIB) >= reminder_time:
                missing = [m for m in ours.get("members", [])
                           if not m.get("attacks")]
                text = build_reminder_message(
                    round_no, total_rounds, war, missing, end_time, clan_tag=clan_tag)
                send_notification("reminder", round_id, text, reminder_time, dry_run)
        return True
    if state == "warEnded":
        if not db.is_notified(round_id, "result"):
            store_round_results(client, season, round_no, war_tags)
            db.update_round_scores(
                round_id, ours.get("stars", 0),
                ours.get("destructionPercentage"), ours.get("attacks", 0),
                opp.get("stars", 0), opp.get("destructionPercentage"),
                opp.get("attacks", 0))
            text = build_result_message(
                league_name, label, round_no, total_rounds, war,
                clan_tag=clan_tag)
            send_notification("result", round_id, text, end_time, dry_run)
        if settings.summary_enabled:
            record_finished_round(round_id, war, clan_tag)
        return True
    log.warning("State war tidak dikenal: %s", state)
    return True
