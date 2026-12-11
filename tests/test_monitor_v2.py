import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, call, patch

import app_config
import coc
import monitor

GROUP = "120000000000000001@g.us"
OTHER_GROUP = "123456789-1234567890@g.us"
OPERATOR = "628123456789"


def clan(tag="#ONE", **fields):
    return {"tag": tag, "classic_war": True, "cwl": True,
            "whatsapp_groups": [GROUP], **fields}


class TemporaryConfig(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.stack.enter_context(patch.object(app_config, "ROOT", self.root))
        self.stack.enter_context(patch.dict(os.environ, clear=True))

    def write_config(self, *entries, path=None):
        if path is None:
            path = self.root / "clans.json"
        path.write_text(json.dumps({"clans": list(entries)}), encoding="utf-8")
        return path


class ConfigTests(TemporaryConfig):
    def test_legacy_reuses_settings_normalizes_tags_and_resolves_routes(self):
        (self.root / ".env").write_text(
            'CLAN_TAG=" room "\nCLASSIC_CLAN_TAGS="#room,other,#OTHER"\n'
            'POLL_SECONDS=90\nCWL_IDLE_POLL_SECONDS=30\nREMINDER_HOURS_BEFORE_END=1.5\n'
            'GROUP_TARGET=legacy-group\nWA_TARGET=legacy-dm\nCWL_SUMMARY_ENABLED=yes\n',
            encoding="utf-8",
        )
        config = app_config.load_config()
        self.assertTrue(config.legacy)
        self.assertEqual(config.auth_target, "legacy-group")
        self.assertEqual(config.routes, {
            ("classic", "#ROOM"): ("legacy-group",),
            ("classic", "#OTHER"): ("legacy-group",),
            ("cwl", "#ROOM"): ("legacy-group",),
        })
        self.assertEqual([c.clan_tag for c in config.classic], ["#ROOM", "#OTHER"])
        self.assertTrue(all(c.reminder_seconds == (10800,) and c.poll_seconds == 90
                            for c in config.classic))
        settings, = config.cwl
        self.assertEqual(settings.clan_tag, "#ROOM")
        self.assertEqual(settings.idle_poll_seconds, 90)
        self.assertEqual(settings.reminder_hours, 1.5)
        self.assertIsNone(settings.targets)
        self.assertIsNone(settings.reminder_seconds)
        self.assertTrue(settings.summary_enabled)
        self.assertFalse(settings.skip_historical_results)

    def test_explicit_path_overrides_default_and_missing_fails_closed(self):
        self.write_config(clan("#DEFAULT"))
        explicit = self.write_config(clan("#EXPLICIT"), path=self.root / "custom.json")
        os.environ["CLANS_CONFIG"] = str(explicit)
        self.assertEqual(app_config.load_config().classic[0].clan_tag, "#EXPLICIT")
        explicit.unlink()
        with self.assertRaisesRegex(ValueError, "custom.json"):
            app_config.load_config()

    def test_file_routes_do_not_inherit_legacy_target_and_support_fractions(self):
        self.write_config(
            clan("#one", whatsapp_groups=[GROUP, OTHER_GROUP, GROUP],
                 classic_reminder_hours=[6, 3, 0.5], cwl_reminder_hours=[6, 2, 0.5],
                 cwl_summary_enabled=True),
            clan("#TWO", whatsapp_groups=[], cwl_reminder_hours=[]),
            clan("#THREE", classic_war=False, cwl=False),
        )
        os.environ.update(GROUP_TARGET="legacy-group", WA_TARGET=OPERATOR,
                          POLL_SECONDS="75", REMINDER_HOURS_BEFORE_END="1.5")
        config = app_config.load_config()
        self.assertFalse(config.legacy)
        self.assertEqual(config.auth_target, OPERATOR)
        self.assertEqual(config.routes, {
            ("classic", "#ONE"): (GROUP, OTHER_GROUP),
            ("cwl", "#ONE"): (GROUP, OTHER_GROUP),
            ("classic", "#TWO"): (), ("cwl", "#TWO"): (),
        })
        first, second = config.classic
        self.assertEqual(first.poll_seconds, 75)
        self.assertEqual(first.reminder_seconds, (21600, 10800, 1800))
        self.assertEqual(second.reminder_seconds, (10800,))
        first_cwl, second_cwl = config.cwl
        self.assertEqual(first_cwl.targets, (GROUP, OTHER_GROUP))
        self.assertEqual(first_cwl.reminder_seconds, (21600, 7200, 1800))
        self.assertTrue(first_cwl.summary_enabled)
        self.assertTrue(first_cwl.skip_historical_results)
        self.assertEqual(second_cwl.targets, ())
        self.assertEqual(second_cwl.reminder_seconds, ())
        self.assertFalse(second_cwl.summary_enabled)

    def test_file_missing_targets_and_reminders_use_empty_targets_and_legacy_timing(self):
        entry = clan(classic_reminder_hours=[])
        del entry["whatsapp_groups"]
        self.write_config(entry)
        os.environ.update(REMINDER_HOURS_BEFORE_END="1.25", WA_TARGET=GROUP)
        config = app_config.load_config()
        self.assertEqual(config.auth_target, "")
        self.assertEqual(config.classic[0].targets, ())
        self.assertEqual(config.classic[0].reminder_seconds, ())
        self.assertEqual(config.cwl[0].targets, ())
        self.assertEqual(config.cwl[0].reminder_seconds, (4500,))

    def test_file_validation_rejects_invalid_values(self):
        cases = [
            ("tag", {"tag": "BAD"}), ("tag", {"tag": "#BAD/TAG"}),
            ("classic_war", {"classic_war": 1}), ("cwl", {"cwl": "true"}),
            ("cwl_summary_enabled", {"cwl_summary_enabled": None}),
            ("rumors", {"rumors": True}),
            ("whatsapp_groups", {"whatsapp_groups": GROUP}),
            ("whatsapp_groups", {"whatsapp_groups": ["555@s.whatsapp.net"]}),

            ("classic_reminder_hours", {"classic_reminder_hours": [True]}),
            ("cwl_reminder_hours", {"cwl_reminder_hours": ["2"]}),
            ("cwl_reminder_hours", {"cwl_reminder_hours": 2}),
            ("cwl_reminder_hours", {"cwl_reminder_hours": [0]}),
            ("cwl_reminder_hours", {"cwl_reminder_hours": [-1]}),
            ("cwl_reminder_hours", {"cwl_reminder_hours": [1e100]}),
            ("cwl_reminder_hours", {"cwl_reminder_hours": [float("nan")]}),
        ]
        for key, fields in cases:
            with self.subTest(fields=fields):
                self.write_config({**clan(), **fields})
                with self.assertRaisesRegex(ValueError, key):
                    app_config.load_config()

    def test_file_validation_rejects_duplicate_clans_and_json_keys(self):
        path = self.write_config(clan("#ONE"), clan("#one"))
        with self.assertRaisesRegex(ValueError, "duplikat.*#ONE"):
            app_config.load_config()
        path.write_text('{"clans": [], "clans": []}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "duplikat.*clans"):
            app_config.load_config()
        path.write_text('{"clans": [], "other": []}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "clans"):
            app_config.load_config()


class MonitorTests(TemporaryConfig):
    def setUp(self):
        super().setUp()
        self.stdout = self.stack.enter_context(redirect_stdout(io.StringIO()))
        self.stderr = self.stack.enter_context(redirect_stderr(io.StringIO()))
        self.log_file = self.stack.enter_context(patch.object(monitor, "RotatingFileHandler"))
        self.stack.enter_context(patch.object(monitor.logging, "basicConfig"))
        self.calls = Mock()
        for name, owner, attr in (
            ("client", monitor.coc, "CocClient"), ("db", monitor.db, "init_schema"),
            ("classic_schema", monitor.classic_storage, "init_schema"),
            ("delivery_schema", monitor.deliveries, "init_schema"),
            ("classic", monitor, "run_classic_cycle"), ("cwl", monitor, "run_cycle"),
            ("flush", monitor.deliveries, "flush"), ("send", monitor.notify, "send_whatsapp"),
        ):
            mock = self.stack.enter_context(patch.object(owner, attr))
            self.calls.attach_mock(mock, name)
        self.calls.cwl.return_value = True

    def run_main(self, *args):
        with patch.object(sys, "argv", ["monitor.py", *args]):
            monitor.main()

    def test_check_config_is_offline(self):
        self.write_config(clan(cwl_reminder_hours=[0.5]))
        self.run_main("--check-config")
        self.assertEqual(self.calls.mock_calls, [])
        self.log_file.assert_not_called()
        output = self.stdout.getvalue()
        for value in ("JSON", "Classic War #ONE", "CWL #ONE", GROUP, "600s", "21600s", "1800"):
            self.assertIn(value, output)

    def test_once_initializes_schemas_and_flushes_once_with_explicit_routes(self):
        self.write_config(clan(whatsapp_groups=[], classic_reminder_hours=[]))
        os.environ.update(GROUP_TARGET=OTHER_GROUP, WA_TARGET=OPERATOR)
        config = app_config.load_config()
        self.run_main("--once")
        client = self.calls.client.return_value
        self.assertEqual(self.calls.mock_calls, [
            call.client(), call.db(), call.classic_schema(), call.delivery_schema(),
            call.classic(client, "#ONE", dry_run=False, targets=(), reminder_seconds=()),
            call.cwl(client, config.cwl[0], dry_run=False), call.flush(config.routes),
        ])

    def test_migrate_only_runs_schemas_without_creating_client(self):
        self.write_config(clan())
        self.run_main("--migrate-only")
        self.assertEqual(self.calls.mock_calls,
                         [call.db(), call.classic_schema(), call.delivery_schema()])

    def test_dry_run_skips_all_schemas_flush_and_auth_alerts(self):
        self.write_config(clan())
        os.environ["WA_TARGET"] = OPERATOR
        self.calls.cwl.side_effect = coc.AuthError("denied", 401)
        config = app_config.load_config()
        with self.assertLogs("coc-bot", level="ERROR"):
            self.run_main("--once", "--dry-run")
        client = self.calls.client.return_value
        self.assertEqual(self.calls.mock_calls, [
            call.client(),
            call.classic(client, "#ONE", dry_run=True, targets=(GROUP,), reminder_seconds=(10800,)),
            call.cwl(client, config.cwl[0], dry_run=True),
        ])

    def test_test_notify_requires_explicit_configured_target_in_json(self):
        self.write_config(clan(), clan("#OFF", classic_war=False, cwl=False,
                                       whatsapp_groups=[OTHER_GROUP]))
        os.environ["WA_TARGET"] = OPERATOR
        for args in ((), ("--target", OPERATOR), ("--target", OTHER_GROUP)):
            with self.subTest(args=args), self.assertRaises(SystemExit) as ctx:
                self.run_main("--test-notify", *args)
            self.assertEqual(ctx.exception.code, 2)
        self.assertEqual(self.calls.mock_calls, [])
        self.run_main("--test-notify", "--target", GROUP, "--dry-run")
        self.assertIn("DRY RUN", self.stdout.getvalue())
        self.assertEqual(self.calls.mock_calls, [])
        self.run_main("--test-notify", "--target", GROUP)
        self.calls.send.assert_called_once_with("🔧 Tes notifikasi COC-BOT.", number=GROUP)

    def test_legacy_test_notify_falls_back_to_old_target(self):
        os.environ.update(GROUP_TARGET="legacy-group", WA_TARGET=OPERATOR)
        self.run_main("--test-notify", "--dry-run")
        self.assertEqual(self.calls.mock_calls, [])
        self.run_main("--test-notify")
        self.calls.send.assert_called_once_with("🔧 Tes notifikasi COC-BOT.", number="legacy-group")

    def test_json_auth_alert_does_not_fall_back_to_group_route_or_group_target(self):
        self.write_config(clan())
        os.environ["GROUP_TARGET"] = OTHER_GROUP
        self.calls.cwl.side_effect = coc.AuthError("denied", 401)
        with self.assertLogs("coc-bot", level="ERROR"):
            self.run_main("--once")
            os.environ["WA_TARGET"] = GROUP
            self.run_main("--once")
        self.calls.send.assert_not_called()

    def test_auth_alert_cooldown_is_shared_across_cwl_clans(self):
        self.write_config(clan("#ONE", classic_war=False), clan("#TWO", classic_war=False))
        os.environ.update(GROUP_TARGET=OTHER_GROUP, WA_TARGET=OPERATOR, POLL_SECONDS="1200")
        self.calls.cwl.side_effect = coc.AuthError("denied", 401)
        alert_times = []
        now = 0

        def sleep(delay):
            nonlocal now
            now += delay
            if now > 4800:
                raise KeyboardInterrupt

        def send(text, *, number):
            alert_times.append((now, number))

        self.calls.send.side_effect = send
        with patch.object(monitor.time, "monotonic", side_effect=lambda: now), \
                patch.object(monitor.time, "sleep", side_effect=sleep), \
                self.assertLogs("coc-bot", level="ERROR"), self.assertRaises(KeyboardInterrupt):
            self.run_main()
        self.assertEqual(alert_times, [(0, OPERATOR), (4800, OPERATOR)])
        self.calls.classic_schema.assert_not_called()

    def test_idle_and_failing_cwl_do_not_delay_other_poll_deadlines(self):
        self.write_config(clan("#IDLE"), clan("#ACTIVE"), clan("#FAIL"))
        os.environ.update(POLL_SECONDS="100", CWL_IDLE_POLL_SECONDS="250")
        config = app_config.load_config()
        now = 0
        classic_polls = []
        cwl_polls = []
        flushed_at = []

        def sleep(delay):
            nonlocal now
            self.assertGreater(delay, 0)
            now += delay
            if now > 500:
                raise KeyboardInterrupt

        def poll_classic(client, tag, **kwargs):
            classic_polls.append((now, tag))
            if tag == "#IDLE" and now == 0:
                raise RuntimeError("Classic unavailable")

        def poll_cwl(client, settings, **kwargs):
            tag = settings.clan_tag
            cwl_polls.append((now, tag))
            if tag == "#FAIL":
                raise RuntimeError("CWL unavailable")
            return tag != "#IDLE"

        def flush(routes):
            self.assertEqual(routes, config.routes)
            flushed_at.append(now)
            if now == 0:
                raise RuntimeError("flush unavailable")

        self.calls.classic.side_effect = poll_classic
        self.calls.cwl.side_effect = poll_cwl
        self.calls.flush.side_effect = flush
        with patch.object(monitor.time, "monotonic", side_effect=lambda: now), \
                patch.object(monitor.time, "sleep", side_effect=sleep), \
                self.assertLogs("coc-bot", level="ERROR") as logged, self.assertRaises(KeyboardInterrupt):
            self.run_main()

        self.assertEqual(classic_polls, [(t, tag) for t in range(0, 501, 100)
                                         for tag in ("#IDLE", "#ACTIVE", "#FAIL")])
        for tag, times in (("#IDLE", [0, 250, 500]), ("#ACTIVE", list(range(0, 501, 100))),
                           ("#FAIL", list(range(0, 501, 100)))):
            self.assertEqual([t for t, polled in cwl_polls if polled == tag], times)
        self.assertEqual(flushed_at, [0, 60, 100, 200, 250, 300, 400, 500])
        self.assertIn("Classic War gagal untuk #IDLE", "\n".join(logged.output))
        self.assertIn("CWL gagal untuk #FAIL", "\n".join(logged.output))

    def test_outbox_can_retry_while_all_clans_are_idle(self):
        self.write_config(clan(classic_war=False))
        self.calls.cwl.return_value = False
        self.calls.flush.side_effect = (True, False)
        now = 0
        delays = []

        def sleep(delay):
            nonlocal now
            delays.append(delay)
            now += delay
            if len(delays) == 2:
                raise KeyboardInterrupt

        with patch.object(monitor.time, "monotonic", side_effect=lambda: now), \
                patch.object(monitor.time, "sleep", side_effect=sleep), \
                self.assertRaises(KeyboardInterrupt):
            self.run_main()
        self.assertEqual(delays, [60, 21600 - 60])
        self.assertEqual(self.calls.cwl.call_count, 1)
        self.assertEqual(self.calls.flush.call_count, 2)


if __name__ == "__main__":
    unittest.main()
