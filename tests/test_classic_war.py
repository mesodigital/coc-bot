import io
import os
import sys
import unittest
from contextlib import ExitStack, redirect_stdout
from datetime import datetime
from unittest.mock import Mock, call, patch

import coc
from classic_war import __main__ as monitor
from classic_war import cycle, demo, messages, recap
from classic_war.config import Settings
from cwl.war import WIB

CLAN = "#OURS"
OPPONENT = "#THEIRS"


class ConfigTests(unittest.TestCase):
    def test_classic_tags_override_cwl_tag_and_are_deduplicated(self):
        with patch.dict(os.environ, CLASSIC_CLAN_TAGS="ours, #theirs, #OURS",
                        CLAN_TAG="#CWL", POLL_SECONDS="120", clear=True):
            self.assertEqual(Settings.from_env(), Settings((CLAN, OPPONENT), 120))

    def test_fallback_and_default_interval(self):
        with patch.dict(os.environ, CLAN_TAG=CLAN, clear=True):
            self.assertEqual(Settings.from_env(), Settings((CLAN,), 600))

    def test_requires_a_clan_and_a_positive_interval(self):
        with patch.dict(os.environ, clear=True):
            with self.assertRaisesRegex(ValueError, "CLASSIC_CLAN_TAGS"):
                Settings.from_env()
        with patch.dict(os.environ, CLAN_TAG=CLAN, POLL_SECONDS="0", clear=True):
            with self.assertRaisesRegex(ValueError, "POLL_SECONDS"):
                Settings.from_env()


class ApiTests(unittest.TestCase):
    def test_classic_war_uses_currentwar_endpoint(self):
        client = coc.CocClient(token="test")
        with patch.object(client, "_get") as get:
            self.assertIs(client.get_current_war(CLAN), get.return_value)
        get.assert_called_once_with("/clans/%23OURS/currentwar")


class CycleTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        # Susunan sisi sengaja dibalik untuk memastikan hasil dikirim dari perspektif klan kita.
        self.ours = {
            "tag": CLAN, "name": "Kita", "clanLevel": 20, "stars": 12,
            "destructionPercentage": 93.25, "attacks": 3,
            "members": [
                {"name": "Ari"},
                {"name": "Bima", "attacks": [{"stars": 1}]},
                {"name": "Citra", "attacks": [{"stars": 3}, {"stars": 2}]},
            ],
        }
        self.theirs = {"tag": OPPONENT, "name": "Lawan", "stars": 12,
                       "destructionPercentage": 92.8, "attacks": 4}
        self.war = {
            "state": "preparation", "teamSize": 3, "attacksPerMember": 2,
            "preparationStartTime": "20261202T110000.000Z",
            "startTime": "20261203T110000Z", "endTime": "20261204T110000.000Z",
            "clan": self.theirs, "opponent": self.ours,
        }
        self.client.get_current_war.return_value = self.war
        self.profiles = {CLAN: {"tag": CLAN, "warWinStreak": 0, "warWins": 15},
                         OPPONENT: {"tag": OPPONENT, "clanLevel": 21, "warWinStreak": 4}}
        self.client.get_clan.side_effect = self.profiles.get
        self.sent = set()
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.storage = stack.enter_context(patch.object(cycle, "storage"))
        self.storage.is_notified.side_effect = lambda *key: key in self.sent
        self.storage.mark_notified.side_effect = lambda key, kind, *_: self.sent.add((key, kind))
        self.send = stack.enter_context(patch.object(cycle.notify, "send_whatsapp"))
        self.send.return_value = {"status": "PENDING"}
        stack.enter_context(patch.dict(os.environ, GROUP_TARGET="group", WA_TARGET="dm", clear=True))

    def run_at(self, state, day, hour, minute=0, **kwargs):
        self.war["state"] = state
        cycle.run_cycle(self.client, CLAN, now=datetime(2026, 12, day, hour, minute, tzinfo=WIB),
                        **kwargs)

    def test_all_four_events_send_once_and_use_war_roster(self):
        self.run_at("preparation", 2, 18, 5)
        self.run_at("preparation", 2, 18, 10)
        self.run_at("inWar", 3, 18, 5)
        self.run_at("inWar", 4, 14, 59)
        self.assertEqual(self.send.call_count, 2)
        self.run_at("inWar", 4, 15)
        self.run_at("inWar", 4, 15, 10)
        self.run_at("warEnded", 4, 18, 5)
        self.run_at("warEnded", 4, 18, 10)

        self.assertEqual(self.send.call_count, 4)
        prep, start, reminder, result = [c.args[0] for c in self.send.call_args_list]
        self.assertIn("Persiapan Classic War Dimulai", prep)
        self.assertIn("Kam, 3 Des 18.00 WIB", prep)
        self.assertIn("Kita (Lv 20)\n🔥 Win streak: 0×", prep)
        self.assertIn("Lawan (Lv 21)\n🔥 Win streak: 4×", prep)
        self.assertIn("Rekor war: 15 menang", prep)
        self.assertIn("2 attack per pemain", start)
        self.assertIn("Ari — sisa 2 attack", reminder)
        self.assertIn("Bima — sisa 1 attack", reminder)
        self.assertNotIn("Citra", reminder)
        self.assertIn("Kita: 12⭐ (93,25%) • 3/6 attack", result)
        self.assertIn("MENANG", result)
        self.assertIn("Peluang menang belum bisa dihitung", reminder)
        self.assertIn("Bima — 1× B1", result)
        self.assertIn("Sipaling Pikun", result)
        self.assertNotIn("Teguh", result)
        self.assertEqual(self.storage.save_war.call_count, 8)
        self.assertEqual(self.client.get_clan.call_args_list, [call(CLAN), call(OPPONENT)])
        key = (CLAN, OPPONENT, datetime(2026, 12, 3, 18, tzinfo=WIB))
        self.storage.save_clan_profiles.assert_called_once_with(key, self.profiles)
        self.assertEqual(self.storage.mark_notified.call_args_list, [
            call(key, "preparation", "group", prep), call(key, "start", "group", start),
            call(key, "reminder", "group", reminder), call(key, "result", "group", result),
        ])

    def test_stale_phases_are_not_sent_and_late_result_uses_dm_fallback(self):
        self.run_at("preparation", 3, 18)
        self.run_at("inWar", 4, 18)
        self.send.assert_not_called()
        os.environ["GROUP_TARGET"] = ""
        self.run_at("warEnded", 4, 18, 16)
        self.assertEqual(self.send.call_count, 1)
        self.assertIn("Classic War Selesai", self.send.call_args.args[0])
        self.assertIn("Notifikasi ini terlambat", self.send.call_args.args[0])
        self.assertEqual(self.send.call_args.kwargs["number"], "dm")

    def test_first_poll_in_reminder_window_does_not_send_old_start(self):
        self.run_at("inWar", 4, 15, 5)
        self.assertEqual(self.send.call_count, 1)
        self.assertIn("Pengingat H-3 Jam", self.send.call_args.args[0])

    def test_reminder_respects_api_quota(self):
        self.war["attacksPerMember"] = 1
        self.run_at("inWar", 4, 15)
        body = self.send.call_args.args[0]
        self.assertIn("Ari — sisa 1 attack", body)
        self.assertNotIn("Bima", body)

    def test_ignores_clans_not_in_war(self):
        for payload in (None, {"state": "notInWar"}):
            self.client.get_current_war.return_value = payload
            cycle.run_cycle(self.client, CLAN)
        self.send.assert_not_called()
        self.storage.is_notified.assert_not_called()
        self.storage.save_war.assert_not_called()

    def test_preparation_still_sends_if_a_profile_is_private(self):
        self.client.get_clan.side_effect = [self.profiles[CLAN], coc.AuthError("private", 403)]
        with self.assertLogs("classic-war", level="WARNING"):
            self.run_at("preparation", 2, 18)
        self.assertIn("Lawan (Lv —)\n🔥 Win streak: belum tersedia", self.send.call_args.args[0])
        self.assertEqual(self.storage.save_clan_profiles.call_args.args[1], {CLAN: self.profiles[CLAN]})

    def test_next_war_against_same_opponent_is_not_deduplicated(self):
        self.run_at("preparation", 2, 18)
        self.war.update(preparationStartTime="20261205T110000Z",
                        startTime="20261206T110000Z", endTime="20261207T110000Z")
        self.run_at("preparation", 5, 18)
        self.assertEqual(self.send.call_count, 2)
        self.assertEqual(len(self.sent), 2)

    def test_error_response_and_exception_leave_event_retryable(self):
        self.send.side_effect = [RuntimeError("offline"), {"status": "ERROR"}, {}]
        with self.assertRaisesRegex(RuntimeError, "offline"):
            self.run_at("preparation", 2, 18)
        with self.assertRaisesRegex(RuntimeError, "ERROR"):
            self.run_at("preparation", 2, 18, 5)
        self.storage.mark_notified.assert_not_called()
        self.assertEqual(self.storage.save_war.call_count, 2)
        self.run_at("preparation", 2, 18, 10)
        self.storage.mark_notified.assert_called_once()

    def test_dry_run_does_not_touch_database_or_whatsapp(self):
        with redirect_stdout(io.StringIO()) as output:
            self.run_at("inWar", 3, 18, dry_run=True)
        self.assertIn("DRY RUN Classic War", output.getvalue())
        self.assertIn("Classic War Dimulai", output.getvalue())
        self.send.assert_not_called()
        self.assertFalse(self.storage.mock_calls)

    def test_result_uses_stars_first_and_can_draw(self):
        self.ours["stars"] = 11

        with redirect_stdout(io.StringIO()) as output:
            self.run_at("warEnded", 4, 18, dry_run=True)
            self.ours.update(stars=12, destructionPercentage=92.8)
            self.run_at("warEnded", 4, 18, dry_run=True)
        self.assertIn("KALAH", output.getvalue())
        self.assertIn("SERI", output.getvalue())


