import io
import os
import sys
import tempfile
import unittest
from contextlib import ExitStack, redirect_stdout
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Optional
from unittest.mock import Mock, call, patch

import app_config
import deliveries
import monitor
import notify
from cwl import cycle, notifications
from cwl.config import Settings, load_dotenv
from cwl.war import WIB
from reminders import normalize_hours

CLAN = "#OURS"
SEASON = "2026-12"


class ConfigTests(unittest.TestCase):
    def test_defaults_and_dotenv_precedence(self):
        with patch.dict(os.environ, clear=True), tempfile.TemporaryDirectory() as temp:
            self.assertEqual(Settings.from_env(), Settings("#2RVG8U0J0", 600, 2.0))
            env_file = Path(temp) / ".env"
            env_file.write_text(
                '# komentar\nCLAN_TAG="#ROOM"\nPOLL_SECONDS=300\n'
                "REMINDER_HOURS_BEFORE_END=1.5\nGROUP_TARGET=group\nWA_TARGET=dm\n",
                encoding="utf-8",
            )
            os.environ["POLL_SECONDS"] = "120"
            load_dotenv(env_file)
            self.assertEqual(Settings.from_env(), Settings("#ROOM", 120, 1.5))
            self.assertEqual(notify.default_target(), "group")
            os.environ["GROUP_TARGET"] = ""
            self.assertEqual(notify.default_target(), "dm")

    def test_idle_interval_is_configurable_and_not_shorter_than_active(self):
        with patch.dict(os.environ, POLL_SECONDS="120", CWL_IDLE_POLL_SECONDS="500", clear=True):
            self.assertEqual(Settings.from_env().idle_poll_seconds, 500)
            os.environ["CWL_IDLE_POLL_SECONDS"] = "60"
            self.assertEqual(Settings.from_env().idle_poll_seconds, 120)
            os.environ["CWL_IDLE_POLL_SECONDS"] = "0"
            with self.assertRaisesRegex(ValueError, "CWL_IDLE_POLL_SECONDS"):
                Settings.from_env()


class CliTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.object(app_config, "ROOT", self.root))
        stack.enter_context(patch.object(monitor.db, "get_conn",
                                         side_effect=AssertionError("unexpected database connection")))
        stack.enter_context(patch.object(notify, "send_whatsapp",
                                         side_effect=AssertionError("unexpected WhatsApp send")))

    def test_once_runs_both_monitors_with_dry_run(self):
        with ExitStack() as stack:
            stack.enter_context(patch.object(sys, "argv", ["monitor.py", "--once", "--dry-run"]))
            stack.enter_context(patch.dict(os.environ, CLAN_TAG=CLAN, POLL_SECONDS="120",
                                           REMINDER_HOURS_BEFORE_END="3", clear=True))
            load_env = stack.enter_context(patch.object(app_config, "load_dotenv"))
            stack.enter_context(patch.object(monitor, "RotatingFileHandler"))
            stack.enter_context(patch.object(monitor.logging, "basicConfig"))
            client = stack.enter_context(patch.object(monitor.coc, "CocClient"))
            init_schema = stack.enter_context(patch.object(monitor.db, "init_schema"))
            classic_schema = stack.enter_context(patch.object(monitor.classic_storage, "init_schema"))
            outbox_schema = stack.enter_context(patch.object(deliveries, "init_schema"))
            flush = stack.enter_context(patch.object(deliveries, "flush", return_value=False))
            classic_cycle = stack.enter_context(patch.object(monitor, "run_classic_cycle"))
            run_cycle = stack.enter_context(patch.object(monitor, "run_cycle"))
            sleep = stack.enter_context(patch.object(monitor.time, "sleep"))
            monitor.main()
        load_env.assert_called_once_with(self.root / ".env")
        init_schema.assert_not_called()
        classic_schema.assert_not_called()
        outbox_schema.assert_not_called()
        flush.assert_not_called()
        classic_cycle.assert_called_once_with(client.return_value, CLAN, dry_run=True)
        run_cycle.assert_called_once_with(client.return_value, Settings(CLAN, 120, 3.0),
                                          dry_run=True)
        sleep.assert_not_called()

    def test_schedule_keeps_classic_running_while_cwl_is_idle(self):
        now = 0
        classic_polls = []
        cwl_polls = []

        def sleep(delay):
            nonlocal now
            self.assertGreater(delay, 0)
            now += delay
            if now > 750:
                raise KeyboardInterrupt

        def poll_classic(client, tag, **kwargs):
            classic_polls.append((now, tag))
            if now == 0 and tag == "#ONE":
                raise RuntimeError("Classic War offline")

        def poll_cwl(*args, **kwargs):
            cwl_polls.append(now)
            if now == 500:
                raise RuntimeError("CWL offline")
            return now != 0

        with ExitStack() as stack:
            stack.enter_context(patch.object(sys, "argv", ["monitor.py"]))
            stack.enter_context(patch.dict(os.environ, CLAN_TAG=CLAN, CLASSIC_CLAN_TAGS="#ONE,#TWO",
                                           POLL_SECONDS="120", CWL_IDLE_POLL_SECONDS="500",
                                           GROUP_TARGET="group", clear=True))
            stack.enter_context(patch.object(monitor, "RotatingFileHandler"))
            stack.enter_context(patch.object(monitor.logging, "basicConfig"))
            stack.enter_context(patch.object(monitor.coc, "CocClient"))
            init_schema = stack.enter_context(patch.object(monitor.db, "init_schema"))
            classic_schema = stack.enter_context(patch.object(monitor.classic_storage, "init_schema"))
            outbox_schema = stack.enter_context(patch.object(deliveries, "init_schema"))
            flush = stack.enter_context(patch.object(deliveries, "flush", return_value=False))
            stack.enter_context(patch.object(monitor, "run_classic_cycle", side_effect=poll_classic))
            stack.enter_context(patch.object(monitor, "run_cycle", side_effect=poll_cwl))
            stack.enter_context(patch.object(monitor.time, "monotonic", side_effect=lambda: now))
            stack.enter_context(patch.object(monitor.time, "sleep", side_effect=sleep))
            stack.enter_context(self.assertLogs("coc-bot", level="ERROR"))
            with self.assertRaises(KeyboardInterrupt):
                monitor.main()

        init_schema.assert_called_once_with()
        classic_schema.assert_called_once_with()
        outbox_schema.assert_called_once_with()
        flush.assert_called_with({("classic", "#ONE"): ("group",),
                                  ("classic", "#TWO"): ("group",), ("cwl", CLAN): ("group",)})
        self.assertEqual(classic_polls, [(t, tag) for t in range(0, 721, 120)
                                        for tag in ("#ONE", "#TWO")])
        self.assertEqual(cwl_polls, [0, 500, 620, 740])


