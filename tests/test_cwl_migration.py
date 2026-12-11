import json
import os
import subprocess
import unittest
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

from psycopg2.extensions import adapt

import db


SEASON = "2026-12"
CLAN_A = "#PYY"
CLAN_B = "#QGG"
PARTICIPANT = "#JCU"

# Frozen v1 fixture, deliberately independent of the schema under test.
V1_SCHEMA = """
CREATE TABLE seasons (
    season TEXT PRIMARY KEY, league_id INT, league_name TEXT, state TEXT,
    updated_at TIMESTAMPTZ DEFAULT now()
);
CREATE TABLE rounds (
    id SERIAL PRIMARY KEY, season TEXT NOT NULL, round_no INT NOT NULL,
    war_tag TEXT NOT NULL, clan_tag TEXT NOT NULL, opponent_tag TEXT, opponent_name TEXT,
    opponent_level INT, team_size INT, state TEXT, prep_start TIMESTAMPTZ,
    start_time TIMESTAMPTZ, end_time TIMESTAMPTZ, our_stars INT, our_destruction NUMERIC(5,2),
    our_attacks INT, opp_stars INT, opp_destruction NUMERIC(5,2), opp_attacks INT,
    created_at TIMESTAMPTZ DEFAULT now(), updated_at TIMESTAMPTZ DEFAULT now(),
    UNIQUE (season, round_no)
);
CREATE TABLE round_members (
    id SERIAL PRIMARY KEY, round_id INT REFERENCES rounds(id) ON DELETE CASCADE,
    player_tag TEXT NOT NULL, player_name TEXT, town_hall INT, UNIQUE (round_id, player_tag)
);
CREATE TABLE war_results (
    id SERIAL PRIMARY KEY, season TEXT NOT NULL, round_no INT NOT NULL, war_tag TEXT NOT NULL,
    clan_tag TEXT NOT NULL, clan_name TEXT, stars INT, destruction NUMERIC(5,2), attacks INT,
    UNIQUE (season, round_no, clan_tag)
);
CREATE TABLE notifications (
    id SERIAL PRIMARY KEY, round_id INT REFERENCES rounds(id) ON DELETE CASCADE,
    kind TEXT NOT NULL, sent_at TIMESTAMPTZ DEFAULT now(), target TEXT, body TEXT,
    UNIQUE (round_id, kind)
);
CREATE TABLE round_player_stats (
    round_id INT REFERENCES rounds(id) ON DELETE CASCADE, player_tag TEXT NOT NULL,
    player_name TEXT NOT NULL, attacks INT NOT NULL, stars INT NOT NULL,
    destruction_total NUMERIC(7,2) NOT NULL, three_stars INT NOT NULL, zero_stars INT NOT NULL,
    one_star INT NOT NULL, PRIMARY KEY (round_id, player_tag)
);
CREATE TABLE season_summary_notifications (
    season TEXT NOT NULL, clan_tag TEXT NOT NULL, sent_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    target TEXT NOT NULL, body TEXT NOT NULL, PRIMARY KEY (season, clan_tag)
);
CREATE INDEX idx_rounds_season ON rounds(season, round_no);
CREATE INDEX idx_war_results_season ON war_results(season, round_no);
"""

V1_DATA = """
INSERT INTO seasons (season, league_id, league_name, state) VALUES
    ('2026-10', 1, 'Unknown owner', 'ended'),
    ('2026-11', 2, 'Conflicting owners', 'ended'),
    ('2026-12', 3, 'Known owner', 'ended');
INSERT INTO rounds (season, round_no, war_tag, clan_tag, state, our_stars) VALUES
    ('2026-12', 1, '#WAR1', '#PYY', 'warEnded', 5),
    ('2026-12', 2, '#WAR2', '#PYY', 'warEnded', 7),
    ('2026-11', 1, '#WAR1', '#PYY', 'warEnded', 8),
    ('2026-11', 2, '#WAR2', '#QGG', 'warEnded', 9);
INSERT INTO war_results (season, round_no, war_tag, clan_tag, clan_name, stars, destruction, attacks)
VALUES
    ('2026-12', 1, '#WAR1', '#PYY', 'A', 5, 80, 2),
    ('2026-12', 3, '#WAR3', '#QGG', 'B', 3, 90, 2),
    ('2026-11', 1, '#WAR1', '#PYY', 'A', 8, 100, 3),
    ('2026-10', 1, '#WAR1', '#QGG', 'B', 4, 50, 2);
INSERT INTO round_members (round_id, player_tag, player_name, town_hall)
VALUES (1, '#PLAYER', 'Player', 13);
INSERT INTO notifications (round_id, kind, target, body)
VALUES (1, 'result', 'group', 'Old result');
INSERT INTO round_player_stats VALUES (1, '#PLAYER', 'Player', 2, 5, 170, 1, 0, 0);
INSERT INTO season_summary_notifications (season, clan_tag, target, body) VALUES
    ('2026-12', '#PYY', 'group', 'Old summary'),
    ('2026-10', '#QGG', 'group', 'Not ownership proof');
"""


