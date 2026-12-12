"""Poll the latest Clan Capital Raid Weekend and publish eligible events."""
import logging
from datetime import datetime, timedelta, timezone

import coc
import deliveries
from cwl.war import parse_api_time
from reminders import current_reminder, first_reminder_at

from . import messages, storage

log = logging.getLogger('coc-bot')
SUMMARY_WINDOW = timedelta(hours=48)


def _get_roster(client, tag):
    try:
        clan = client.get_clan(tag) or {}
    except coc.ApiError as exc:
        log.warning('Raid %s: gagal mengambil roster (%s).', tag, exc)
        return tag, None
    name = clan.get('name') or tag
    rows = clan.get('memberList')
    if not isinstance(rows, list) or not rows:
        return name, None
    roster = {m['tag']: m['name'] for m in rows}
    return name, roster if len(roster) == clan.get('members', len(rows)) else None


def _raid_members(raid):
    rows = raid.get('members')
    if rows is None and raid.get('totalAttacks') == 0:
        rows = []
    if not isinstance(rows, list) or (not rows and raid.get('totalAttacks', 0) > 0):
        raise ValueError('Daftar peserta raid tidak lengkap.')
    members = {row['tag']: {'bonusAttackLimit': 0, **row} for row in rows}
    total = sum(row['attacks'] for row in members.values())
    if len(members) != len(rows) or total != raid.get('totalAttacks', total):
        raise ValueError('Jumlah attack peserta tidak sesuai total raid.')
    return members


def run_cycle(client, settings, *, dry_run=False, now=None):
    tag = settings.clan_tag
    payload = client.get_raid_seasons(tag)
    items = payload.get('items') if payload else None
    if not items:
        return

    raid = items[0]
    start = parse_api_time(raid.get('startTime'))
    end = parse_api_time(raid.get('endTime'))
    clock = (lambda: now) if now is not None else (lambda: datetime.now(timezone.utc))
    observed_at = clock()
    if not start or not end or start >= end:
        log.warning('Raid %s: waktu mulai/selesai API tidak valid.', tag)
        return

    def publish(kind, expires_at, build_body):
        deliveries.publish('raid', tag, (start,), kind, settings.targets, build_body,
                           dry_run=dry_run, expires_at=expires_at)

    state = raid.get('state')
    if state == 'ended' and end <= observed_at < end + SUMMARY_WINDOW:
        roster = None if dry_run else storage.load_roster(tag, start)
        members = _raid_members(raid)
        publish('ended', end + SUMMARY_WINDOW, lambda: messages.ended(tag, end, members, roster))
    elif state == 'ongoing' and start <= observed_at < end:
        name, roster = _get_roster(client, tag)
        observed_at = clock()
        if observed_at >= end:
            return
        if roster is not None and not dry_run:
            storage.save_roster(tag, start, observed_at, roster)
        offsets = settings.reminder_seconds
        reminder = current_reminder(start, end, observed_at, offsets)
        if reminder:
            members = _raid_members(raid)
            publish(reminder.kind, reminder.expires_at,
                    lambda: messages.reminder(name, end, reminder.seconds, members, roster))
        else:
            publish('started', first_reminder_at(start, end, offsets),
                    lambda: messages.started(name, start, end))
