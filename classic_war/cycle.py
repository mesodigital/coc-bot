"""Polling Classic War dan pengiriman event sesuai fase saat ini."""
import logging
from datetime import datetime, timedelta

import requests

import coc
import notify
from cwl.war import WIB

from . import messages, storage
from .war import War

log = logging.getLogger("classic-war")


def _current_event(war, now):
    if war.state == "warEnded":
        return "result", war.ends_at, messages.build_result_message
    if war.state == "preparation" and now < war.starts_at:
        return "preparation", war.preparation_start, messages.build_preparation_message
    if war.state == "inWar" and war.starts_at <= now < war.ends_at:
        reminder_at = war.ends_at - timedelta(hours=3)
        if now >= reminder_at:
            return "reminder", reminder_at, messages.build_reminder_message
        return "start", war.starts_at, messages.build_start_message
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


def run_cycle(client, clan_tag, *, dry_run=False, now=None):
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
    event = _current_event(war, now)
    if event is None:
        return
    kind, trigger_at, build_message = event
    if not dry_run and storage.is_notified(war.key, kind):
        return
    if kind == "preparation":
        profiles = _get_clan_profiles(client, war)
        if profiles and not dry_run:
            storage.save_clan_profiles(war.key, profiles)
        body = build_message(war, profiles=profiles)
    else:
        body = build_message(war)
    if trigger_at is not None and now > trigger_at + timedelta(minutes=15):
        body += "\n\nℹ️ Notifikasi ini terlambat."
    if dry_run:
        print(f"----- DRY RUN Classic War {clan_tag} [{kind}] -----\n{body}")
        return

    target = notify.default_target()
    response = notify.send_whatsapp(body, number=target)
    if isinstance(response, dict) and response.get("status") == "ERROR":
        raise RuntimeError("Evolution API melaporkan ERROR.")
    storage.mark_notified(war.key, kind, target, body)
    log.info("Notifikasi Classic War %s terkirim untuk %s.", kind, clan_tag)
