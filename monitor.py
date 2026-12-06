#!/usr/bin/env python3
"""Entry point monitor Classic War dan CWL, langsung atau via systemd."""
import argparse
import logging
import time
from logging.handlers import RotatingFileHandler

import coc
import db
import notify
from classic_war import storage as classic_storage
from classic_war.config import Settings as ClassicSettings
from classic_war.cycle import run_cycle as run_classic_cycle
from cwl.config import ROOT, Settings, load_dotenv
from cwl.cycle import run_cycle

log = logging.getLogger("coc-bot")


def poll_classic_wars(client, clan_tags, *, dry_run):
    for clan_tag in clan_tags:
        try:
            run_classic_cycle(client, clan_tag, dry_run=dry_run)
        except coc.AuthError as exc:
            log.error("%s: currentwar ditolak (HTTP %s). Periksa token, izin API, "
                      "dan pastikan war log klan publik.", clan_tag, exc.status)
        except Exception:  # noqa: BLE001 - lanjut ke klan berikutnya
            log.exception("Cycle Classic War gagal untuk %s.", clan_tag)


def main():
    ap = argparse.ArgumentParser(description="Monitor Classic War dan CWL Clash of Clans")
    ap.add_argument("--once", action="store_true",
                    help="satu cycle untuk kedua monitor lalu keluar")
    ap.add_argument("--dry-run", action="store_true",
                    help="jangan kirim WA, tampilkan pesan saja")
    ap.add_argument("--test-notify", action="store_true",
                    help="kirim satu pesan tes ke WA lalu keluar")
    args = ap.parse_args()

    load_dotenv()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.StreamHandler(),
                  RotatingFileHandler(ROOT / "monitor.log",
                                      maxBytes=1024 * 1024, backupCount=3)])
    if args.test_notify:
        resp = notify.send_whatsapp("🔧 Tes notifikasi COC-BOT.")
        print("Test terkirim:", resp)
        return

    try:
        settings = Settings.from_env()
        classic = ClassicSettings.from_env(default_clan_tag=settings.clan_tag)
        client = coc.CocClient()
    except ValueError as exc:
        ap.error(str(exc))

    db.init_schema()
    if not args.dry_run:
        classic_storage.init_schema()
    log.info("COC-BOT mulai: Classic War (%s, poll %ds); CWL (%s, poll %ds / idle %ds).",
             ", ".join(classic.clan_tags), classic.poll_seconds,
             settings.clan_tag, settings.poll_seconds, settings.idle_poll_seconds)

    last_auth_alert = 0.0
    next_classic = next_cwl = time.monotonic()
    while True:
        if time.monotonic() >= next_classic:
            poll_classic_wars(client, classic.clan_tags, dry_run=args.dry_run)
            next_classic = time.monotonic() + classic.poll_seconds
        if time.monotonic() >= next_cwl:
            cwl_interval = settings.poll_seconds
            try:
                if not run_cycle(client, settings, dry_run=args.dry_run):
                    cwl_interval = settings.idle_poll_seconds
            except coc.AuthError as exc:
                log.error("Auth API CoC gagal: %s", exc)
                now = time.time()
                if now - last_auth_alert > 3600:
                    try:
                        notify.send_whatsapp(
                            f"⚠️ Token API CoC bermasalah (HTTP {exc.status}). "
                            "Monitor CWL tetap jalan, notifikasi tertunda "
                            "sampai token diperbaiki.")
                        last_auth_alert = now
                    except Exception:  # noqa: BLE001
                        log.error("Gagal kirim peringatan token.")
            except Exception:  # noqa: BLE001 - coba lagi dengan interval normal
                log.exception("Cycle CWL gagal.")
            next_cwl = time.monotonic() + cwl_interval
        if args.once:
            break
        time.sleep(max(0, min(next_classic, next_cwl) - time.monotonic()))


if __name__ == "__main__":
    main()
