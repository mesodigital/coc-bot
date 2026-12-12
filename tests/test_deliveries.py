import io
import json
import os
import subprocess
import unittest
from contextlib import ExitStack, redirect_stdout
from datetime import datetime, timedelta, timezone
from queue import Empty, Queue
from threading import Thread
from unittest.mock import MagicMock, Mock, call, patch

from psycopg2.extensions import adapt

import deliveries
from app_config import RaidClan
from raid_weekend import cycle as raid_cycle, storage as raid_storage


CLAN = "#PYY"
OTHER_CLAN = "#QGG"
WAR = ("#WAR",)
CLASSIC = ("classic", CLAN)
CWL = ("cwl", CLAN)
PGLITE = os.getenv("DELIVERIES_TEST_PGLITE") or os.getenv("CLASSIC_WAR_TEST_PGLITE")


class DeliveryUnitTests(unittest.TestCase):
    @patch.object(deliveries.notify, "send_whatsapp")
    @patch.object(deliveries.db, "get_conn")
    def test_preview_renders_with_and_without_targets_without_opening_db(self, get_conn, send):
        for targets, label in ((["shared-group"], "shared-group"), ([], "(tidak ada target)")):
            with self.subTest(targets=targets):
                build_body = Mock(return_value="Preview message")
                output = io.StringIO()
                with redirect_stdout(output):
                    self.assertTrue(deliveries.publish(*CWL, WAR, "result", targets, build_body,
                                                       dry_run=True))
                build_body.assert_called_once_with()
                self.assertIn(f"DRY RUN [result] CWL {CLAN}", output.getvalue())
                self.assertIn(label, output.getvalue())
                self.assertIn("Preview message", output.getvalue())
        get_conn.assert_not_called()
        send.assert_not_called()

    @patch.object(deliveries.notify, "send_whatsapp")
    @patch.object(deliveries.db, "get_conn")
    def test_flush_without_destinations_returns_false_without_opening_db(self, get_conn, send):
        for routes in ({}, {CLASSIC: ()}):
            with self.subTest(routes=routes):
                self.assertIs(deliveries.flush(routes), False)
        get_conn.assert_not_called()
        send.assert_not_called()


class PGliteSession:
    """Run the real SQL synchronously against one private, in-memory engine."""

    def __init__(self, path):
        self.proc = subprocess.Popen(["node", "--input-type=module", "-e", """
            import { createInterface } from 'node:readline';
            import { pathToFileURL } from 'node:url';
            const { PGlite } = await import(pathToFileURL(process.argv[1]).href);
            const db = new PGlite();
            try {
                for await (const line of createInterface({ input: process.stdin })) {
                    try {
                        const results = await db.exec(JSON.parse(line), { rowMode: 'array' });
                        const result = results.at(-1);
                        console.log(JSON.stringify({ rows: result?.rows ?? [],
                            types: result?.fields.map(field => field.dataTypeID) ?? [] }));
                    } catch (error) {
                        console.log(JSON.stringify({ error: error.message }));
                    }
                }
            } finally {
                await db.close();
            }
        """, path], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            encoding="utf-8", bufsize=1)
        self.responses = Queue()
        self.reader = Thread(target=self._read_responses, daemon=True)
        self.reader.start()

    def _read_responses(self):
        for line in self.proc.stdout:
            self.responses.put(line)
        self.responses.put(None)

    def query(self, sql, params=None):
        if params is not None:
            # PGlite uses standard-conforming strings. Unbound psycopg2 adapters
            # default to legacy backslash escaping and do not know the UTF-8 encoding.
            sql %= tuple("'" + value.replace("'", "''") + "'" if isinstance(value, str)
                         else adapt(value).getquoted().decode("ascii") for value in params)
        self.proc.stdin.write(json.dumps(sql) + "\n")
        self.proc.stdin.flush()
        try:
            line = self.responses.get(timeout=20)
        except Empty as exc:
            raise AssertionError(f"PGlite did not answer: {sql}") from exc
        if line is None:
            raise AssertionError(f"PGlite exited while executing: {sql}")
        try:
            result = json.loads(line)
        except json.JSONDecodeError as exc:
            raise AssertionError(f"PGlite returned unexpected output: {line}") from exc
        if "error" in result:
            raise AssertionError(f"PGlite error: {result['error']}\nSQL: {sql}")
        # Match psycopg2's tuple rows and aware datetime decoding for TIMESTAMPTZ.
        return [tuple(datetime.fromisoformat(value.replace("Z", "+00:00"))
                      if oid == 1184 and value is not None else value
                      for value, oid in zip(row, result["types"])) for row in result["rows"]]

    def close(self):
        self.proc.stdin.close()
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=5)
        self.reader.join(timeout=5)
        self.proc.stdout.close()


