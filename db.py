"""PostgreSQL helpers for the cocbot database (Postgres di Docker A5)."""
import logging
import os
import subprocess

import psycopg2
import psycopg2.extras

log = logging.getLogger(__name__)

_pg_host_cache = {"host": None}


def resolve_pg_host():
    """IP container Postgres saat ini (via docker inspect), di-cache.

    IP bridge Docker bisa berubah kalau container dibuat ulang, jadi
    jangan hardcode di satu tempat saja: .env boleh berisi IP, tapi
    kalau koneksi gagal monitor akan refresh lewat docker inspect.
    """
    if _pg_host_cache["host"]:
        return _pg_host_cache["host"]
    host = os.environ.get("PG_HOST", "")
    if host and not host.startswith("docker:"):
        _pg_host_cache["host"] = host
        return host
    container = os.environ.get("PG_CONTAINER", "evolution_postgres")
    try:
        out = subprocess.run(
            ["docker", "inspect", "-f",
             "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}",
             container],
            capture_output=True, text=True, timeout=15)
        ip = out.stdout.strip()
        if ip:
            _pg_host_cache["host"] = ip
            return ip
    except Exception as exc:  # noqa: BLE001 - fallback ke .env/127.0.0.1
        log.warning("docker inspect gagal: %s", exc)
    return host or "127.0.0.1"


def refresh_pg_host():
    _pg_host_cache["host"] = None
    return resolve_pg_host()


def get_conn():
    """Koneksi baru; sekali refresh IP container kalau koneksi pertama gagal."""
    kwargs = dict(
        port=int(os.environ.get("PG_PORT", "5432")),
        user=os.environ.get("PG_USER", "evo"),
        password=os.environ.get("PG_PASSWORD", ""),
        dbname=os.environ.get("PG_DB", "cocbot"),
        connect_timeout=10,
    )
    try:
        return psycopg2.connect(host=resolve_pg_host(), **kwargs)
    except psycopg2.OperationalError:
        log.warning("Koneksi Postgres gagal, refresh IP container...")
        return psycopg2.connect(host=refresh_pg_host(), **kwargs)


def _dict_cur(conn):
    return conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)


def init_schema():
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "schema.sql"), encoding="utf-8") as f:
        sql = f.read()
    conn = get_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute(sql)
    finally:
        conn.close()


