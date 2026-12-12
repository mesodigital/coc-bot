#!/usr/bin/env python3
"""Entry point monitor Classic War, CWL, dan Raid Weekend."""
import argparse
import logging
import time
from logging.handlers import RotatingFileHandler

import coc
import db
import deliveries
import notify
from app_config import load_config
from classic_war import storage as classic_storage
from classic_war.cycle import run_cycle as run_classic_cycle
from cwl.config import ROOT
from cwl.cycle import run_cycle
from raid_weekend import demo as raid_demo, storage as raid_storage
from raid_weekend.cycle import run_cycle as run_raid_cycle
from reminders import reminder_label

log = logging.getLogger("coc-bot")
AUTH_ALERT_COOLDOWN = 3600


def _init_schema(config):
    db.init_schema()
    if config.classic:
        classic_storage.init_schema()
    if config.raid:
        raid_storage.init_schema()
    deliveries.init_schema()


def _format_reminders(seconds):
    return ", ".join(f"{reminder_label(value)} ({value}s)" for value in seconds) or "(nonaktif)"


def _print_config(config):
    print(f"Mode: {'.env (legacy)' if config.legacy else 'JSON'}")
    for settings in config.classic:
        targets = ", ".join(settings.targets) or "(tidak ada)"
        print(f"Classic War {settings.clan_tag}: target={targets}; "
              f"poll={settings.poll_seconds}s; pengingat={_format_reminders(settings.reminder_seconds)}")
    for settings in config.cwl:
        targets = ", ".join(config.routes["cwl", settings.clan_tag]) or "(tidak ada)"
        reminders = _format_reminders(settings.reminder_offsets)
        print(f"CWL {settings.clan_tag}: target={targets}; poll={settings.poll_seconds}s; "
              f"idle={settings.idle_poll_seconds}s; pengingat={reminders}; "
              f"rekap={'aktif' if settings.summary_enabled else 'nonaktif'}")
    for settings in config.raid:
        targets = ", ".join(settings.targets) or "(tidak ada)"
        print(f"Raid Weekend {settings.clan_tag}: target={targets}; "
              f"poll={settings.poll_seconds}s; pengingat={_format_reminders(settings.reminder_seconds)}")
    if not config.routes:
        print("Tidak ada monitor aktif.")
    print(f"Target peringatan token: {config.auth_target or '(tidak ada)'}")


def _test_notify(config, target, *, dry_run):
    if config.legacy:
        target = target if target is not None else config.auth_target
        if not target:
            raise ValueError("Tetapkan GROUP_TARGET, WA_TARGET, atau --target.")
    elif not target or not any(target in targets for targets in config.routes.values()):
        raise ValueError("Mode JSON memerlukan --target dengan tujuan dari rute yang aktif.")

    text = "🔧 Tes notifikasi COC-BOT."
    if dry_run:
        print(f"----- DRY RUN {target} -----\n{text}")
    else:
        resp = notify.send_whatsapp(text, number=target)
        if isinstance(resp, dict) and resp.get("status") == "ERROR":
            raise ValueError("Evolution API melaporkan ERROR untuk pesan tes.")
        print("Pesan tes diterima Evolution.")


def _poll_classic(client, settings, *, legacy, dry_run):
    tag = settings.clan_tag
    try:
        if legacy:
            run_classic_cycle(client, tag, dry_run=dry_run)
        else:
            run_classic_cycle(client, tag, dry_run=dry_run, targets=settings.targets,
                              reminder_seconds=settings.reminder_seconds)
    except coc.AuthError as exc:
        log.error("Classic War %s: currentwar ditolak (HTTP %s). Periksa token, izin API, "
                  "dan pastikan war log klan publik.", tag, exc.status)
    except Exception:  # noqa: BLE001 - lanjut ke klan berikutnya
        log.exception("Cycle Classic War gagal untuk %s.", tag)


def _send_auth_alert(exc, target):
    resp = notify.send_whatsapp(
        f"⚠️ Token API CoC bermasalah (HTTP {exc.status}). "
        "Monitor CWL tetap jalan, notifikasi tertunda sampai token diperbaiki.",
        number=target)
    if isinstance(resp, dict) and resp.get("status") == "ERROR":
        raise RuntimeError("Evolution API melaporkan ERROR.")


