"""Pengiriman notifikasi CWL dan pencatatan round+kind."""
import logging
from datetime import datetime, timedelta

import db
import notify

from .war import WIB

log = logging.getLogger("coc-bot")


def send_notification(kind, round_id, text, trigger_time, dry_run=False):
    """Kirim sekali per round+kind dan tandai hanya jika pengiriman sukses."""
    if db.is_notified(round_id, kind):
        log.info("Notifikasi %s round_id=%s sudah terkirim, skip.",
                 kind, round_id)
        return False
    if (trigger_time is not None
            and datetime.now(WIB) > trigger_time + timedelta(minutes=15)):
        text += ("\n\nℹ️ Notifikasi ini terlambat "
                 "(A5 sempat mati/restart).")
    if dry_run:
        print(f"----- DRY RUN [{kind}] -----")
        print(text)
        print("------------------------")
        return True
    target = notify.default_target()
    try:
        resp = notify.send_whatsapp(text, number=target)
    except Exception as exc:  # noqa: BLE001 - retry di cycle berikut
        log.error("Gagal kirim notifikasi %s: %s", kind, exc)
        return False
    log.info("Notifikasi %s terkirim: %s", kind, resp)
    db.mark_notified(round_id, kind, target, text)
    return True


def send_season_summary(season, clan_tag, text, *, dry_run=False) -> bool:
    if dry_run:
        print("----- DRY RUN [season summary] -----")
        print(text)
        print("------------------------------------")
        return False

    target = notify.default_target()
    try:
        resp = notify.send_whatsapp(text, number=target)
    except Exception as exc:  # noqa: BLE001 - retry di cycle berikut
        log.error("Gagal kirim rekap CWL %s: %s", season, exc)
        return False
    if isinstance(resp, dict) and resp.get("status") == "ERROR":
        log.error("Evolution API melaporkan ERROR untuk rekap CWL %s.", season)
        return False
    db.mark_season_summary_notified(season, clan_tag, target, text)
    log.info("Rekap CWL %s tercatat terkirim untuk %s.", season, clan_tag)
    return True
