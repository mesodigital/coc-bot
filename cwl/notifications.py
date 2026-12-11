"""Route CWL events to the durable outbox while respecting v1 history."""
from datetime import timedelta

import db
import deliveries
import notify


def targets_for(settings):
    if settings.targets is not None:
        return settings.targets
    target = notify.default_target()
    return (target,) if target else ()


def round_published(settings, round_id, war_tag, kind):
    return (db.is_notified(round_id, kind) or
            deliveries.is_published('cwl', settings.clan_tag, (war_tag,), kind))


def publish_round(settings, round_id, war_tag, kind, build_body, *, now, trigger_at,
                  expires_at=None, dry_run=False, suppress=False):
    legacy_kind = kind
    if kind.startswith('reminder:'):
        legacy_kind = ('reminder' if any(kind == f'reminder:{seconds}'
                                        for seconds in settings.legacy_reminder_seconds) else None)
    if not dry_run and legacy_kind is not None and db.is_notified(round_id, legacy_kind):
        return

    def render():
        body = build_body()
        if trigger_at is not None and now > trigger_at + timedelta(minutes=15):
            body += '\n\nℹ️ Notifikasi ini terlambat.'
        return body

    deliveries.publish('cwl', settings.clan_tag, (war_tag,), kind,
                       () if suppress else targets_for(settings), render,
                       dry_run=dry_run, expires_at=expires_at)


def summary_published(season, clan_tag):
    return (db.is_season_summary_notified(season, clan_tag) or
            deliveries.is_published('cwl', clan_tag, (season,), 'season summary'))


def publish_summary(season, settings, text, *, dry_run=False):
    deliveries.publish('cwl', settings.clan_tag, (season,), 'season summary',
                       targets_for(settings), lambda: text, dry_run=dry_run)