@unittest.skipUnless(PGLITE, "Set DELIVERIES_TEST_PGLITE or CLASSIC_WAR_TEST_PGLITE to a local ESM entry point")
class OutboxTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pg = PGliteSession(PGLITE)
        cls.addClassCleanup(cls.pg.close)

    def setUp(self):
        conn = MagicMock()
        cur = conn.cursor.return_value.__enter__.return_value
        result = []

        def execute(sql, params=None):
            result[:] = self.pg.query(sql, params)

        def finish(exc_type, *_):
            self.pg.query("ROLLBACK" if exc_type else "COMMIT")

        conn.__enter__.side_effect = lambda: self.pg.query("BEGIN")
        conn.__exit__.side_effect = finish
        cur.execute.side_effect = execute
        cur.fetchone.side_effect = lambda: result.pop(0) if result else None
        cur.fetchall.side_effect = lambda: result.copy()
        patches = ExitStack()
        self.addCleanup(patches.close)
        patches.enter_context(patch.object(deliveries.db, "get_conn", return_value=conn))
        self.send = patches.enter_context(patch.object(deliveries.notify, "send_whatsapp",
                                                        return_value={"status": "PENDING"}))
        deliveries.init_schema()
        self.pg.query("TRUNCATE notification_events RESTART IDENTITY CASCADE")

    def test_raid_restart_preserves_roster_and_does_not_repeat_delivery(self):
        raid_storage.init_schema()
        raid_storage.init_schema()  # migration is safe to rerun
        now = datetime.now(timezone.utc).replace(microsecond=0)
        end = now + timedelta(minutes=30)
        start = end - timedelta(days=3)
        roster = {'#PLAYER': 'Archer', '#MISSING': 'Wizard 🪄'}
        snapshot = {'#PLAYER': 'Archer'}
        raid_storage.save_roster(CLAN, start, now - timedelta(minutes=2), snapshot)
        raid_storage.save_roster(CLAN, start, now - timedelta(minutes=1), roster)
        raid_storage.save_roster(CLAN, start, now - timedelta(minutes=2), snapshot)
        self.assertEqual(raid_storage.load_roster(CLAN, start), roster)

        target = '120000000000000001@g.us'
        routes = {('raid', CLAN): (target,)}
        settings = RaidClan(CLAN, (target,), (64800, 3600), 600)
        client = Mock()
        api_time = '%Y%m%dT%H%M%SZ'
        raid = {'state': 'ended', 'startTime': start.strftime(api_time),
                'endTime': end.strftime(api_time), 'totalAttacks': 4,
                'members': [{'tag': '#PLAYER', 'name': 'Archer', 'attacks': 4,
                             'attackLimit': 5, 'capitalResourcesLooted': 14000}]}
        client.get_raid_seasons.return_value = {'items': [raid]}

        raid_cycle.run_cycle(client, settings, now=end)
        self.assertFalse(deliveries.flush({CWL: (target,)}))
        self.send.assert_not_called()
        self.assertFalse(deliveries.flush(routes))
        raid_cycle.run_cycle(client, settings, now=end + timedelta(minutes=10))
        self.assertFalse(deliveries.flush(routes))
        self.send.assert_called_once()
        body, = self.send.call_args.args
        self.assertEqual(self.send.call_args.kwargs, {'number': target})
        self.assertIn('• Wizard 🪄', body)
        self.assertIn('🥇 1. Archer', body)
        client.get_clan.assert_not_called()

    def test_flush_retries_only_failed_targets_and_keeps_deferred_work_pending(self):
        targets = ("a-evolution-error", "b-success", "c-exception")
        routes = {CWL: targets}
        self.assertTrue(deliveries.publish(*CWL, WAR, "result", targets, lambda: "War result"))

        def first_send(body, *, number):
            if number == targets[2]:
                raise RuntimeError("offline")
            return {"status": "ERROR" if number == targets[0] else "PENDING"}

        self.send.side_effect = first_send
        with self.assertLogs(deliveries.log, level="ERROR") as logs:
            failed_pending = deliveries.flush(routes)
        self.assertTrue(any("Evolution" in line for line in logs.output))
        self.assertTrue(any("offline" in line for line in logs.output))
        self.assertCountEqual(self.send.call_args_list,
                              [call("War result", number=target) for target in targets])

        def status():
            return self.pg.query("""SELECT target, sent_at IS NOT NULL, next_attempt_at
                                    FROM notification_deliveries ORDER BY target""")

        first_status = status()
        self.assertEqual([(target, sent) for target, sent, _ in first_status],
                         [(targets[0], False), (targets[1], True), (targets[2], False)])
        self.assertGreater(first_status[0][2], first_status[1][2])
        self.assertGreater(first_status[2][2], first_status[1][2])

        self.send.reset_mock(side_effect=True)
        deferred_pending = deliveries.flush(routes)
        self.send.assert_not_called()
        self.assertEqual(status(), first_status)

        # Make the failed routes due without sleeping or changing the retry interval.
        self.pg.query("""UPDATE notification_deliveries SET next_attempt_at = now() - interval '1 second'
                         WHERE sent_at IS NULL""")
        retry_pending = deliveries.flush(routes)
        self.assertCountEqual(self.send.call_args_list, [call("War result", number=targets[0]),
                                                         call("War result", number=targets[2])])
        self.assertTrue(all(sent for _, sent, _ in status()))
        self.send.reset_mock()
        empty_pending = deliveries.flush(routes)
        self.send.assert_not_called()
        for phase, actual, expected in (("failed", failed_pending, True),
                                        ("deferred", deferred_pending, True),
                                        ("retried", retry_pending, False),
                                        ("empty", empty_pending, False)):
            with self.subTest(phase=phase):
                self.assertIs(actual, expected)

    def test_classic_only_routes_do_not_send_cwl_other_clans_or_removed_targets(self):
        for route, targets, message in (
            (CLASSIC, ("shared", "removed"), "Classic"),
            (CWL, ("shared",), "CWL"),
            (("classic", OTHER_CLAN), ("shared",), "Other clan"),
        ):
            self.assertTrue(deliveries.publish(*route, WAR, "result", targets, lambda: message))

        pending = deliveries.flush({CLASSIC: ("shared",)})
        self.send.assert_called_once_with("Classic", number="shared")
        self.assertEqual(self.pg.query("""SELECT e.body, d.target FROM notification_events e
                                          JOIN notification_deliveries d ON d.event_id = e.id
                                          WHERE d.sent_at IS NULL ORDER BY e.id, d.target"""),
                         [("Classic", "removed"), ("CWL", "shared"), ("Other clan", "shared")])
        self.assertIs(pending, False)

    def test_expired_slot_is_not_sent_or_counted_as_pending(self):
        now, = self.pg.query("SELECT now()")[0]
        targets = ("group",)
        for kind, expires_at in (("expired-due", now - timedelta(minutes=1)),
                                 ("expired-deferred", now - timedelta(minutes=1)),
                                 ("active", now + timedelta(minutes=5))):
            self.assertTrue(deliveries.publish(*CWL, WAR, kind, targets, lambda: kind,
                                               expires_at=expires_at))
        self.pg.query("""UPDATE notification_deliveries AS d
                         SET next_attempt_at = now() + interval '5 minutes'
                         FROM notification_events AS e
                         WHERE d.event_id = e.id AND e.kind = 'expired-deferred'""")

        pending = deliveries.flush({CWL: targets})
        self.send.assert_called_once_with("active", number="group")
        self.assertEqual(self.pg.query("""SELECT e.kind FROM notification_events e
                                          JOIN notification_deliveries d ON d.event_id = e.id
                                          WHERE d.sent_at IS NOT NULL"""), [("active",)])
        self.assertIs(pending, False)

    def test_publish_never_refans_out_after_destinations_change_including_empty_targets(self):
        empty_body = Mock(return_value="Never built")
        self.assertTrue(deliveries.publish(*CWL, WAR, "result", ["original", "original"],
                                           lambda: "Original payload"))
        self.assertTrue(deliveries.publish(*CWL, WAR, "reminder", [], empty_body))
        self.assertTrue(deliveries.is_published(*CWL, WAR, "reminder"))
        rebuilt = Mock(return_value="Changed payload")
        for kind in ("result", "reminder"):
            self.assertFalse(deliveries.publish(*CWL, WAR, kind, ["new"], rebuilt))
        empty_body.assert_not_called()
        rebuilt.assert_not_called()

        new_pending = deliveries.flush({CWL: ("new",)})
        self.send.assert_not_called()
        all_pending = deliveries.flush({CWL: ("original", "new")})
        self.send.assert_called_once_with("Original payload", number="original")
        self.assertEqual(self.pg.query("""SELECT e.kind, d.target FROM notification_events e
                                          LEFT JOIN notification_deliveries d ON d.event_id = e.id
                                          ORDER BY e.id, d.target"""),
                         [("result", "original"), ("reminder", None)])
        self.assertIs(new_pending, False)
        self.assertIs(all_pending, False)
