import io
import os
import sys
import unittest
from contextlib import ExitStack, redirect_stdout
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import ANY, Mock, call, patch

import coc
from classic_war import __main__ as monitor
from classic_war import cycle, demo, messages, recap
from classic_war.config import Settings
from classic_war.forecast import WinForecast
from cwl.war import WIB
from reminders import reminder_label

CLAN = "#OURS"
OPPONENT = "#THEIRS"


def wib(day, hour, minute=0):
    return datetime(2026, 12, day, hour, minute, tzinfo=WIB)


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
        self.key = (CLAN, OPPONENT, wib(3, 18))
        self.legacy = set()
        self.queued = {}
        self.previews = []
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.storage = stack.enter_context(patch.object(cycle, "storage"))
        self.storage.is_notified.side_effect = lambda *key: key in self.legacy
        self.publish = stack.enter_context(patch.object(cycle.deliveries, "publish",
                                                       side_effect=self.publish_event))
        self.send = stack.enter_context(patch.object(cycle.notify, "send_whatsapp"))
        stack.enter_context(patch.dict(os.environ, GROUP_TARGET="group", WA_TARGET="dm", clear=True))

    def publish_event(self, mode, clan_tag, identity, kind, targets, build_body, *, dry_run,
                      expires_at):
        if dry_run:
            self.previews.append(build_body())
            return True
        key = mode, clan_tag, identity, kind
        if key in self.queued:
            return False
        self.queued[key] = build_body()
        return True

    def run_at(self, state, day, hour, minute=0, **kwargs):
        self.war["state"] = state
        cycle.run_cycle(self.client, CLAN, now=wib(day, hour, minute), **kwargs)

    def assert_last_event(self, kind, expires_at, *, targets=("group",), dry_run=False):
        self.assertEqual(self.publish.call_args, call("classic", CLAN, self.key[1:], kind,
                                                      targets, ANY, dry_run=dry_run,
                                                      expires_at=expires_at))

    def test_all_four_events_queue_once_and_use_war_roster(self):
        self.run_at("preparation", 2, 18, 5)
        self.assert_last_event("preparation", wib(3, 18))
        self.run_at("preparation", 2, 18, 10)
        self.run_at("inWar", 3, 18, 5)
        self.assert_last_event("start", wib(4, 15))
        self.run_at("inWar", 4, 14, 59)
        self.assertEqual(len(self.queued), 2)
        self.run_at("inWar", 4, 15)
        self.assert_last_event("reminder:10800", wib(4, 18))
        self.run_at("inWar", 4, 15, 10)
        self.run_at("warEnded", 4, 18, 5)
        self.assert_last_event("result", None)
        self.run_at("warEnded", 4, 18, 10)

        prep, start, reminder, result = self.queued.values()
        self.assertIn("Persiapan Classic War Dimulai", prep)
        self.assertIn("Kam, 3 Des 18.00 WIB", prep)
        self.assertIn("Kita (Lv 20)\n🔥 Win streak: 0×", prep)
        self.assertIn("Lawan (Lv 21)\n🔥 Win streak: 4×", prep)
        self.assertIn("Rekor war: 15 menang", prep)
        self.assertIn("2 attack per pemain", start)
        self.assertIn("Pengingat H-3 Jam", reminder)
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
        self.storage.save_clan_profiles.assert_called_once_with(self.key, self.profiles)
        self.storage.mark_notified.assert_not_called()
        self.send.assert_not_called()

    def test_stale_phases_are_not_queued_and_late_result_uses_dm_fallback(self):
        self.run_at("preparation", 3, 18)
        self.run_at("inWar", 3, 17, 59)
        self.run_at("inWar", 4, 18)
        self.publish.assert_not_called()
        os.environ["GROUP_TARGET"] = ""
        self.run_at("warEnded", 4, 18, 16)
        self.publish.assert_called_once()
        self.assert_last_event("result", None, targets=("dm",))
        body, = self.queued.values()
        self.assertIn("Classic War Selesai", body)
        self.assertIn("Notifikasi ini terlambat", body)

    def test_only_current_reminder_queues_with_fractional_label_and_its_own_expiry(self):
        options = {"reminder_seconds": (10800, 5400, 1800), "targets": ("first", "second")}
        with patch.object(messages, "forecast_outcome", return_value=WinForecast(65)) as forecast:
            self.run_at("inWar", 4, 16, 46, **options)
            self.publish.assert_called_once()
            self.assert_last_event("reminder:5400", wib(4, 17, 30), targets=options["targets"])
            body, = self.queued.values()
            self.assertIn(f"Pengingat {reminder_label(5400)} — Classic War", body)
            self.assertNotIn("Pengingat H-3 Jam", body)
            self.assertIn("Perkiraan peluang menang Kita: 65%", body)
            self.assertIn("Notifikasi ini terlambat", body)
            self.run_at("inWar", 4, 17, 29, **options)
            forecast.assert_called_once()
            self.run_at("inWar", 4, 17, 30, **options)
        self.assert_last_event("reminder:1800", wib(4, 18), targets=options["targets"])
        self.assertEqual([key[-1] for key in self.queued], ["reminder:5400", "reminder:1800"])
        self.run_at("inWar", 4, 18, **options)
        self.assertEqual(self.publish.call_count, 3)
        self.storage.is_notified.assert_not_called()

    def test_start_expires_at_earliest_in_battle_trigger(self):
        options = {"reminder_seconds": (90000, 21600, 10800)}
        self.run_at("inWar", 3, 18, **options)
        self.assert_last_event("start", wib(4, 12))
        self.run_at("inWar", 4, 12, **options)
        self.assert_last_event("reminder:21600", wib(4, 15))

    def test_start_expires_at_end_without_any_valid_reminders(self):
        for seconds in ((), (90000,)):
            with self.subTest(seconds=seconds):
                self.publish.reset_mock()
                self.run_at("inWar", 4, 17, 59, reminder_seconds=seconds)
                self.assert_last_event("start", wib(4, 18))
                self.run_at("inWar", 4, 18, reminder_seconds=seconds)
                self.publish.assert_called_once()

    def test_reminder_trigger_at_battle_start_supersedes_start(self):
        self.run_at("inWar", 3, 18, reminder_seconds=(86400, 10800))
        self.publish.assert_called_once()
        self.assert_last_event("reminder:86400", wib(4, 15))

    def test_legacy_notifications_are_tombstones_even_for_new_targets(self):
        self.legacy.update((self.key, kind) for kind in ("preparation", "start", "reminder", "result"))
        targets = ("new-group", "another-new-group")
        self.run_at("preparation", 2, 18, targets=targets)
        self.run_at("inWar", 3, 18, targets=targets)
        self.run_at("inWar", 4, 15, targets=targets)
        self.run_at("warEnded", 4, 18, targets=targets)
        self.publish.assert_not_called()
        self.client.get_clan.assert_not_called()
        self.assertEqual(self.storage.save_war.call_count, 4)
        self.assertEqual(self.storage.is_notified.call_args_list, [
            call(self.key, "preparation"), call(self.key, "start"),
            call(self.key, "reminder"), call(self.key, "result"),
        ])
        self.run_at("inWar", 4, 17, targets=targets, reminder_seconds=(10800, 3600))
        self.assert_last_event("reminder:3600", wib(4, 18), targets=targets)
        self.assertEqual(self.storage.is_notified.call_count, 4)
        self.storage.mark_notified.assert_not_called()

    def test_reminder_respects_api_quota(self):
        self.war["attacksPerMember"] = 1
        self.run_at("inWar", 4, 15)
        body, = self.queued.values()
        self.assertIn("Ari — sisa 1 attack", body)
        self.assertNotIn("Bima", body)

    def test_ignores_clans_not_in_war(self):
        for payload in (None, {"state": "notInWar"}):
            self.client.get_current_war.return_value = payload
            cycle.run_cycle(self.client, CLAN)
        self.publish.assert_not_called()
        self.storage.is_notified.assert_not_called()
        self.storage.save_war.assert_not_called()

    def test_preparation_still_queues_if_a_profile_is_private(self):
        self.client.get_clan.side_effect = [self.profiles[CLAN], coc.AuthError("private", 403)]
        with self.assertLogs("classic-war", level="WARNING"):
            self.run_at("preparation", 2, 18)
        body, = self.queued.values()
        self.assertIn("Lawan (Lv —)\n🔥 Win streak: belum tersedia", body)
        self.assertEqual(self.storage.save_clan_profiles.call_args.args[1], {CLAN: self.profiles[CLAN]})

    def test_next_war_against_same_opponent_is_not_deduplicated(self):
        self.run_at("preparation", 2, 18)
        self.war.update(preparationStartTime="20261205T110000Z",
                        startTime="20261206T110000Z", endTime="20261207T110000Z")
        self.run_at("preparation", 5, 18)
        self.assertEqual([key[2] for key in self.queued], [self.key[1:], (OPPONENT, wib(6, 18))])

    def test_publish_error_leaves_event_retryable(self):
        self.publish.side_effect = RuntimeError("offline")
        with self.assertRaisesRegex(RuntimeError, "offline"):
            self.run_at("preparation", 2, 18)
        self.publish.side_effect = self.publish_event
        self.run_at("preparation", 2, 18, 5)
        self.assertEqual(len(self.queued), 1)
        self.assertEqual(self.storage.save_war.call_count, 2)
        self.storage.mark_notified.assert_not_called()

    def test_dry_run_previews_without_targets_and_ignores_legacy_database(self):
        self.legacy.add((self.key, "preparation"))
        with patch.object(cycle.notify, "default_target") as default_target:
            self.run_at("preparation", 2, 18, dry_run=True, targets=())
        default_target.assert_not_called()
        self.assert_last_event("preparation", wib(3, 18), targets=(), dry_run=True)
        body, = self.previews
        self.assertIn("Persiapan Classic War Dimulai", body)
        self.assertIn("Lawan (Lv 21)", body)
        self.send.assert_not_called()
        self.assertFalse(self.storage.mock_calls)

    def test_result_uses_stars_first_and_can_draw(self):
        self.ours["stars"] = 11
        self.run_at("warEnded", 4, 18, dry_run=True)
        self.ours.update(stars=12, destructionPercentage=92.8)
        self.run_at("warEnded", 4, 18, dry_run=True)
        loss, draw = self.previews
        self.assertIn("KALAH", loss)
        self.assertIn("SERI", draw)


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
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.argv = ["classic_war"]
        stack.enter_context(patch.object(sys, "argv", self.argv))
        stack.enter_context(patch.object(monitor, "RotatingFileHandler"))
        stack.enter_context(patch.object(monitor.logging, "basicConfig"))
        self.client = stack.enter_context(patch.object(monitor.coc, "CocClient")).return_value
        self.init_schema = stack.enter_context(patch.object(monitor.storage, "init_schema"))
        self.deliveries = stack.enter_context(patch.object(monitor, "deliveries"))
        self.deliveries.flush.return_value = False
        self.run_cycle = stack.enter_context(patch.object(monitor, "run_cycle"))
        self.clans = (
            SimpleNamespace(clan_tag=CLAN, targets=("111@g.us", "222@g.us"),
                            reminder_seconds=(10800, 5400), poll_seconds=60),
            SimpleNamespace(clan_tag=OPPONENT, targets=(), reminder_seconds=(), poll_seconds=120),
        )
        stack.enter_context(patch.object(monitor.app_config, "load_config",
                                         return_value=SimpleNamespace(classic=self.clans)))
        self.routes = {("classic", CLAN): self.clans[0].targets, ("classic", OPPONENT): ()}

    def cycle_call(self, clan, *, dry_run=False):
        return call(self.client, clan.clan_tag, dry_run=dry_run, targets=clan.targets,
                    reminder_seconds=clan.reminder_seconds)

    def test_one_clan_failure_does_not_stop_preview_and_it_skips_schema_and_flush(self):
        self.argv.extend(["--once", "--dry-run"])
        self.run_cycle.side_effect = [coc.AuthError("access denied", 403), None]
        with self.assertLogs("classic-war", level="ERROR"):
            self.assertEqual(monitor.main(), 1)
        self.init_schema.assert_not_called()
        self.assertFalse(self.deliveries.mock_calls)
        self.assertEqual(self.run_cycle.call_args_list, [
            self.cycle_call(clan, dry_run=True) for clan in self.clans
        ])

    def test_once_initializes_both_schemas_and_flushes_after_polling(self):
        self.argv.append("--once")
        order = Mock()
        order.attach_mock(self.init_schema, "init_storage")
        order.attach_mock(self.deliveries, "deliveries")
        order.attach_mock(self.run_cycle, "poll")
        self.assertEqual(monitor.main(), 0)
        self.assertEqual(order.mock_calls, [
            call.init_storage(), call.deliveries.init_schema(),
            call.poll(self.client, CLAN, dry_run=False, targets=self.clans[0].targets,
                      reminder_seconds=(10800, 5400)),
            call.poll(self.client, OPPONENT, dry_run=False, targets=(), reminder_seconds=()),
            call.deliveries.flush(self.routes),
        ])

    def test_flush_still_runs_after_failed_poll_and_reports_failure(self):
        self.argv.append("--once")
        self.run_cycle.side_effect = [coc.AuthError("access denied", 403), None]
        self.deliveries.flush.side_effect = RuntimeError("offline")
        with self.assertLogs("classic-war", level="ERROR") as logs:
            self.assertEqual(monitor.main(), 1)
        self.assertIn("Pengiriman antrean Classic War gagal", logs.output[-1])
        self.deliveries.flush.assert_called_once_with(self.routes)

    def test_loop_honors_each_clans_poll_interval_and_flushes_once_per_loop(self):
        now = 0

        def advance(seconds):
            nonlocal now
            now += seconds
            if now == 180:
                raise KeyboardInterrupt

        with patch.object(monitor, "time") as clock:
            clock.monotonic.side_effect = lambda: now
            clock.sleep.side_effect = advance
            with self.assertRaises(KeyboardInterrupt):
                monitor.main()

        fast, slow = map(self.cycle_call, self.clans)
        self.assertEqual(self.run_cycle.call_args_list, [fast, slow, fast, fast, slow])
        self.assertEqual(clock.sleep.call_args_list, [call(60)] * 3)
        self.assertEqual(self.deliveries.flush.call_args_list, [call(self.routes)] * 3)
