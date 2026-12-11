"""Entry point monitor Classic War: python -m classic_war."""
import argparse
import logging
import time
from logging.handlers import RotatingFileHandler

import app_config
import coc
import deliveries
from cwl.config import ROOT

from . import storage
from .cycle import run_cycle

log = logging.getLogger("classic-war")


def main():
    parser = argparse.ArgumentParser(description="Monitor Classic War Clash of Clans")
    parser.add_argument("--once", action="store_true", help="satu cycle lalu keluar")
    parser.add_argument("--dry-run", action="store_true", help="tampilkan pesan tanpa WA atau Postgres")
    args = parser.parse_args()

    try:
        clans = app_config.load_config().classic
        if not clans:
            raise ValueError("Tidak ada klan Classic War yang dikonfigurasi.")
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
        deliveries.init_schema()
    log.info("Monitor Classic War mulai (%s).",
             ", ".join(f"{clan.clan_tag}, poll {clan.poll_seconds}s" for clan in clans))
    routes = {("classic", clan.clan_tag): clan.targets for clan in clans}
    next_poll = dict.fromkeys((clan.clan_tag for clan in clans), time.monotonic())

    while True:
        now = time.monotonic()
        failed = False
        for clan in clans:
            clan_tag = clan.clan_tag
            if now < next_poll[clan_tag]:
                continue
            try:
                run_cycle(client, clan_tag, dry_run=args.dry_run, targets=clan.targets,
                          reminder_seconds=clan.reminder_seconds)
            except coc.AuthError as exc:
                failed = True
                log.error("%s: currentwar ditolak (HTTP %s). Periksa token, izin API, "
                          "dan pastikan war log klan publik.", clan_tag, exc.status)
            except Exception:  # noqa: BLE001 - lanjut ke klan berikutnya
                failed = True
                log.exception("Cycle Classic War gagal untuk %s.", clan_tag)
            next_poll[clan_tag] = time.monotonic() + clan.poll_seconds
        retry = False
        if not args.dry_run:
            try:
                retry = deliveries.flush(routes)
            except Exception:  # noqa: BLE001 - coba lagi di loop berikutnya
                retry = failed = True
                log.exception("Pengiriman antrean Classic War gagal.")
        if args.once:
            return int(failed or retry)
        delay = max(0, min(next_poll.values()) - time.monotonic())
        time.sleep(min(delay, deliveries.RETRY_SECONDS) if retry else delay)


if __name__ == "__main__":
    raise SystemExit(main())