class StorageContractTests(unittest.TestCase):
    @patch.object(db, "get_conn")
    def test_cutoff_is_returned_to_the_caller(self, get_conn):
        conn = get_conn.return_value
        cur = conn.cursor.return_value.__enter__.return_value
        cutoff = datetime(2026, 12, 1, tzinfo=timezone.utc)
        cur.fetchone.return_value = (cutoff,)
        self.assertIs(db.upsert_season(SEASON, CLAN_A, 1, "League", "inWar",
                                       skip_historical_results=True), cutoff)
        conn.commit.assert_called_once_with()
        conn.close.assert_called_once_with()

    @patch.object(db, "get_conn")
    def test_writes_cannot_use_reserved_migration_scope(self, get_conn):
        with self.assertRaises(ValueError):
            db.upsert_season(SEASON, "", 1, "League", "inWar")
        with self.assertRaises(ValueError):
            db.save_war_result(SEASON, "", 1, "#WAR", CLAN_A, "A", 1, 20, 1)
        get_conn.assert_not_called()


@unittest.skipUnless(os.getenv("CWL_TEST_PGLITE") or os.getenv("CLASSIC_WAR_TEST_PGLITE"),
                     "Set CWL_TEST_PGLITE to a local PGlite ESM entry point")
class PostgresMigrationTests(unittest.TestCase):
    def setUp(self):
        # Like the Classic harness, replay the actual SQL emitted by the Python
        # helpers on an isolated PostgreSQL engine. Never call the real get_conn.
        self.statements = []
        conn = MagicMock()
        self.cur = conn.cursor.return_value.__enter__.return_value
        self.cur.execute.side_effect = self.execute
        self.cur.fetchone.return_value = {"id": 0, 0: None}

        def begin():
            self.execute("BEGIN")
            return conn

        def finish(exc_type, *_):
            self.execute("ROLLBACK" if exc_type else "COMMIT")

        conn.__enter__.side_effect = begin
        conn.__exit__.side_effect = finish
        override = patch.object(db, "get_conn", return_value=conn)
        override.start()
        self.addCleanup(override.stop)

    def execute(self, sql, params=None):
        if params is not None:
            sql %= tuple(adapt(value).getquoted().decode("ascii") for value in params)
        self.statements.append(sql)
        return len(self.statements) - 1

    def capture(self, helper, *args, **kwargs):
        index = len(self.statements)
        helper(*args, **kwargs)
        return index

    def run_sql(self, errors=None):
        run = subprocess.run(["node", "--input-type=module", "-e", """
            import { readFileSync } from 'node:fs';
            import { pathToFileURL } from 'node:url';
            const entry = process.env.CWL_TEST_PGLITE || process.env.CLASSIC_WAR_TEST_PGLITE;
            const { PGlite } = await import(pathToFileURL(entry).href);
            const db = new PGlite();
            try {
                const { statements, errors } = JSON.parse(readFileSync(0, 'utf8'));
                const results = [];
                for (const [index, sql] of statements.entries()) {
                    try {
                        results.push((await db.exec(sql)).at(-1)?.rows ?? []);
                    } catch (error) {
                        if (error.code !== errors[index]) throw error;
                        results.push({ error: error.code });
                    }
                }
                console.log(JSON.stringify(results));
            } finally {
                await db.close();
            }
        """], input=json.dumps(dict(statements=self.statements, errors=errors or {})),
            capture_output=True, encoding="utf-8", timeout=45)
        self.assertEqual(run.returncode, 0, run.stderr)
        return json.loads(run.stdout)

    def test_fresh_startup_scopes_rounds_seasons_and_standings(self):
        db.init_schema()
        db.init_schema()
        insert_a = self.capture(db.upsert_season, SEASON, CLAN_A, 1, "A", "inWar",
                                skip_historical_results=True)
        update_a = self.capture(db.upsert_season, SEASON, CLAN_A, 1, "A", "ended")
        insert_b = self.capture(db.upsert_season, SEASON, CLAN_B, 2, "B", "inWar")
        update_b = self.capture(db.upsert_season, SEASON, CLAN_B, 2, "B", "ended",
                                skip_historical_results=True)

        def put_round(clan, war_tag):
            return self.capture(db.upsert_round, SEASON, 1, war_tag, clan, PARTICIPANT,
                                "Other", 2, 15, "warEnded", None, None, None)

        first_a = put_round(CLAN_A, "#W1")
        first_b = put_round(CLAN_B, "#W2")
        second_a = put_round(CLAN_A, "#W3")
        round_a = self.capture(db.get_round, SEASON, CLAN_A, 1)
        round_b = self.capture(db.get_round, SEASON, CLAN_B, 1)
        no_round = self.capture(db.get_round, SEASON, PARTICIPANT, 1)

        def put_result(clan, war_tag, stars):
            db.save_war_result(SEASON, clan, 1, war_tag, PARTICIPANT, "Other", stars, 70, 2)

        put_result(CLAN_A, "#W3", 1)
        put_result(CLAN_A, "#W3", 5)
        no_result = self.capture(db.has_war_results, SEASON, CLAN_B, 1)
        put_result(CLAN_B, "#W2", 8)
        has_result = self.capture(db.has_war_results, SEASON, CLAN_B, 1)
        standing_a = self.capture(db.standings_rows, SEASON, CLAN_A)
        standing_b = self.capture(db.standings_rows, SEASON, CLAN_B)

        rows = self.run_sql()
        self.assertIsNotNone(rows[insert_a][0]["notify_since"])
        self.assertEqual(rows[insert_a], rows[update_a])
        self.assertEqual(rows[insert_b], [{"notify_since": None}])
        self.assertEqual(rows[insert_b], rows[update_b])
        self.assertEqual(rows[first_a], rows[second_a])
        self.assertNotEqual(rows[first_a], rows[first_b])
        self.assertEqual(rows[round_a][0]["war_tag"], "#W3")
        self.assertEqual(rows[round_b][0]["war_tag"], "#W2")
        self.assertEqual(rows[no_round], [])
        self.assertEqual(rows[no_result], [{"exists": False}])
        self.assertEqual(rows[has_result], [{"exists": True}])
        self.assertEqual([(r["clan_tag"], r["stars"]) for r in rows[standing_a]], [(PARTICIPANT, 5)])
        self.assertEqual([(r["clan_tag"], r["stars"]) for r in rows[standing_b]], [(PARTICIPANT, 8)])

    def test_v1_upgrade_preserves_history_and_only_assigns_supported_owners(self):
        self.execute(V1_SCHEMA)
        self.execute(V1_DATA)
        preserved = ("rounds ORDER BY id", "round_members ORDER BY id", "notifications ORDER BY id",
                     "round_player_stats ORDER BY round_id", "season_summary_notifications ORDER BY season")
        before = [self.execute(f"SELECT * FROM {table}") for table in preserved]
        old_seasons = self.execute("SELECT to_jsonb(s) AS data FROM seasons s ORDER BY season")
        old_results = self.execute("SELECT to_jsonb(w) AS data FROM war_results w ORDER BY id")
        db.init_schema()
        db.init_schema()
        after = [self.execute(f"SELECT * FROM {table}") for table in preserved]
        new_seasons = self.execute("SELECT to_jsonb(s) - 'clan_tag' - 'notify_since' AS data "
                                   "FROM seasons s ORDER BY season")
        new_results = self.execute("SELECT to_jsonb(w) - 'monitor_clan_tag' AS data "
                                   "FROM war_results w ORDER BY id")
        season_owners = self.execute("SELECT season, clan_tag, notify_since FROM seasons ORDER BY season")
        result_owners = self.execute("SELECT id, monitor_clan_tag FROM war_results ORDER BY id")
        migrated = self.capture(db.upsert_season, SEASON, CLAN_A, 3, "Updated", "ended",
                                skip_historical_results=True)
        new_clan = self.capture(db.upsert_season, SEASON, CLAN_B, 4, "New", "inWar",
                                skip_historical_results=True)
        legacy_id = self.capture(db.upsert_round, SEASON, 1, "#WAR1", CLAN_A, None,
                                 None, None, None, "warEnded", None, None, None)
        new_id = self.capture(db.upsert_round, SEASON, 1, "#NEW", CLAN_B, None,
                              None, None, None, "inWar", None, None, None)
        db.init_schema()  # New scopes must not change the old ownership decision.
        confirmed_owners = self.execute("SELECT id, monitor_clan_tag FROM war_results ORDER BY id")
        legacy_standing = self.capture(db.standings_rows, SEASON, CLAN_A)
        new_standing = self.capture(db.standings_rows, SEASON, CLAN_B)
        ambiguous = self.capture(db.standings_rows, "2026-11", CLAN_A)
        orphan = self.capture(db.standings_rows, "2026-10", "")
        no_results = self.capture(db.has_war_results, "2026-10", "", 1)
        backfilled = self.capture(db.has_war_results, SEASON, CLAN_A, 3)
        db.save_war_result(SEASON, CLAN_B, 3, "#NEW", CLAN_B, "B", 99, 90, 2)
        revised_a = self.capture(db.standings_rows, SEASON, CLAN_A)
        revised_b = self.capture(db.standings_rows, SEASON, CLAN_B)

        rows = self.run_sql()
        for previous, current in zip(before, after):
            self.assertEqual(rows[previous], rows[current])
        self.assertEqual(rows[old_seasons], rows[new_seasons])
        self.assertEqual(rows[old_results], rows[new_results])
        self.assertEqual(rows[season_owners], [
            {"season": season, "clan_tag": owner, "notify_since": None}
            for season, owner in [("2026-10", ""), ("2026-11", ""), (SEASON, CLAN_A)]
        ])
        self.assertEqual(rows[result_owners], [
            {"id": id_, "monitor_clan_tag": owner}
            for id_, owner in enumerate([CLAN_A, CLAN_A, "", ""], 1)
        ])
        self.assertEqual(rows[result_owners], rows[confirmed_owners])
        self.assertEqual(rows[migrated], [{"notify_since": None}])
        self.assertIsNotNone(rows[new_clan][0]["notify_since"])
        self.assertEqual(rows[legacy_id], [{"id": 1}])
        self.assertGreater(rows[new_id][0]["id"], 4)
        self.assertEqual([(r["clan_tag"], r["stars"]) for r in rows[legacy_standing]],
                         [(CLAN_A, 5), (CLAN_B, 3)])
        for index in (new_standing, ambiguous, orphan):
            self.assertEqual(rows[index], [])
        self.assertEqual(rows[no_results], [{"exists": False}])
        self.assertEqual(rows[backfilled], [{"exists": True}])
        self.assertEqual(rows[legacy_standing], rows[revised_a])
        self.assertEqual([(r["clan_tag"], r["stars"]) for r in rows[revised_b]], [(CLAN_B, 99)])

    def test_failed_upgrade_leaves_v1_intact_and_can_be_retried(self):
        self.execute(V1_SCHEMA)
        self.execute(V1_DATA)
        season_keys = "SELECT * FROM seasons ORDER BY season"
        round_keys = "SELECT conname FROM pg_constraint WHERE conrelid = 'rounds'::regclass ORDER BY conname"
        before_seasons = self.execute(season_keys)
        before_rounds = self.execute(round_keys)
        # Inject a failing statement after the migration SQL, before commit.
        def fail_after_migration(sql):
            self.execute(sql)
            self.execute("SELECT 1 / 0")
            raise RuntimeError("injected migration failure")

        startup = len(self.statements)
        self.cur.execute.side_effect = fail_after_migration
        with self.assertRaisesRegex(RuntimeError, "injected migration failure"):
            db.init_schema()
        self.cur.execute.side_effect = self.execute
        self.assertEqual(self.statements[startup], "BEGIN")
        self.assertEqual(self.statements[startup + 3], "ROLLBACK")
        after_seasons = self.execute(season_keys)
        after_rounds = self.execute(round_keys)
        db.init_schema()
        retried = self.capture(db.has_war_results, SEASON, CLAN_A, 1)
        rows = self.run_sql({startup + 2: "22012"})
        self.assertEqual(rows[startup + 2], {"error": "22012"})
        self.assertEqual(rows[before_seasons], rows[after_seasons])
        self.assertEqual(rows[before_rounds], rows[after_rounds])
        self.assertEqual(rows[retried], [{"exists": True}])
