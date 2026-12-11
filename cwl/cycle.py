"""Poll a single clan's CWL, persist its statistics, and queue its events."""
import logging
from datetime import datetime
from functools import lru_cache

import db
from reminders import current_reminder, first_reminder_at

from .messages import (build_reminder_message, build_result_message,
                       build_start_message, season_label)
from .notifications import publish_round, round_published
from .season_summary import process_finished_season, record_finished_round
from .war import WIB, find_clan_war, parse_api_time, sides, valid_war_tags

log = logging.getLogger('coc-bot')


def store_round_results(get_war, season, clan_tag, round_no, war_tags):
    """Save both sides of each completed war in the monitored clan's league."""
    for tag in war_tags:
        war = get_war(tag)
        if not war or war.get('state') != 'warEnded':
            continue
        for side in (war.get('clan', {}), war.get('opponent', {})):
            db.save_war_result(
                season, clan_tag, round_no, tag, side.get('tag'), side.get('name'),
                side.get('stars', 0), side.get('destructionPercentage'), side.get('attacks', 0))


def compute_transfers(season, clan_tag, round_no, current_members):
    if round_no <= 1:
        return None
    prev_row = db.get_round(season, clan_tag, round_no - 1)
    if not prev_row:
        return None
    prev = {r['player_tag']: (r['player_name'], r['town_hall'])
            for r in db.get_roster(prev_row['id'])}
    curr = {m.get('tag'): (m.get('name'), m.get('townhallLevel')) for m in current_members}
    return (sorted(prev[t] for t in prev.keys() - curr.keys()),
            sorted(curr[t] for t in curr.keys() - prev.keys()))


def clan_standing(season, clan_tag):
    standings = db.standings_rows(season, clan_tag)
    for rank, row in enumerate(standings, start=1):
        if row['clan_tag'] == clan_tag:
            return rank, len(standings), row['stars']
    return None, None, None



def _announce(settings, season, league_name, round_no, total_rounds, war_tag, war,
              round_id, now, *, dry_run, suppress_result=False):
    start = parse_api_time(war.get('startTime'))
    end = parse_api_time(war.get('endTime'))
    state = war.get('state')
    clan_tag = settings.clan_tag
    ours, _ = sides(war, clan_tag)
    members = ours.get('members', [])

    if state == 'warEnded':
        kind, trigger_at, expires_at = 'result', end, None

        def build_body():
            return build_result_message(league_name, season_label(season), round_no,
                                        total_rounds, war, clan_tag=clan_tag)

    elif state == 'inWar' and start is not None and end is not None and start <= now < end:
        slot = current_reminder(start, end, now, settings.reminder_offsets)
        if slot is not None:
            kind, trigger_at, expires_at = slot.kind, slot.trigger_at, slot.expires_at

            def build_body():
                missing = [m for m in members if not m.get('attacks')]
                return build_reminder_message(round_no, total_rounds, war, missing, end,
                                              clan_tag=clan_tag, now=now)

        else:
            kind, trigger_at = 'start', start
            expires_at = first_reminder_at(start, end, settings.reminder_offsets)

            def build_body():
                rank = (None, None, None) if dry_run else clan_standing(season, clan_tag)
                transfers = None if dry_run else compute_transfers(season, clan_tag, round_no, members)
                return build_start_message(league_name, season_label(season), round_no,
                                           total_rounds, war, *rank, transfers, clan_tag=clan_tag)

    else:
        return

    publish_round(settings, round_id, war_tag, kind, build_body, now=now, trigger_at=trigger_at,
                  expires_at=expires_at, dry_run=dry_run, suppress=suppress_result)


def run_cycle(client, settings, dry_run=False, *, now=None) -> bool:
    """Return True while the clan needs active-frequency CWL polling."""
    clan_tag = settings.clan_tag
    group = client.get_leaguegroup(clan_tag)
    if not group or group.get('state') == 'notInWar':
        log.info('%s sedang tidak ikut CWL.', clan_tag)
        return False
    season = group.get('season')
    rounds = group.get('rounds', [])
    if not season or not rounds:
        log.info('%s: leaguegroup kosong untuk musim ini.', clan_tag)
        return True

    clan = client.get_clan(clan_tag) or {}
    league = clan.get('warLeague') or {}
    league_name = league.get('name', '?')
    get_war = lru_cache(maxsize=None)(client.get_war)
    now = now if now is not None else datetime.now(WIB)
    if dry_run:
        # Preview the latest battle/result available without depending on a migrated DB.
        for round_no, entry in reversed(list(enumerate(rounds, start=1))):
            war_tag, war = find_clan_war(get_war, valid_war_tags(entry.get('warTags', [])), clan_tag)
            if war and war.get('state') in {'inWar', 'warEnded'}:
                _announce(settings, season, league_name, round_no, len(rounds), war_tag, war,
                          None, now, dry_run=True)
                break
        return group.get('state') != 'ended'

    notify_since = db.upsert_season(season, clan_tag, league.get('id'), league_name,
                                    group.get('state'),
                                    skip_historical_results=settings.skip_historical_results)
    completed = []
    for round_no, entry in enumerate(rounds, start=1):
        tags = valid_war_tags(entry.get('warTags', []))
        if not tags:
            continue
        row = db.get_round(season, clan_tag, round_no)
        known_tag = row['war_tag'] if row else None
        if (row and known_tag in tags and row['state'] == 'warEnded' and
                round_published(settings, row['id'], known_tag, 'result')):
            completed.append(row)
            if not db.has_war_results(season, clan_tag, round_no):
                store_round_results(get_war, season, clan_tag, round_no, tags)
            continue

        war_tag, war = find_clan_war(get_war, tags, clan_tag, known_tag=known_tag)
        if war is None:
            log.warning('%s: war clan tidak ditemukan di round %d.', clan_tag, round_no)
            continue
        ours, opponent = sides(war, clan_tag)
        state = war.get('state')
        start = parse_api_time(war.get('startTime'))
        end = parse_api_time(war.get('endTime'))
        round_id = db.upsert_round(
            season, round_no, war_tag, clan_tag, opponent.get('tag'), opponent.get('name'),
            opponent.get('clanLevel'), war.get('teamSize'), state,
            parse_api_time(war.get('preparationStartTime')), start, end)
        db.save_roster(round_id, ours.get('members', []))
        log.info('%s: Round %d/%d state=%s (%s vs %s).', clan_tag, round_no, len(rounds),
                 state, ours.get('name'), opponent.get('name'))

        if state == 'warEnded':
            store_round_results(get_war, season, clan_tag, round_no, tags)
            db.update_round_scores(
                round_id, ours.get('stars', 0), ours.get('destructionPercentage'),
                ours.get('attacks', 0), opponent.get('stars', 0),
                opponent.get('destructionPercentage'), opponent.get('attacks', 0))
            if settings.summary_enabled:
                record_finished_round(round_id, war, clan_tag)
        historical = state == 'warEnded' and notify_since is not None and (end is None or end < notify_since)
        _announce(settings, season, league_name, round_no, len(rounds), war_tag, war, round_id,
                  now, dry_run=False, suppress_result=historical)

    if group.get('state') != 'ended':
        return True
    if len(completed) != len(rounds):
        return True  # Pick up newly saved final rounds (and late API payloads) on the next cycle.
    if not settings.summary_enabled:
        return False
    if notify_since is not None and not any(row.get('end_time') and row['end_time'] >= notify_since
                                            for row in completed):
        return False  # Do not announce a historical league on first enrollment.
    return not process_finished_season(client, season, settings, league_name, completed,
                                       clan_name=clan.get('name') or clan_tag)
