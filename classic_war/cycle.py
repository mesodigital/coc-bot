"""Polling Classic War dan antrean event sesuai fase saat ini."""
import logging
from datetime import datetime, timedelta
from functools import partial

import requests

import coc
import deliveries
import notify
from cwl.war import WIB
from reminders import current_reminder, first_reminder_at

from . import messages, storage
from .war import War

log = logging.getLogger("classic-war")


def _current_event(war, now, reminder_seconds):
    if war.state == "warEnded":
        return "result", war.ends_at, None, messages.build_result_message
    if war.state == "preparation" and now < war.starts_at:
        return ("preparation", war.preparation_start, war.starts_at,
                messages.build_preparation_message)
    if war.state == "inWar" and war.starts_at <= now < war.ends_at:
        slot = current_reminder(war.starts_at, war.ends_at, now, reminder_seconds)
        if slot is not None:
            return (slot.kind, slot.trigger_at, slot.expires_at,
                    partial(messages.build_reminder_message, reminder_seconds=slot.seconds))
        first_reminder = first_reminder_at(war.starts_at, war.ends_at, reminder_seconds)
        return ("start", war.starts_at, first_reminder,
                messages.build_start_message)
    return None


def _get_clan_profiles(client, war):
    profiles = {}
    for side in (war.clan, war.opponent):
        tag = side["tag"]
        try:
            profile = client.get_clan(tag)
        except (coc.ApiError, requests.RequestException) as exc:
            log.warning("Profil klan %s tidak tersedia: %s", tag, exc)
            continue
        if isinstance(profile, dict) and profile.get("tag") == tag:
            profiles[tag] = profile
    return profiles


def run_cycle(client, clan_tag, *, dry_run=False, now=None, targets=None,
              reminder_seconds=(10800,)):
    payload = client.get_current_war(clan_tag)
    if not payload or payload.get("state") == "notInWar":
        log.info("%s tidak ada Classic War saat ini.", clan_tag)
        return
    if payload.get("state") not in {"preparation", "inWar", "warEnded"}:
        log.warning("%s: state Classic War tidak dikenal: %s", clan_tag, payload.get("state"))
        return
    war = War.from_payload(payload, clan_tag)
    if not dry_run:
        storage.save_war(war, payload)
    now = now if now is not None else datetime.now(WIB)
    event = _current_event(war, now, reminder_seconds)
    if event is None:
        return
    kind, trigger_at, expires_at, build_message = event
    # Riwayat v1 menandai event secara global, bukan per tujuan.
    legacy_kind = kind
    if kind.startswith("reminder:"):
        legacy_kind = "reminder" if kind == "reminder:10800" else None
    if not dry_run and legacy_kind is not None and storage.is_notified(war.key, legacy_kind):
        return

    def build_body():
        if kind == "preparation":
            profiles = _get_clan_profiles(client, war)
            if profiles and not dry_run:
                storage.save_clan_profiles(war.key, profiles)
            body = build_message(war, profiles=profiles)
        else:
            body = build_message(war)
        if trigger_at is not None and now > trigger_at + timedelta(minutes=15):
            body += "\n\nℹ️ Notifikasi ini terlambat."
        return body

    if targets is None:
        target = notify.default_target()
        targets = (target,) if target else ()
    deliveries.publish("classic", clan_tag, war.key[1:], kind, targets, build_body,
                       dry_run=dry_run, expires_at=expires_at)
