import json
import os
import subprocess
import unittest
from copy import deepcopy
from unittest.mock import ANY, MagicMock, patch

from psycopg2.extensions import adapt
from psycopg2.extras import Json

from classic_war import storage
from classic_war.war import War

CLAN = "#OURS"
OPPONENT = "#THEIRS"


def current_war():
    return {
        "state": "warEnded", "teamSize": 3, "attacksPerMember": 2,
        "preparationStartTime": "20261202T110000.000Z",
        "startTime": "20261203T110000.000Z", "endTime": "20261204T110000.000Z",
        "clan": {"tag": OPPONENT, "name": "Lawan", "members": [
            {"tag": "#OTHER", "name": "Lawan", "attacks": [{"stars": 3}]},
        ]},
        "opponent": {"tag": CLAN, "name": "Kita", "stars": 3, "members": [
            {"tag": "#ARI", "name": "Ari", "attacks": [
                {"stars": 3, "defenderTag": "#OTHER", "order": 1},
                {"stars": 2, "defenderTag": "#OTHER", "order": 3},
            ]},
            {"tag": "#BIMA", "name": "Bima"},
            {"tag": "#CITRA", "name": "Citra", "attacks": None},
        ]},
    }


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.payload = current_war()
        self.war = War.from_payload(self.payload, CLAN)
        self.conn = MagicMock()
        self.cur = self.conn.cursor.return_value.__enter__.return_value
        get_conn = patch.object(storage, "get_conn", return_value=self.conn)
        self.get_conn = get_conn.start()
        self.addCleanup(get_conn.stop)

    def test_upserts_war_and_writes_unmodified_jsonb_in_one_transaction(self):
        storage.save_war(self.war, self.payload)

        key = (CLAN, OPPONENT, self.war.starts_at)
        (war_sql, war_params), (snapshot_sql, snapshot_params) = [
            call.args for call in self.cur.execute.call_args_list
        ]
        self.assertIn("INSERT INTO classic_wars", war_sql)
        self.assertIn("ON CONFLICT (clan_tag, opponent_tag, start_time) DO UPDATE", war_sql)
        self.assertEqual(war_params, (*key, self.war.preparation_start, self.war.ends_at,
                                      "warEnded", 3, 2))
        self.assertIsNotNone(war_params[2].utcoffset())
        self.assertIn("INSERT INTO classic_war_snapshots", snapshot_sql)
        self.assertIn("%s::jsonb", snapshot_sql)
        self.assertIn("s.payload = o.payload", snapshot_sql)
        self.assertIn("WHERE NOT EXISTS (SELECT 1 FROM matched)", snapshot_sql)
        self.assertEqual(snapshot_params[1:], key)
        self.assertIsInstance(snapshot_params[0], Json)
        self.assertEqual(snapshot_params[0].adapted, self.payload)
        self.get_conn.assert_called_once_with()
        self.conn.__enter__.assert_called_once_with()
        self.conn.__exit__.assert_called_once_with(None, None, None)
        self.conn.close.assert_called_once_with()

    def test_snapshot_failure_exits_transaction_with_error_and_closes_connection(self):
        error = RuntimeError("snapshot write failed")
        self.cur.execute.side_effect = [None, error]
        with self.assertRaisesRegex(RuntimeError, "snapshot write failed"):
            storage.save_war(self.war, self.payload)
        self.conn.__exit__.assert_called_once_with(RuntimeError, error, ANY)
        self.conn.close.assert_called_once_with()

    def test_profiles_upsert_the_raw_objects_by_war_and_tag(self):
        profiles = {CLAN: {"tag": CLAN, "memberList": [{"tag": "#ARI"}]},
                    OPPONENT: {"tag": OPPONENT, "clanLevel": 7}}
        storage.save_clan_profiles(self.war.key, profiles)

        self.cur.executemany.assert_called_once()
        sql, rows = self.cur.executemany.call_args.args
        self.assertIn("INSERT INTO classic_war_clan_profiles", sql)
        self.assertIn("ON CONFLICT (clan_tag, opponent_tag, start_time, profile_tag) DO UPDATE", sql)
        self.assertIn("%s::jsonb", sql)
        self.assertEqual([(row[:3], row[3], row[4].adapted) for row in rows],
                         [(self.war.key, tag, payload) for tag, payload in profiles.items()])
        self.conn.__exit__.assert_called_once_with(None, None, None)
        self.conn.close.assert_called_once_with()

    def test_missing_profiles_do_not_open_connection(self):
        for profiles in (None, {}):
            storage.save_clan_profiles(self.war.key, profiles)
        self.get_conn.assert_not_called()

    @unittest.skipUnless(os.getenv("CLASSIC_WAR_TEST_PGLITE"),
                         "Set CLASSIC_WAR_TEST_PGLITE to a local PGlite ESM entry point")
    def test_archive_and_view_on_embedded_postgresql(self):
        # Replay the actual storage SQL in an isolated, in-memory PostgreSQL engine.
        statements = []

        def execute(sql, params=()):
            statements.append(sql % tuple(adapt(value).getquoted().decode("ascii")
                                          for value in params))
            return len(statements) - 1

        def executemany(sql, rows):
            for row in rows:
                execute(sql, row)

        def begin():
            execute("BEGIN")
            return self.conn

        def finish(exc_type, *_):
            execute("ROLLBACK" if exc_type else "COMMIT")

        self.cur.execute.side_effect = execute
        self.cur.executemany.side_effect = executemany
        self.conn.__enter__.side_effect = begin
        self.conn.__exit__.side_effect = finish

        def save(payload):
            storage.save_war(War.from_payload(payload, CLAN), payload)

        def results():
            return execute("""SELECT player_tag, player_name,
                   to_char(end_time AT TIME ZONE 'UTC', 'HH24:MI') AS end_time,
                   stars, attacks_used, attacks_per_member, remaining
                   FROM classic_war_player_results ORDER BY player_tag""")

        storage.init_schema()
        storage.mark_notified(self.war.key, "result", "group", "Sent")
        storage.init_schema()
        prep = dict(self.payload, state="preparation")
        save(prep)
        before_end = results()
        save(self.payload)
        revision = deepcopy(self.payload)
        revision.update(attacksPerMember=3, endTime="20261204T120000.000Z")
        revision["opponent"]["members"][0]["attacks"][1]["stars"] = 1
        save(revision)
        revised_result = results()

        save(dict(reversed(list(self.payload.items()))))
        in_war = dict(self.payload, state="inWar", attacksPerMember=1)
        save(in_war)
        next_war = dict(prep, preparationStartTime="20261204T110000.000Z",
                        startTime="20261205T110000.000Z", endTime="20261206T110000.000Z")
        save(next_war)
        latest_result = results()
        snapshots = execute("""SELECT payload, last_observed_at > first_observed_at AS repeated
                                FROM classic_war_snapshots ORDER BY id""")
        wars = execute("""SELECT state, attacks_per_member FROM classic_wars ORDER BY start_time""")

        old_profile = {"tag": CLAN, "name": "Old"}
        updated_profile = {"tag": CLAN, "description": "It's our clan", "memberList": [{"tag": "#ARI"}]}
        other_profile = {"tag": OPPONENT, "clanLevel": 7}
        storage.save_clan_profiles(self.war.key, {CLAN: old_profile, OPPONENT: other_profile})
        storage.save_clan_profiles(self.war.key, {CLAN: updated_profile})
        profiles = execute("SELECT profile_tag, payload FROM classic_war_clan_profiles ORDER BY profile_tag")
        notices = execute("SELECT kind, body FROM classic_war_notifications")

        run = subprocess.run(["node", "--input-type=module", "-e", """
            import { readFileSync } from 'node:fs';
            import { pathToFileURL } from 'node:url';
            const { PGlite } = await import(pathToFileURL(process.env.CLASSIC_WAR_TEST_PGLITE).href);
            const db = new PGlite();
            try {
                const responses = [];
                for (const sql of JSON.parse(readFileSync(0, 'utf8'))) {
                    responses.push((await db.exec(sql)).at(-1)?.rows ?? []);
                }
                console.log(JSON.stringify(responses));
            } finally {
                await db.close();
            }
        """], input=json.dumps(statements), capture_output=True, encoding="utf-8", timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr)
        rows = json.loads(run.stdout)
        self.assertEqual(rows[before_end], [])
        self.assertEqual(rows[revised_result][0], {
            "player_tag": "#ARI", "player_name": "Ari", "end_time": "12:00",
            "stars": 4, "attacks_used": 2, "attacks_per_member": 3, "remaining": 1,
        })
        self.assertEqual(rows[latest_result], [
            {"player_tag": tag, "player_name": name, "end_time": "11:00", "stars": stars,
             "attacks_used": count, "attacks_per_member": 2, "remaining": 2 - count}
            for tag, name, stars, count in [("#ARI", "Ari", 5, 2), ("#BIMA", "Bima", 0, 0),
                                            ("#CITRA", "Citra", 0, 0)]
        ])
        self.assertEqual(rows[snapshots], [
            {"payload": payload, "repeated": index == 1}
            for index, payload in enumerate([prep, self.payload, revision, in_war, next_war])
        ])
        self.assertEqual(rows[wars], [{"state": "inWar", "attacks_per_member": 1},
                                      {"state": "preparation", "attacks_per_member": 2}])
        self.assertEqual(rows[profiles], [{"profile_tag": CLAN, "payload": updated_profile},
                                          {"profile_tag": OPPONENT, "payload": other_profile}])
        self.assertEqual(rows[notices], [{"kind": "result", "body": "Sent"}])
