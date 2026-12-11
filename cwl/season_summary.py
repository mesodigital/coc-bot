"""Persistensi dan backfill rekap untuk musim CWL yang selesai."""
import logging

import db

from .messages import build_season_summary_message, season_label
from .notifications import publish_summary, summary_published
from .season_stats import collect_round_player_stats, summarize_players

log = logging.getLogger("coc-bot")


def record_finished_round(round_id, war, clan_tag):
    """Simpan statistik baru tanpa menghalangi notifikasi ronde yang lama."""
    try:
        players = collect_round_player_stats(war, clan_tag)
        if players is None:
            log.warning("Statistik pemain round_id=%s belum lengkap.", round_id)
        else:
            db.save_round_player_stats(round_id, players)
    except Exception:
        log.exception("Gagal menyimpan statistik pemain round_id=%s.", round_id)


def _complete_snapshot(round_row, players):
    return (bool(players)
            and len(players) == round_row["team_size"]
            and sum(p["attacks"] for p in players) == round_row["our_attacks"])


def process_finished_season(client, season, settings, league_name, rounds, *, clan_name):
    """Lengkapi snapshot dan laporkan apakah rekap sudah diantrekan."""
    clan_tag = settings.clan_tag
    if summary_published(season, clan_tag):
        return True
    all_players = []
    missing = []
    for row in rounds:
        if any(row[field] is None for field in (
                "our_stars", "our_destruction", "our_attacks", "opp_stars", "opp_destruction")):
            missing.append(row["round_no"])
            continue
        players = db.get_round_player_stats(row["id"])
        if not _complete_snapshot(row, players):
            war = client.get_war(row["war_tag"])
            recovered = collect_round_player_stats(war, clan_tag)
            if recovered is None or not _complete_snapshot(row, recovered):
                missing.append(row["round_no"])
                continue
            db.save_round_player_stats(row["id"], recovered)
            players = recovered
        all_players.extend(players)
    if missing:
        log.warning("Rekap CWL %s ditunda: data akhir belum lengkap untuk round %s.",
                    season, ", ".join(map(str, missing)))
        return False

    text = build_season_summary_message(
        league_name, season_label(season), rounds, summarize_players(all_players),
        clan_name=clan_name)
    publish_summary(season, settings, text)
    return True
