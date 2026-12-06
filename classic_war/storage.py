"""Arsip war dan riwayat notifikasi Classic War di Postgres."""
from contextlib import closing
from pathlib import Path

from psycopg2.extras import Json

from db import get_conn


def init_schema():
    sql = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")
    with closing(get_conn()) as conn, conn, conn.cursor() as cur:
        cur.execute(sql)


def save_war(war, payload):
    """Simpan metadata terbaru dan setiap payload currentwar yang berbeda."""
    with closing(get_conn()) as conn, conn, conn.cursor() as cur:
        # Upsert mengunci war hingga commit, sehingga dua poll tidak membuat snapshot duplikat.
        cur.execute(
            """INSERT INTO classic_wars
                   (clan_tag, opponent_tag, start_time, preparation_start, end_time,
                    state, team_size, attacks_per_member)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (clan_tag, opponent_tag, start_time) DO UPDATE SET
                   preparation_start = EXCLUDED.preparation_start,
                   end_time = EXCLUDED.end_time,
                   state = EXCLUDED.state,
                   team_size = EXCLUDED.team_size,
                   attacks_per_member = EXCLUDED.attacks_per_member,
                   last_observed_at = GREATEST(clock_timestamp(),
                       classic_wars.last_observed_at + INTERVAL '1 microsecond')""",
            (*war.key, war.preparation_start, war.ends_at, war.state, war.team_size,
             war.attacks_per_member))
        cur.execute(
            """WITH observation AS (
                   SELECT clan_tag, opponent_tag, start_time, end_time, team_size,
                          attacks_per_member, last_observed_at AS observed_at, %s::jsonb AS payload
                   FROM classic_wars
                   WHERE clan_tag = %s AND opponent_tag = %s AND start_time = %s
               ), matched AS (
                   UPDATE classic_war_snapshots AS s SET last_observed_at = o.observed_at
                   FROM observation AS o
                   WHERE (s.clan_tag, s.opponent_tag, s.start_time) =
                         (o.clan_tag, o.opponent_tag, o.start_time)
                     AND s.payload = o.payload
                   RETURNING 1
               )
               INSERT INTO classic_war_snapshots
                   (clan_tag, opponent_tag, start_time, end_time, team_size, attacks_per_member,
                    first_observed_at, last_observed_at, payload)
               SELECT clan_tag, opponent_tag, start_time, end_time, team_size, attacks_per_member,
                      observed_at, observed_at, payload
               FROM observation
               WHERE NOT EXISTS (SELECT 1 FROM matched)""",
            (Json(payload), *war.key))


def save_clan_profiles(war_key, profiles):
    """Simpan profil mentah terbaru per tag untuk war yang sudah diarsipkan."""
    if not profiles:
        return
    with closing(get_conn()) as conn, conn, conn.cursor() as cur:
        cur.executemany(
            """INSERT INTO classic_war_clan_profiles
                   (clan_tag, opponent_tag, start_time, profile_tag, payload)
               VALUES (%s, %s, %s, %s, %s::jsonb)
               ON CONFLICT (clan_tag, opponent_tag, start_time, profile_tag) DO UPDATE SET
                   payload = EXCLUDED.payload,
                   observed_at = clock_timestamp()""",
            [(*war_key, tag, Json(payload)) for tag, payload in profiles.items()])


def is_notified(war_key, kind):
    with closing(get_conn()) as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT 1 FROM classic_war_notifications
               WHERE clan_tag = %s AND opponent_tag = %s AND start_time = %s AND kind = %s""",
            (*war_key, kind))
        return cur.fetchone() is not None


def mark_notified(war_key, kind, target, body):
    with closing(get_conn()) as conn, conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO classic_war_notifications
               (clan_tag, opponent_tag, start_time, kind, target, body)
               VALUES (%s, %s, %s, %s, %s, %s)
               ON CONFLICT (clan_tag, opponent_tag, start_time, kind) DO NOTHING""",
            (*war_key, kind, target, body))
