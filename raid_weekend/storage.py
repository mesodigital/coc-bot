"""Keep the last roster observed during each raid, including across restarts."""
import json
from contextlib import closing
from pathlib import Path

import db


def init_schema():
    sql = Path(__file__).with_suffix('.sql').read_text(encoding='utf-8')
    with closing(db.get_conn()) as conn, conn, conn.cursor() as cur:
        cur.execute(sql)


def save_roster(clan_tag, start, observed_at, roster):
    with closing(db.get_conn()) as conn, conn, conn.cursor() as cur:
        cur.execute('''INSERT INTO raid_rosters (clan_tag, start_time, observed_at, roster)
                       VALUES (%s, %s, %s, %s)
                       ON CONFLICT (clan_tag, start_time) DO UPDATE
                       SET observed_at = EXCLUDED.observed_at, roster = EXCLUDED.roster
                       WHERE raid_rosters.observed_at < EXCLUDED.observed_at''',
                    (clan_tag, start, observed_at, json.dumps(roster)))


def load_roster(clan_tag, start):
    with closing(db.get_conn()) as conn, conn, conn.cursor() as cur:
        cur.execute('SELECT roster FROM raid_rosters WHERE clan_tag = %s AND start_time = %s',
                    (clan_tag, start))
        row = cur.fetchone()
    return row[0] if row else None