def upsert_season(season, clan_tag, league_id, league_name, state, *,
                  skip_historical_results=False):
    """Return the notification cutoff, set only when a scope is first inserted."""
    if not clan_tag:
        raise ValueError("A monitored clan tag is required")
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO seasons
                       (season, clan_tag, league_id, league_name, state, notify_since)
                   VALUES (%s, %s, %s, %s, %s, CASE WHEN %s THEN now() END)
                   ON CONFLICT (season, clan_tag) DO UPDATE
                   SET league_id = EXCLUDED.league_id,
                       league_name = EXCLUDED.league_name,
                       state = EXCLUDED.state,
                       updated_at = now()
                   RETURNING notify_since""",
                (season, clan_tag, league_id, league_name, state, skip_historical_results))
            notify_since = cur.fetchone()[0]
        conn.commit()
        return notify_since
    finally:
        conn.close()


def get_round(season, clan_tag, round_no):
    conn = get_conn()
    try:
        with _dict_cur(conn) as cur:
            cur.execute("SELECT * FROM rounds "
                        "WHERE season = %s AND clan_tag = %s AND round_no = %s",
                        (season, clan_tag, round_no))
            return cur.fetchone()
    finally:
        conn.close()


def upsert_round(season, round_no, war_tag, clan_tag, opponent_tag,
                 opponent_name, opponent_level, team_size, state,
                 prep_start, start_time, end_time):
    conn = get_conn()
    try:
        with _dict_cur(conn) as cur:
            cur.execute(
                """INSERT INTO rounds
                   (season, round_no, war_tag, clan_tag, opponent_tag,
                    opponent_name, opponent_level, team_size, state,
                    prep_start, start_time, end_time)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (season, clan_tag, round_no) DO UPDATE SET
                       war_tag = EXCLUDED.war_tag,
                       opponent_tag = EXCLUDED.opponent_tag,
                       opponent_name = EXCLUDED.opponent_name,
                       opponent_level = EXCLUDED.opponent_level,
                       team_size = EXCLUDED.team_size,
                       state = EXCLUDED.state,
                       prep_start = EXCLUDED.prep_start,
                       start_time = EXCLUDED.start_time,
                       end_time = EXCLUDED.end_time,
                       updated_at = now()
                   RETURNING id""",
                (season, round_no, war_tag, clan_tag, opponent_tag,
                 opponent_name, opponent_level, team_size, state,
                 prep_start, start_time, end_time))
            row_id = cur.fetchone()["id"]
        conn.commit()
        return row_id
    finally:
        conn.close()


def update_round_scores(round_id, our_stars, our_dest, our_attacks,
                        opp_stars, opp_dest, opp_attacks):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """UPDATE rounds SET our_stars = %s, our_destruction = %s,
                       our_attacks = %s, opp_stars = %s,
                       opp_destruction = %s, opp_attacks = %s,
                       updated_at = now() WHERE id = %s""",
                (our_stars, our_dest, our_attacks,
                 opp_stars, opp_dest, opp_attacks, round_id))
        conn.commit()
    finally:
        conn.close()


def save_roster(round_id, members):
    """Simpan roster klan kita untuk satu round (ganti isi lama)."""
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM round_members WHERE round_id = %s",
                        (round_id,))
            for m in members:
                cur.execute(
                    """INSERT INTO round_members
                       (round_id, player_tag, player_name, town_hall)
                       VALUES (%s, %s, %s, %s)
                       ON CONFLICT (round_id, player_tag) DO NOTHING""",
                    (round_id, m.get("tag"), m.get("name"),
                     m.get("townhallLevel")))
        conn.commit()
    finally:
        conn.close()


def get_roster(round_id):
    conn = get_conn()
    try:
        with _dict_cur(conn) as cur:
            cur.execute(
                "SELECT player_tag, player_name, town_hall "
                "FROM round_members WHERE round_id = %s ORDER BY player_name",
                (round_id,))
            return cur.fetchall()
    finally:
        conn.close()


def save_round_player_stats(round_id, players):
    """Ganti snapshot final satu ronde secara atomik."""
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM round_player_stats WHERE round_id = %s", (round_id,))
            cur.executemany(
                """INSERT INTO round_player_stats
                   (round_id, player_tag, player_name, attacks, stars, destruction_total,
                    three_stars, zero_stars, one_star)
                   VALUES (%(round_id)s, %(player_tag)s, %(player_name)s, %(attacks)s,
                           %(stars)s, %(destruction_total)s, %(three_stars)s,
                           %(zero_stars)s, %(one_star)s)""",
                [dict(player, round_id=round_id) for player in players])
        conn.commit()
    finally:
        conn.close()


def get_round_player_stats(round_id):
    conn = get_conn()
    try:
        with _dict_cur(conn) as cur:
            cur.execute("SELECT * FROM round_player_stats WHERE round_id = %s", (round_id,))
            return cur.fetchall()
    finally:
        conn.close()


def is_season_summary_notified(season, clan_tag):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM season_summary_notifications "
                        "WHERE season = %s AND clan_tag = %s", (season, clan_tag))
            return cur.fetchone() is not None
    finally:
        conn.close()


def mark_season_summary_notified(season, clan_tag, target, body):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO season_summary_notifications (season, clan_tag, target, body)
                   VALUES (%s, %s, %s, %s)
                   ON CONFLICT (season, clan_tag) DO NOTHING""",
                (season, clan_tag, target, body))
        conn.commit()
    finally:
        conn.close()


def save_war_result(season, monitor_clan_tag, round_no, war_tag, clan_tag,
                    clan_name, stars, destruction, attacks):
    if not monitor_clan_tag:
        raise ValueError("A monitored clan tag is required")
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO war_results
                   (season, monitor_clan_tag, round_no, war_tag, clan_tag,
                    clan_name, stars, destruction, attacks)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (season, monitor_clan_tag, round_no, clan_tag) DO UPDATE SET
                       stars = EXCLUDED.stars,
                       destruction = EXCLUDED.destruction,
                       attacks = EXCLUDED.attacks""",
                (season, monitor_clan_tag, round_no, war_tag, clan_tag,
                 clan_name, stars, destruction, attacks))
        conn.commit()
    finally:
        conn.close()


def has_war_results(season, monitor_clan_tag, round_no):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT EXISTS (SELECT 1 FROM war_results "
                        "WHERE season = %s AND monitor_clan_tag = %s "
                        "AND round_no = %s AND monitor_clan_tag <> '')",
                        (season, monitor_clan_tag, round_no))
            return cur.fetchone()[0]
    finally:
        conn.close()


def standings_rows(season, monitor_clan_tag):
    """Klasemen musim: total bintang, tiebreak rata-rata destruction."""
    conn = get_conn()
    try:
        with _dict_cur(conn) as cur:
            cur.execute(
                """SELECT clan_tag, clan_name,
                          SUM(stars) AS stars,
                          AVG(destruction) AS destruction
                   FROM war_results
                   WHERE season = %s AND monitor_clan_tag = %s AND monitor_clan_tag <> ''
                   GROUP BY clan_tag, clan_name
                   ORDER BY stars DESC, destruction DESC""",
                (season, monitor_clan_tag))
            return cur.fetchall()
    finally:
        conn.close()


def is_notified(round_id, kind):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM notifications "
                        "WHERE round_id = %s AND kind = %s",
                        (round_id, kind))
            return cur.fetchone() is not None
    finally:
        conn.close()


def mark_notified(round_id, kind, target, body):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO notifications (round_id, kind, target, body)
                   VALUES (%s, %s, %s, %s)
                   ON CONFLICT (round_id, kind) DO NOTHING""",
                (round_id, kind, target, body))
        conn.commit()
    finally:
        conn.close()
