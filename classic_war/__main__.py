"""Entry point monitor Classic War: python -m classic_war."""
import argparse
import logging
import time
from logging.handlers import RotatingFileHandler

import coc
from cwl.config import ROOT, load_dotenv

from . import storage
from .config import Settings
from .cycle import run_cycle

log = logging.getLogger("classic-war")


def main():
    parser = argparse.ArgumentParser(description="Monitor Classic War Clash of Clans")
    parser.add_argument("--once", action="store_true", help="satu cycle lalu keluar")
    parser.add_argument("--dry-run", action="store_true", help="tampilkan pesan tanpa WA atau Postgres")
    args = parser.parse_args()

    load_dotenv()
    try:
        settings = Settings.from_env()
        client = coc.CocClient()
    except ValueError as exc:
        parser.error(str(exc))
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.StreamHandler(),
                  RotatingFileHandler(ROOT / "classic-war.log",
                                      maxBytes=1024 * 1024, backupCount=3)])
    if not args.dry_run:
        storage.init_schema()
    log.info("Monitor Classic War mulai (%s, poll %ds).",
             ", ".join(settings.clan_tags), settings.poll_seconds)

    while True:
        failed = False
        for clan_tag in settings.clan_tags:
            try:
                run_cycle(client, clan_tag, dry_run=args.dry_run)
            except coc.AuthError as exc:
                failed = True
                log.error("%s: currentwar ditolak (HTTP %s). Periksa token, izin API, "
                          "dan pastikan war log klan publik.", clan_tag, exc.status)
            except Exception:  # noqa: BLE001 - lanjut ke klan berikutnya
                failed = True
                log.exception("Cycle Classic War gagal untuk %s.", clan_tag)
        if args.once:
            return int(failed)
        time.sleep(settings.poll_seconds)


if __name__ == "__main__":
    raise SystemExit(main())
