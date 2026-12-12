"""Konfigurasi monitor gabungan, dari clans.json atau environment lama."""
import json
import os
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Mapping

import notify
from classic_war.config import Settings as ClassicSettings
from cwl.config import ROOT, Settings, load_dotenv
from reminders import normalize_hours

CLASSIC_REMINDER_SECONDS = (10800,)
TAG_PATTERN = re.compile(r"#[A-Za-z0-9]+")
GROUP_PATTERN = re.compile(r"[0-9]+(?:-[0-9]+)?@g\.us")
CLAN_KEYS = {
    "tag", "classic_war", "cwl", "whatsapp_groups", "classic_reminder_hours",
    "cwl_reminder_hours", "cwl_summary_enabled", "raid_weekend", "raid_reminder_hours",
}


@dataclass(frozen=True)
class ClassicClan:
    clan_tag: str
    targets: tuple[str, ...]
    reminder_seconds: tuple[int, ...]
    poll_seconds: int


@dataclass(frozen=True)
class RaidClan:
    clan_tag: str
    targets: tuple[str, ...]
    reminder_seconds: tuple[int, ...]
    poll_seconds: int


@dataclass(frozen=True)
class AppConfig:
    classic: tuple[ClassicClan, ...]
    cwl: tuple[Settings, ...]
    legacy: bool
    routes: Mapping[tuple[str, str], tuple[str, ...]]
    auth_target: str
    raid: tuple[RaidClan, ...] = ()


def _unique_keys(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"Key JSON duplikat: {key!r}.")
        obj[key] = value
    return obj


def _boolean(entry, key, where, *, default=None):
    value = entry.get(key, default)
    if not isinstance(value, bool):
        raise ValueError(f"{where}.{key} harus boolean (true atau false).")
    return value


def _targets(entry, where):
    groups = entry.get("whatsapp_groups", [])
    if not isinstance(groups, list):
        raise ValueError(f"{where}.whatsapp_groups harus berupa array.")
    for group in groups:
        if not isinstance(group, str) or not GROUP_PATTERN.fullmatch(group):
            raise ValueError(f"{where}.whatsapp_groups memuat JID grup WhatsApp tidak valid: {group!r}.")
    return tuple(dict.fromkeys(groups))


def _reminders(entry, key, where, default_hours):
    hours = entry.get(key, default_hours)
    if not isinstance(hours, list):
        raise ValueError(f"{where}.{key} harus berupa array.")
    try:
        return normalize_hours(hours)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{where}.{key}: {exc}") from exc


def _file_config(data):
    if not isinstance(data, dict) or set(data) != {"clans"} or not isinstance(data["clans"], list):
        raise ValueError('Konfigurasi harus berupa objek dengan satu key "clans" (array).')

    defaults = Settings.from_env()
    classic = []
    cwl = []
    raid = []
    routes = {}
    seen_tags = set()
    for i, entry in enumerate(data["clans"]):
        where = f"clans[{i}]"
        if not isinstance(entry, dict):
            raise ValueError(f"{where} harus berupa objek.")
        unknown = entry.keys() - CLAN_KEYS
        if unknown:
            raise ValueError(f"{where}: key tidak dikenal: {', '.join(sorted(unknown))}.")
        tag = entry.get("tag")
        if not isinstance(tag, str) or not TAG_PATTERN.fullmatch(tag):
            raise ValueError(f"{where}.tag harus diawali # diikuti huruf atau angka ASCII.")
        tag = tag.upper()
        if tag in seen_tags:
            raise ValueError(f"{where}.tag duplikat: {tag}.")
        seen_tags.add(tag)
        classic_enabled = _boolean(entry, "classic_war", where)
        cwl_enabled = _boolean(entry, "cwl", where)
        summary_enabled = _boolean(entry, "cwl_summary_enabled", where, default=False)
        raid_enabled = _boolean(entry, "raid_weekend", where, default=False)
        targets = _targets(entry, where)
        classic_seconds = _reminders(entry, "classic_reminder_hours", where, [3])
        cwl_seconds = _reminders(entry, "cwl_reminder_hours", where,
                                 [defaults.reminder_hours] if defaults.reminder_hours else [])
        if classic_enabled:
            classic.append(ClassicClan(tag, targets, classic_seconds, defaults.poll_seconds))
            routes["classic", tag] = targets
        if cwl_enabled:
            cwl.append(replace(defaults, clan_tag=tag, summary_enabled=summary_enabled,
                               targets=targets, reminder_seconds=cwl_seconds,
                               skip_historical_results=True))
            routes["cwl", tag] = targets
        raid_seconds = _reminders(entry, "raid_reminder_hours", where, [18, 1])
        if raid_enabled:
            raid.append(RaidClan(tag, targets, raid_seconds, defaults.poll_seconds))
            routes["raid", tag] = targets

    auth_target = os.environ.get("WA_TARGET", "").strip()
    if auth_target.lower().endswith("@g.us"):
        auth_target = ""
    return AppConfig(tuple(classic), tuple(cwl), False, routes, auth_target, tuple(raid))


def _legacy_config():
    cwl = Settings.from_env()
    clan_tag = "#" + cwl.clan_tag.strip().lstrip("#").upper()
    if not TAG_PATTERN.fullmatch(clan_tag):
        raise ValueError("CLAN_TAG tidak valid.")
    cwl = replace(cwl, clan_tag=clan_tag, targets=None, reminder_seconds=None)
    classic = ClassicSettings.from_env(default_clan_tag=clan_tag)
    target = notify.default_target()
    targets = (target,) if target else ()
    routes = {("classic", tag): targets for tag in classic.clan_tags}
    routes["cwl", clan_tag] = targets
    return AppConfig(
        tuple(ClassicClan(tag, targets, CLASSIC_REMINDER_SECONDS, classic.poll_seconds)
              for tag in classic.clan_tags),
        (cwl,), True, routes, target,
    )


def load_config():
    load_dotenv(ROOT / ".env")
    explicit = os.environ.get("CLANS_CONFIG")
    if explicit is not None and not explicit.strip():
        raise ValueError("CLANS_CONFIG tidak boleh kosong.")
    path = ROOT / "clans.json" if explicit is None else Path(explicit)
    try:
        with path.open(encoding="utf-8") as f:
            return _file_config(json.load(f, object_pairs_hook=_unique_keys))
    except FileNotFoundError as exc:
        if explicit is None and not path.is_symlink():
            return _legacy_config()
        raise ValueError(f"File konfigurasi klan tidak ditemukan: {path}") from exc
    except (OSError, ValueError) as exc:
        raise ValueError(f"{path}: {exc}") from exc