def _run_monitor(client, config, *, once, dry_run):
    last_auth_alert = None
    start = time.monotonic()
    deadlines = dict.fromkeys(config.routes, start)
    while True:
        for settings in config.classic:
            key = ("classic", settings.clan_tag)
            if time.monotonic() >= deadlines[key]:
                _poll_classic(client, settings, legacy=config.legacy, dry_run=dry_run)
                deadlines[key] = time.monotonic() + settings.poll_seconds
        for settings in config.cwl:
            key = ("cwl", settings.clan_tag)
            if time.monotonic() < deadlines[key]:
                continue
            interval = settings.poll_seconds
            try:
                if not run_cycle(client, settings, dry_run=dry_run):
                    interval = settings.idle_poll_seconds
            except coc.AuthError as exc:
                log.error("Auth API CoC gagal untuk CWL %s: %s", settings.clan_tag, exc)
                now = time.monotonic()
                if (not dry_run and config.auth_target and
                        (last_auth_alert is None or now - last_auth_alert > AUTH_ALERT_COOLDOWN)):
                    try:
                        _send_auth_alert(exc, config.auth_target)
                    except Exception:  # noqa: BLE001 - coba lagi saat polling berikutnya
                        log.exception("Gagal kirim peringatan token untuk CWL %s.", settings.clan_tag)
                    else:
                        last_auth_alert = time.monotonic()
            except Exception:  # noqa: BLE001 - coba lagi dengan interval normal
                log.exception("Cycle CWL gagal untuk %s.", settings.clan_tag)
            deadlines[key] = time.monotonic() + interval
        for settings in config.raid:
            key = ("raid", settings.clan_tag)
            if time.monotonic() < deadlines[key]:
                continue
            try:
                run_raid_cycle(client, settings, dry_run=dry_run)
            except Exception:  # noqa: BLE001 - lanjut ke klan berikutnya
                log.exception("Cycle Raid Weekend gagal untuk %s.", settings.clan_tag)
            deadlines[key] = time.monotonic() + settings.poll_seconds
        retry = False
        if not dry_run:
            try:
                retry = deliveries.flush(config.routes)
            except Exception:  # noqa: BLE001 - retry tanpa mengubah jadwal polling klan
                retry = True
                log.exception("Gagal memproses antrean notifikasi.")
        if once or not deadlines:
            return
        delay = max(0, min(deadlines.values()) - time.monotonic())
        time.sleep(min(delay, deliveries.RETRY_SECONDS) if retry else delay)


def main():
    ap = argparse.ArgumentParser(description="Monitor Classic War, CWL, dan Raid Weekend Clash of Clans")
    ap.add_argument("--once", action="store_true",
                    help="satu cycle untuk setiap monitor aktif lalu keluar")
    ap.add_argument("--dry-run", action="store_true",
                    help="jangan kirim WA atau inisialisasi skema; tampilkan pesan saja")
    commands = ap.add_mutually_exclusive_group()
    commands.add_argument("--check-config", action="store_true",
                          help="validasi dan cetak konfigurasi tanpa akses layanan")
    commands.add_argument("--test-notify", action="store_true",
                          help="kirim satu pesan tes ke WA lalu keluar")
    commands.add_argument("--test-raid-notify", action="store_true",
                          help="uji empat pesan Raid Weekend simulasi hanya ke WA_TARGET pribadi")
    commands.add_argument("--migrate-only", action="store_true",
                          help="inisialisasi skema database lalu keluar tanpa polling")
    ap.add_argument("--target", help="tujuan WA untuk --test-notify (wajib dalam mode JSON)")
    args = ap.parse_args()
    if args.target is not None and not args.test_notify:
        ap.error("--target hanya dapat digunakan dengan --test-notify.")
    if args.migrate_only and args.dry_run:
        ap.error("--migrate-only tidak dapat digunakan dengan --dry-run.")

    try:
        if args.test_raid_notify:
            raid_demo.run(dry_run=args.dry_run)
            return
        config = load_config()
        if args.check_config:
            _print_config(config)
            return
        if args.test_notify:
            _test_notify(config, args.target, dry_run=args.dry_run)
            return
        if args.migrate_only:
            _init_schema(config)
            return
        client = coc.CocClient()
    except ValueError as exc:
        ap.error(str(exc))

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.StreamHandler(),
                  RotatingFileHandler(ROOT / "monitor.log", delay=True,
                                      maxBytes=1024 * 1024, backupCount=3)])
    if not args.dry_run:
        _init_schema(config)
    log.info("COC-BOT mulai: Classic War (%s); CWL (%s); Raid Weekend (%s).",
             ", ".join(settings.clan_tag for settings in config.classic) or "nonaktif",
             ", ".join(settings.clan_tag for settings in config.cwl) or "nonaktif",
             ", ".join(settings.clan_tag for settings in config.raid) or "nonaktif")
    _run_monitor(client, config, once=args.once, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
