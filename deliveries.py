"""Durable WhatsApp outbox shared by Classic War and CWL."""
import json
import logging
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import db
import notify

log = logging.getLogger('coc-bot')
RETRY_SECONDS = 60


@contextmanager
def _cursor():
    conn = db.get_conn()
    try:
        with conn, conn.cursor() as cur:
            yield cur
    finally:
        conn.close()


def init_schema():
    sql = Path(__file__).with_suffix('.sql').read_text(encoding='utf-8')
    with _cursor() as cur:
        cur.execute(sql)


def _key(mode, clan_tag, identity, kind):
    parts = [part.astimezone(timezone.utc).isoformat() if isinstance(part, datetime) else part
             for part in identity]
    return mode, clan_tag, json.dumps(parts, separators=(',', ':')), kind


def is_published(mode, clan_tag, identity, kind):
    with _cursor() as cur:
        cur.execute('''SELECT 1 FROM notification_events
                       WHERE mode = %s AND clan_tag = %s AND identity = %s AND kind = %s''',
                    _key(mode, clan_tag, identity, kind))
        return cur.fetchone() is not None


def publish(mode, clan_tag, identity, kind, targets, build_body, *, dry_run=False,
            expires_at=None):
    targets = list(dict.fromkeys(targets))
    if dry_run:
        print(f"----- DRY RUN [{kind}] {mode.upper()} {clan_tag} → "
              f"{', '.join(targets) or '(tidak ada target)'} -----\n{build_body()}")
        return True
    if is_published(mode, clan_tag, identity, kind):
        return False
    # Freeze the route on first observation, even when notifications are disabled.
    body = build_body() if targets else ''
    with _cursor() as cur:
        cur.execute('''INSERT INTO notification_events
                           (mode, clan_tag, identity, kind, body, expires_at)
                       VALUES (%s, %s, %s, %s, %s, %s)
                       ON CONFLICT (mode, clan_tag, identity, kind) DO NOTHING
                       RETURNING id''', (*_key(mode, clan_tag, identity, kind), body, expires_at))
        row = cur.fetchone()
        if row is None:
            return False
        if targets:
            cur.execute('''INSERT INTO notification_deliveries (event_id, target)
                           SELECT %s, unnest(%s::text[])''', (row[0], targets))
    return True


def flush(routes):
    """Attempt due deliveries to current routes; return whether a retry remains."""
    destinations = [(mode, clan, target) for (mode, clan), targets in routes.items()
                    for target in targets]
    if not destinations:
        return False
    with _cursor() as cur:
        cur.execute('''SELECT e.id, e.mode, e.clan_tag, e.kind, e.body, e.expires_at, d.target,
                              d.next_attempt_at <= now() AS due
                       FROM notification_deliveries d
                       JOIN notification_events e ON e.id = d.event_id
                       JOIN unnest(%s::text[], %s::text[], %s::text[])
                           AS r(mode, clan_tag, target)
                           ON (e.mode, e.clan_tag, d.target) = (r.mode, r.clan_tag, r.target)
                       WHERE d.sent_at IS NULL AND (e.expires_at IS NULL OR e.expires_at > now())
                       ORDER BY e.id, d.target''', tuple(map(list, zip(*destinations))))
        pending = cur.fetchall()
    retry = False
    for event_id, mode, clan, kind, body, expires_at, target, due in pending:
        if expires_at is not None and datetime.now(timezone.utc) >= expires_at:
            continue
        if not due:
            retry = True
            continue
        try:
            response = notify.send_whatsapp(body, number=target)
            if isinstance(response, dict) and response.get('status') == 'ERROR':
                raise RuntimeError('Evolution API melaporkan ERROR.')
        except Exception as exc:  # noqa: BLE001 - tujuan lain tetap diproses
            retry = True
            log.error('Gagal kirim %s %s [%s] ke %s: %s', mode, clan, kind, target, exc)
            with _cursor() as cur:
                cur.execute('''UPDATE notification_deliveries
                               SET next_attempt_at = now() + %s * interval '1 second'
                               WHERE event_id = %s AND target = %s''',
                            (RETRY_SECONDS, event_id, target))
        else:
            with _cursor() as cur:
                cur.execute('''UPDATE notification_deliveries SET sent_at = now()
                               WHERE event_id = %s AND target = %s''', (event_id, target))
            log.info('Notifikasi %s %s [%s] diterima Evolution untuk %s.', mode, clan, kind, target)
    return retry