@dataclass(frozen=True)
class QueuedEvent:
    targets: tuple[str, ...]
    body: str
    expires_at: Optional[datetime]


class CycleTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.db = Mock()
        self.settings = Settings(CLAN, 600, 2.0)
        self.legacy_notifications = set()
        self.events = {}
        self.rows = {}
        self.now = datetime(2026, 12, 2, 18, 5, tzinfo=WIB)
        self.members = [
            {"tag": "#A", "name": "Ari", "townhallLevel": 15},
            {"tag": "#B", "name": "Bima", "townhallLevel": 16,
             "attacks": [{"stars": 1, "destructionPercentage": 75}]},
        ]
        self.war = {
            "state": "preparation", "teamSize": 2,
            "startTime": "20261202T110000.000Z", "endTime": "20261203T110000Z",
            "clan": {"tag": "#THEIRS", "name": "Lawan", "clanLevel": 21,
                     "stars": 0, "destructionPercentage": 10, "attacks": 1},
            "opponent": {"tag": CLAN, "name": "Kita", "clanLevel": 20,
                         "stars": 1, "destructionPercentage": 37.5, "attacks": 1,
                         "members": self.members},
        }
        self.client.get_leaguegroup.return_value = {
            "season": SEASON, "state": "inWar",
            "rounds": [{"warTags": ["#0", "#WAR"]}, {"warTags": ["#0"]}],
        }
        self.client.get_clan.return_value = {"warLeague": {"name": "Liga", "id": 1}}
        self.client.get_war.return_value = self.war
        self.db.upsert_season.return_value = None
        self.db.get_round.side_effect = lambda *key: self.rows.get(key)
        self.db.upsert_round.side_effect = self.save_round
        self.db.has_war_results.return_value = True
        self.db.standings_rows.return_value = []
        self.db.is_notified.side_effect = lambda *key: key in self.legacy_notifications
        self.patch(cycle, "db", self.db)
        self.patch(notifications, "db", self.db)
        self.connect = self.patch(deliveries.db, "get_conn",
                                  side_effect=AssertionError("unexpected database connection"))
        self.send = self.patch(notify, "send_whatsapp",
                               side_effect=AssertionError("unexpected WhatsApp send"))
        self.render_preview = deliveries.publish
        self.publish = self.patch(deliveries, "publish", side_effect=self.store_event)
        self.is_published = self.patch(deliveries, "is_published",
                                       side_effect=lambda *key: key in self.events)
        env = patch.dict(os.environ, GROUP_TARGET="group", WA_TARGET="dm", clear=True)
        env.start()
        self.addCleanup(env.stop)

    def patch(self, obj, name, *args, **kwargs):
        patcher = patch.object(obj, name, *args, **kwargs)
        result = patcher.start()
        self.addCleanup(patcher.stop)
        return result

    def save_round(self, season, number, tag, clan, opponent, name, level, team,
                   state, prep, start, end):
        round_id = 10 + number
        self.rows[season, clan, number] = {
            "id": round_id, "war_tag": tag, "clan_tag": clan, "state": state, "end_time": end,
        }
        return round_id

    def store_event(self, mode, clan_tag, identity, kind, targets, build_body, *, dry_run=False,
                    expires_at=None):
        if dry_run:
            return self.render_preview(mode, clan_tag, identity, kind, targets, build_body,
                                       dry_run=True, expires_at=expires_at)
        key = (mode, clan_tag, identity, kind)
        if key in self.events:
            return False
        self.events[key] = QueuedEvent(tuple(targets), build_body() if targets else "", expires_at)
        return True

    def event(self, kind):
        return self.events["cwl", CLAN, ("#WAR",), kind]

    def event_kinds(self):
        return [key[-1] for key in self.events]

    def run_cycle(self, **kwargs):
        return cycle.run_cycle(self.client, self.settings, now=self.now, **kwargs)

    def test_no_league_group_is_idle(self):
        for group in (None, {"state": "notInWar"}):
            with self.subTest(group=group):
                self.client.get_leaguegroup.return_value = group
                self.assertFalse(self.run_cycle())
        self.client.get_clan.assert_not_called()
        self.db.upsert_season.assert_not_called()

    def test_league_waiting_for_first_war_stays_active(self):
        self.client.get_leaguegroup.return_value.update(
            state="preparation", rounds=[{"warTags": ["#0"]}])
        self.assertTrue(self.run_cycle())
        self.client.get_war.assert_not_called()

    def test_round_progression_preserves_messages_and_deduplication(self):
        self.run_cycle()
        self.publish.assert_not_called()
        self.db.save_roster.assert_called_once_with(11, self.members)
        self.assertEqual(self.rows[SEASON, CLAN, 1]["war_tag"], "#WAR")

        self.war["state"] = "inWar"
        self.run_cycle()
        self.run_cycle()  # Masih di luar jendela reminder.
        start = (
            "⚔️ CWL Dimulai — Round 1/2\n🏆 Liga • 2026-12\n\n"
            "Kita (Lv 20) vs Lawan (Lv 21)\n👥 2 vs 2\n"
            "📊 Klasemen: belum terbentuk — round pertama\n"
            "🕐 Battle: Rab, 2 Des 18.00 WIB – Kam, 3 Des 18.00 WIB"
        )
        self.assertEqual(self.event_kinds(), ["start"])
        self.assertEqual(self.event("start"), QueuedEvent(
            ("group",), start, datetime(2026, 12, 3, 16, tzinfo=WIB)))

        self.now = datetime(2026, 12, 3, 16, tzinfo=WIB)
        self.run_cycle()
        self.run_cycle()
        reminder = (
            "⏰ CWL Round 1/2 — 2 jam lagi berakhir!\nKita vs Lawan\n\n"
            "Belum attack (1 orang):\n• Ari (TH15)\n\n"
            "Segera attack sebelum Kam, 3 Des 18.00 WIB!"
        )
        self.assertEqual(self.event_kinds(), ["start", "reminder:7200"])
        self.assertEqual(self.event("reminder:7200"), QueuedEvent(
            ("group",), reminder, datetime(2026, 12, 3, 18, tzinfo=WIB)))

        self.war["state"] = "warEnded"
        self.now = datetime(2026, 12, 3, 18, 5, tzinfo=WIB)
        self.run_cycle()
        self.run_cycle()
        result = (
            "🏆 CWL Selesai — Round 1/2\n🏆 Liga • 2026-12\n\n"
            "Kita 1⭐ (37,5%) vs Lawan 0⭐ (10,0%)\nSerangan: 1/2 vs 1/2\n"
            "Hasil: MENANG ✅\n\n❌ Tidak attack (1 orang):\n• Ari (TH15)\n\n"
            "⚠️ Attack 0–1 bintang (1 orang):\n• Bima (TH16) — ⭐1 (75,0%)"
        )
        self.assertEqual(self.event_kinds(), ["start", "reminder:7200", "result"])
        self.assertEqual(self.event("result"), QueuedEvent(("group",), result, None))
        self.send.assert_not_called()
        self.db.mark_notified.assert_not_called()
        self.db.update_round_scores.assert_called_once_with(11, 1, 37.5, 1, 0, 10, 1)
        self.assertEqual(self.db.save_war_result.call_args_list, [
            call(SEASON, CLAN, 1, "#WAR", "#THEIRS", "Lawan", 0, 10, 1),
            call(SEASON, CLAN, 1, "#WAR", CLAN, "Kita", 1, 37.5, 1),
        ])

    def test_late_ended_war_only_queues_result_and_falls_back_to_dm(self):
        self.war["state"] = "warEnded"
        self.now = datetime(2026, 12, 3, 18, 16, tzinfo=WIB)
        os.environ["GROUP_TARGET"] = ""
        self.run_cycle()
        self.assertEqual(self.event_kinds(), ["result"])
        self.assertEqual(self.event("result").targets, ("dm",))
        self.assertTrue(self.event("result").body.endswith("ℹ️ Notifikasi ini terlambat."))

    def test_dry_run_renders_without_database_or_whatsapp(self):
        self.war["state"] = "inWar"
        with redirect_stdout(io.StringIO()) as output:
            self.assertTrue(self.run_cycle(dry_run=True))
        self.assertIn("DRY RUN [start] CWL #OURS → group", output.getvalue())
        self.assertIn("⚔️ CWL Dimulai — Round 1/2", output.getvalue())
        self.assertEqual(self.db.mock_calls, [])
        self.assertEqual(self.events, {})
        self.is_published.assert_not_called()
        self.connect.assert_not_called()
        self.send.assert_not_called()

    def test_repoll_does_not_replace_queued_event_before_delivery(self):
        self.war["state"] = "inWar"
        self.run_cycle()
        queued = self.event("start")
        self.now = datetime(2026, 12, 2, 18, 30, tzinfo=WIB)
        os.environ["GROUP_TARGET"] = "different-group"
        self.run_cycle()
        self.assertEqual(self.event_kinds(), ["start"])
        self.assertIs(self.event("start"), queued)
        self.assertEqual(queued.targets, ("group",))
        self.assertNotIn("Notifikasi ini terlambat", queued.body)
        self.send.assert_not_called()
        self.db.mark_notified.assert_not_called()

    def test_multiple_reminder_slots_include_fractional_window_and_expire(self):
        self.settings = replace(self.settings, targets=("first-group", "second-group"),
                                reminder_seconds=normalize_hours([6, 2, 0.5]))
        self.war["state"] = "inWar"
        slots = [
            ("reminder:21600", "6 jam", (12, 0), (16, 0)),
            ("reminder:7200", "2 jam", (16, 0), (17, 30)),
            ("reminder:1800", "30 menit", (17, 30), (18, 0)),
        ]
        for kind, remaining, trigger, expires in slots:
            with self.subTest(kind=kind):
                self.now = datetime(2026, 12, 3, *trigger, tzinfo=WIB)
                self.run_cycle()
                self.run_cycle()
                event = self.event(kind)
                self.assertEqual(event.targets, self.settings.targets)
                self.assertEqual(event.expires_at, datetime(2026, 12, 3, *expires, tzinfo=WIB))
                self.assertIn(f"{remaining} lagi berakhir!", event.body)
        self.assertEqual(self.event_kinds(), [kind for kind, *_ in slots])

    def test_first_poll_in_latest_reminder_window_does_not_burst(self):
        self.settings = replace(self.settings, reminder_seconds=normalize_hours([6, 2, 0.5]))
        self.war["state"] = "inWar"
        self.now = datetime(2026, 12, 3, 17, 45, tzinfo=WIB)
        self.run_cycle()
        self.run_cycle()
        self.assertEqual(self.event_kinds(), ["reminder:1800"])
        self.assertIn("15 menit lagi berakhir!", self.event("reminder:1800").body)

    def test_legacy_reminder_tombstone_only_skips_matching_slot(self):
        self.settings = replace(self.settings, reminder_seconds=normalize_hours([2, 0.5]))
        self.legacy_notifications.add((11, "reminder"))
        self.war["state"] = "inWar"
        self.now = datetime(2026, 12, 3, 16, tzinfo=WIB)
        self.run_cycle()
        self.db.is_notified.assert_called_once_with(11, "reminder")
        self.publish.assert_not_called()

        self.now = datetime(2026, 12, 3, 17, 30, tzinfo=WIB)
        self.run_cycle()
        self.assertEqual(self.event_kinds(), ["reminder:1800"])

    def test_historical_baseline_archives_result_without_queueing_destinations(self):
        self.settings = replace(self.settings, targets=("group",), summary_enabled=True,
                                skip_historical_results=True)
        self.war["state"] = "warEnded"
        self.client.get_leaguegroup.return_value.update(
            state="ended", rounds=[{"warTags": ["#WAR"]}])
        self.now = datetime(2026, 12, 3, 18, 5, tzinfo=WIB)
        self.db.upsert_season.return_value = self.now
        record_finished = self.patch(cycle, "record_finished_round")
        process_summary = self.patch(cycle, "process_finished_season")

        self.assertTrue(self.run_cycle())
        self.assertFalse(self.run_cycle())
        self.db.upsert_season.assert_called_with(SEASON, CLAN, 1, "Liga", "ended",
                                                 skip_historical_results=True)
        self.assertEqual(self.rows[SEASON, CLAN, 1]["state"], "warEnded")
        self.db.save_roster.assert_called_once_with(11, self.members)
        self.db.update_round_scores.assert_called_once_with(11, 1, 37.5, 1, 0, 10, 1)
        self.assertEqual(self.db.save_war_result.call_args_list, [
            call(SEASON, CLAN, 1, "#WAR", "#THEIRS", "Lawan", 0, 10, 1),
            call(SEASON, CLAN, 1, "#WAR", CLAN, "Kita", 1, 37.5, 1),
        ])
        record_finished.assert_called_once_with(11, self.war, CLAN)
        process_summary.assert_not_called()
        self.assertEqual(self.event_kinds(), ["result"])
        self.assertEqual(self.event("result"), QueuedEvent((), "", None))
        self.send.assert_not_called()

    def test_backfills_finished_round_and_reports_standing_and_transfers(self):
        self.client.get_leaguegroup.return_value["rounds"] = [
            {"warTags": ["#PREVIOUS"]}, {"warTags": ["#WAR"]},
        ]
        self.rows[SEASON, CLAN, 1] = {"id": 10, "war_tag": "#PREVIOUS", "state": "warEnded"}
        self.legacy_notifications.add((10, "result"))
        self.db.has_war_results.return_value = False
        self.db.get_roster.return_value = [
            {"player_tag": "#A", "player_name": "Ari", "town_hall": 15},
            {"player_tag": "#C", "player_name": "Citra", "town_hall": 17},
        ]
        self.db.standings_rows.return_value = [
            {"clan_tag": "#LEADER", "stars": 30}, {"clan_tag": CLAN, "stars": 25},
        ]
        self.war["state"] = "inWar"
        self.client.get_war.side_effect = {
            "#PREVIOUS": dict(self.war, state="warEnded"), "#WAR": self.war,
        }.__getitem__
        self.run_cycle()
        self.assertEqual(self.client.get_war.call_args_list, [call("#PREVIOUS"), call("#WAR")])
        self.assertEqual(self.db.save_war_result.call_count, 2)
        self.db.has_war_results.assert_called_once_with(SEASON, CLAN, 1)
        self.db.standings_rows.assert_called_once_with(SEASON, CLAN)
        self.db.get_roster.assert_called_once_with(10)
        text = self.event("start").body
        self.assertIn("Round 2/2", text)
        self.assertIn("Klasemen: peringkat 2 dari 2 (25⭐)", text)
        self.assertIn("Keluar: Citra (TH17)\nMasuk: Bima (TH16)", text)

    def test_transfers_compare_player_tags_not_display_names(self):
        self.rows[SEASON, CLAN, 1] = {"id": 10}
        self.db.get_roster.return_value = [
            {"player_tag": "#A", "player_name": "Nama lama Ari", "town_hall": 14},
            {"player_tag": "#C", "player_name": "Citra", "town_hall": 17},
        ]
        self.assertEqual(cycle.compute_transfers(SEASON, CLAN, 2, self.members),
                         ([("Citra", 17)], [("Bima", 16)]))
        self.db.get_round.assert_called_once_with(SEASON, CLAN, 1)
        self.assertIsNone(cycle.compute_transfers(SEASON, CLAN, 1, self.members))
