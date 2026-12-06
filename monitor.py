#!/usr/bin/env python3
"""Entry point monitor CWL, dijalankan langsung atau via systemd."""
import argparse
import logging
import time
from logging.handlers import RotatingFileHandler

import coc
import db
import notify
from cwl.config import ROOT, Settings, load_dotenv
from cwl.cycle import run_cycle

log = logging.getLogger("coc-bot")


def main():
    ap = argparse.ArgumentParser(description="Monitor CWL Clash of Clans")
    ap.add_argument("--once", action="store_true",
                    help="satu cycle lalu keluar")
    ap.add_argument("--dry-run", action="store_true",
                    help="jangan kirim WA, tampilkan pesan saja")
    ap.add_argument("--test-notify", action="store_true",
                    help="kirim satu pesan tes ke WA lalu keluar")
    args = ap.parse_args()

    load_dotenv()
    settings = Settings.from_env()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.StreamHandler(),
                  RotatingFileHandler(ROOT / "monitor.log",
                                      maxBytes=1024 * 1024, backupCount=3)])
    log.info("COC-BOT mulai (clan %s, poll %ds).",
             settings.clan_tag, settings.poll_seconds)

    if args.test_notify:
        resp = notify.send_whatsapp(
            "🔧 Tes notifikasi COC-BOT — monitor CWL CP Clan aktif di server A5.")
        print("Test terkirim:", resp)
        return

    client = coc.CocClient()
    db.init_schema()
    log.info("Skema database cocbot OK.")

    last_auth_alert = 0.0
    while True:
        try:
            run_cycle(client, settings, dry_run=args.dry_run)
        except coc.AuthError as exc:
            log.error("Auth API CoC gagal: %s", exc)
            now = time.time()
            if now - last_auth_alert > 3600:
                try:
                    notify.send_whatsapp(
                        "⚠️ Token API CoC bermasalah (HTTP 403). "
                        "Monitor CWL tetap jalan, notifikasi tertunda "
                        "sampai token diperbaiki.")
                    last_auth_alert = now
                except Exception:  # noqa: BLE001
                    log.error("Gagal kirim peringatan token.")
        except Exception:  # noqa: BLE001 - jangan matikan loop
            log.exception("Cycle gagal.")
        if args.once:
            break
        time.sleep(settings.poll_seconds)


if __name__ == "__main__":
    main()