class RecapAndDemoTests(unittest.TestCase):
    def test_sample_messages_show_scores_estimate_and_all_awards(self):
        prep, start, reminder, result = demo.build_samples()
        self.assertIn("Win streak: 4×", prep)
        self.assertIn("Battle:", start)
        self.assertIn("Klan Kita: 12⭐ (91,80%)", reminder)
        self.assertRegex(reminder, r"Perkiraan peluang menang Klan Kita: \d+%")
        self.assertIn("Bima — 1× B0", result)
        self.assertIn("Eka — 1× B1", result)
        self.assertIn("Bima — 1 mnt 27 dtk", result)
        self.assertIn("Ari — sisa 2 attack", result)
        self.assertIn("Teguh (Tegar dan tangguh)", result)
        self.assertIn("Ari — diserang 2×, hit terbaik lawan B2 (84%)", result)
        self.assertNotIn("Dewi — diserang", result)  # Lolos dari hit pertama, rata pada hit kedua.

    def test_teguh_uses_summary_if_raw_hits_are_missing_and_requires_more_than_one(self):
        war = demo._sample_war("warEnded")
        war.opponent["members"] = []
        ari, bima, *_ = war.clan["members"]
        for player, count in ((ari, 2), (bima, 1)):
            player.update(opponentAttacks=count,
                          bestOpponentAttack={"stars": 2, "destructionPercentage": 80})
        self.assertEqual(list(recap.resilient_defenses(war)), [("Ari", 2, 2, 80)])
        ari.pop("bestOpponentAttack")
        self.assertNotIn("Teguh", messages.build_result_message(war))

    def test_equal_fastest_attackers_share_gercep_and_missing_duration_does_not_win(self):
        members = [{"name": "Ari", "attacks": [{}]},
                   {"name": "Bima", "attacks": [{"duration": 62}, {"duration": 72}]},
                   {"name": "Citra", "attacks": [{"duration": 62}]}]
        self.assertEqual(recap.fastest_hits(members), [("Bima", 62), ("Citra", 62)])

    def test_samples_never_fall_back_to_group(self):
        with patch.object(demo, "send_whatsapp") as send, redirect_stdout(io.StringIO()):
            for bad_target in ("", "1234567890@g.us"):
                with self.assertRaisesRegex(ValueError, "nomor pribadi"):
                    demo.send_samples(["dummy"], bad_target)
            send.assert_not_called()
            demo.send_samples(["persiapan", "battle", "H-3", "hasil"], "+628123456789")
        self.assertEqual(send.call_args_list, [
            call(f"[CONTOH CLASSIC WAR]\n\n{body}", number="628123456789")
            for body in ("persiapan", "battle", "H-3", "hasil")
        ])


class CliTests(unittest.TestCase):
    def test_one_clan_failure_does_not_stop_other_clans_and_preview_skips_schema(self):
        with ExitStack() as stack:
            stack.enter_context(patch.object(sys, "argv", ["classic_war", "--once", "--dry-run"]))
            stack.enter_context(patch.dict(os.environ, CLASSIC_CLAN_TAGS=f"{CLAN},{OPPONENT}",
                                           clear=True))
            stack.enter_context(patch.object(monitor, "load_dotenv"))
            stack.enter_context(patch.object(monitor, "RotatingFileHandler"))
            stack.enter_context(patch.object(monitor.logging, "basicConfig"))
            client = stack.enter_context(patch.object(monitor.coc, "CocClient"))
            init_schema = stack.enter_context(patch.object(monitor.storage, "init_schema"))
            run_cycle = stack.enter_context(patch.object(monitor, "run_cycle"))
            run_cycle.side_effect = [coc.AuthError("access denied", 403), None]
            with self.assertLogs("classic-war", level="ERROR"):
                self.assertEqual(monitor.main(), 1)

        init_schema.assert_not_called()
        self.assertEqual(run_cycle.call_args_list, [
            call(client.return_value, CLAN, dry_run=True),
            call(client.return_value, OPPONENT, dry_run=True),
        ])
