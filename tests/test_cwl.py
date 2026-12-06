import io
import os
import sys
import tempfile
import unittest
from contextlib import ExitStack, redirect_stdout
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, call, patch

import monitor
import notify
from cwl import cycle, messages, notifications
from cwl.config import Settings, load_dotenv
from cwl.war import WIB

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
    def test_once_runs_both_monitors_with_dry_run(self):
        with ExitStack() as stack:
            stack.enter_context(patch.object(sys, "argv", ["monitor.py", "--once", "--dry-run"]))
            stack.enter_context(patch.dict(os.environ, CLAN_TAG=CLAN, POLL_SECONDS="120",
                                           REMINDER_HOURS_BEFORE_END="3", clear=True))
            load_env = stack.enter_context(patch.object(monitor, "load_dotenv"))
            stack.enter_context(patch.object(monitor, "RotatingFileHandler"))
            stack.enter_context(patch.object(monitor.logging, "basicConfig"))
            client = stack.enter_context(patch.object(monitor.coc, "CocClient"))
            init_schema = stack.enter_context(patch.object(monitor.db, "init_schema"))
            classic_schema = stack.enter_context(patch.object(monitor.classic_storage, "init_schema"))
            classic_cycle = stack.enter_context(patch.object(monitor, "run_classic_cycle"))
            run_cycle = stack.enter_context(patch.object(monitor, "run_cycle"))
            sleep = stack.enter_context(patch.object(monitor.time, "sleep"))
            monitor.main()
        load_env.assert_called_once_with()
        init_schema.assert_called_once_with()
        classic_schema.assert_not_called()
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
            stack.enter_context(patch.dict(os.environ, CLASSIC_CLAN_TAGS="#ONE,#TWO",
                                           POLL_SECONDS="120", CWL_IDLE_POLL_SECONDS="500",
                                           clear=True))
            stack.enter_context(patch.object(monitor, "load_dotenv"))
            stack.enter_context(patch.object(monitor, "RotatingFileHandler"))
            stack.enter_context(patch.object(monitor.logging, "basicConfig"))
            stack.enter_context(patch.object(monitor.coc, "CocClient"))
            init_schema = stack.enter_context(patch.object(monitor.db, "init_schema"))
            classic_schema = stack.enter_context(patch.object(monitor.classic_storage, "init_schema"))
            stack.enter_context(patch.object(monitor, "run_classic_cycle", side_effect=poll_classic))
            stack.enter_context(patch.object(monitor, "run_cycle", side_effect=poll_cwl))
            stack.enter_context(patch.object(monitor.time, "monotonic", side_effect=lambda: now))
            stack.enter_context(patch.object(monitor.time, "sleep", side_effect=sleep))
            stack.enter_context(self.assertLogs("coc-bot", level="ERROR"))
            with self.assertRaises(KeyboardInterrupt):
                monitor.main()

        init_schema.assert_called_once_with()
        classic_schema.assert_called_once_with()
        self.assertEqual(classic_polls, [(t, tag) for t in range(0, 721, 120)
                                        for tag in ("#ONE", "#TWO")])
        self.assertEqual(cwl_polls, [0, 500, 620, 740])


class CycleTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.db = Mock()
        self.settings = Settings(CLAN, 600, 2.0)
        self.sent = set()
        self.row = None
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
        self.db.get_round.side_effect = lambda season, number: self.row
        self.db.upsert_round.side_effect = self.save_round
        self.db.standings_rows.return_value = []
        self.db.is_notified.side_effect = lambda *key: key in self.sent
        self.db.mark_notified.side_effect = lambda id_, kind, *_: self.sent.add((id_, kind))
        self.patch(cycle, "db", self.db)
        self.patch(notifications, "db", self.db)
        self.send = self.patch(notify, "send_whatsapp", return_value={"status": "ok"})
        env = patch.dict(os.environ, GROUP_TARGET="group", WA_TARGET="dm")
        env.start()
        self.addCleanup(env.stop)
        for module in (cycle, messages, notifications):
            clock = self.patch(module, "datetime")
            clock.now.side_effect = lambda zone: self.now.astimezone(zone)

    def patch(self, obj, name, *args, **kwargs):
        patcher = patch.object(obj, name, *args, **kwargs)
        result = patcher.start()
        self.addCleanup(patcher.stop)
        return result

    def save_round(self, season, number, tag, clan, opponent, name, level, team,
                   state, prep, start, end):
        self.row = {"id": 11, "war_tag": tag, "state": state}
        return 11

    def run_cycle(self, **kwargs):
        return cycle.run_cycle(self.client, self.settings, **kwargs)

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
        self.send.assert_not_called()
        self.db.save_roster.assert_called_once_with(11, self.members)
        self.assertEqual(self.row["war_tag"], "#WAR")

        self.war["state"] = "inWar"
        self.run_cycle()
        self.run_cycle()  # Masih di luar jendela reminder.
        start = (
            "⚔️ CWL Dimulai — Round 1/2\n🏆 Liga • 2026-12\n\n"
            "Kita (Lv 20) vs Lawan (Lv 21)\n👥 2 vs 2\n"
            "📊 Klasemen: belum terbentuk — round pertama\n"
            "🕐 Battle: Rab, 2 Des 18.00 WIB – Kam, 3 Des 18.00 WIB"
        )
        self.send.assert_called_once_with(start, number="group")

        self.now = datetime(2026, 12, 3, 16, tzinfo=WIB)
        self.run_cycle()
        self.run_cycle()
        reminder = (
            "⏰ CWL Round 1/2 — 2 jam lagi berakhir!\nKita vs Lawan\n\n"
            "Belum attack (1 orang):\n• Ari (TH15)\n\n"
            "Segera attack sebelum Kam, 3 Des 18.00 WIB!"
        )
        self.assertEqual(self.send.call_args, call(reminder, number="group"))
        self.assertEqual(self.send.call_count, 2)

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
        self.assertEqual(self.send.call_args, call(result, number="group"))
        self.assertEqual(self.db.mark_notified.call_args_list, [
            call(11, "start", "group", start), call(11, "reminder", "group", reminder),
            call(11, "result", "group", result),
        ])
        self.db.update_round_scores.assert_called_once_with(11, 1, 37.5, 1, 0, 10, 1)
        self.assertEqual(self.db.save_war_result.call_args_list, [
            call(SEASON, 1, "#WAR", "#THEIRS", "Lawan", 0, 10, 1),
            call(SEASON, 1, "#WAR", CLAN, "Kita", 1, 37.5, 1),
        ])

    def test_late_ended_war_only_sends_result_and_falls_back_to_dm(self):
        self.war["state"] = "warEnded"
        self.now = datetime(2026, 12, 3, 18, 16, tzinfo=WIB)
        os.environ["GROUP_TARGET"] = ""
        self.run_cycle()
        self.assertEqual(self.sent, {(11, "result")})
        self.assertEqual(self.send.call_args.kwargs["number"], "dm")
        self.assertTrue(self.send.call_args.args[0].endswith(
            "ℹ️ Notifikasi ini terlambat (A5 sempat mati/restart)."))

    def test_dry_run_does_not_send_or_mark_cwl_notification(self):
        self.war["state"] = "inWar"
        with redirect_stdout(io.StringIO()) as output:
            self.run_cycle(dry_run=True)
        self.assertIn("DRY RUN [start]", output.getvalue())
        self.db.save_roster.assert_called_once_with(11, self.members)
        self.send.assert_not_called()
        self.db.mark_notified.assert_not_called()

    def test_failed_send_is_not_marked_and_can_retry(self):
        self.war["state"] = "inWar"
        self.send.side_effect = [RuntimeError("offline"), {"status": "ok"}]
        with self.assertLogs("coc-bot", level="ERROR"):
            self.run_cycle()
        self.db.mark_notified.assert_not_called()
        self.run_cycle()
        self.db.mark_notified.assert_called_once()

    def test_backfills_finished_round_and_reports_standing_and_transfers(self):
        self.client.get_leaguegroup.return_value["rounds"] = [
            {"warTags": ["#PREVIOUS"]}, {"warTags": ["#WAR"]},
        ]
        previous = {"id": 10, "war_tag": "#PREVIOUS", "state": "warEnded"}
        self.sent.add((10, "result"))
        self.db.get_round.side_effect = lambda season, number: previous if number == 1 else None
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
        text = self.send.call_args.args[0]
        self.assertIn("Round 2/2", text)
        self.assertIn("Klasemen: peringkat 2 dari 2 (25⭐)", text)
        self.assertIn("Keluar: Citra (TH17)\nMasuk: Bima (TH16)", text)

    def test_transfers_compare_player_tags_not_display_names(self):
        self.row = {"id": 10}
        self.db.get_roster.return_value = [
            {"player_tag": "#A", "player_name": "Nama lama Ari", "town_hall": 14},
            {"player_tag": "#C", "player_name": "Citra", "town_hall": 17},
        ]
        self.assertEqual(cycle.compute_transfers(SEASON, 2, self.members),
                         ([("Citra", 17)], [("Bima", 16)]))
        self.assertIsNone(cycle.compute_transfers(SEASON, 1, self.members))
