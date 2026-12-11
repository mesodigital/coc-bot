import io
import os
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from decimal import Decimal
from unittest.mock import Mock, call, patch

import deliveries
import notify
from cwl import cycle, notifications, season_summary
from cwl.config import Settings
from cwl.messages import build_season_summary_message
from cwl.season_stats import collect_round_player_stats, summarize_players

CLAN = "#OURS"
SEASON = "2026-12"


def member(tag, name, attack=None):
    result = {"tag": tag, "name": name, "townhallLevel": 16}
    if attack is not None:
        stars, destruction = attack
        result["attacks"] = [{"stars": stars, "destructionPercentage": destruction}]
    return result


def war(members, our_stars, our_destruction, opp_stars, opp_destruction):
    return {
        "state": "warEnded", "teamSize": 3,
        "clan": {"tag": "#OPP", "name": "Lawan", "stars": opp_stars, "attacks": 2,
                 "destructionPercentage": opp_destruction},
        "opponent": {"tag": CLAN, "name": "Kita", "stars": our_stars, "attacks": 2,
                     "destructionPercentage": our_destruction, "members": members},
    }


def sample_wars():
    return [
        war([member("#A", "Ari lama", (3, 100)), member("#B", "Bima", (0, 40)),
             member("#C", "Citra")], 3, 70, 3, 72),
        war([member("#A", "Ari", (1, 82)), member("#C", "Citra", (3, 100)),
             member("#D", "Deni")], 4, 91, 3, 80),
    ]


def round_row(number, payload):
    ours, opponent = payload["opponent"], payload["clan"]
    return {
        "id": number + 10, "round_no": number, "war_tag": f"#WAR{number}",
        "state": "warEnded", "clan_tag": CLAN, "team_size": payload["teamSize"],
        "our_stars": ours["stars"], "our_destruction": ours["destructionPercentage"],
        "our_attacks": ours["attacks"], "opp_stars": opponent["stars"],
        "opp_destruction": opponent["destructionPercentage"],
    }


class SeasonStatsTests(unittest.TestCase):
    def test_summary_is_opt_in(self):
        with patch.dict(os.environ, clear=True):
            self.assertFalse(Settings.from_env().summary_enabled)
            os.environ["CWL_SUMMARY_ENABLED"] = "0"
            self.assertFalse(Settings.from_env().summary_enabled)
            os.environ["CWL_SUMMARY_ENABLED"] = " TrUE "
            self.assertTrue(Settings.from_env().summary_enabled)

    def test_all_five_stats_keep_b0_absence_and_rotation_separate(self):
        wars = sample_wars()
        players = summarize_players(
            p for payload in wars for p in collect_round_player_stats(payload, CLAN))
        by_tag = {p.tag: p for p in players}
        ari, bima, citra, deni = (by_tag[tag] for tag in ("#A", "#B", "#C", "#D"))
        self.assertEqual((ari.name, ari.stars, ari.destruction_total), ("Ari", 4, Decimal(182)))
        self.assertEqual((bima.rounds, bima.missed, bima.zero_stars), (1, 0, 1))
        self.assertEqual((citra.rounds, citra.missed, citra.low_stars), (2, 1, 0))
        self.assertEqual((deni.rounds, deni.missed, deni.attacks), (1, 1, 0))

        rows = [round_row(i, payload) for i, payload in enumerate(wars, start=1)]
        report = build_season_summary_message("Master", "Desember 2026", rows, players)
        for text in (
            "Hasil: 1 menang • 1 kalah • 0 seri", "Total klan: 7⭐ • 4 attack",
            "1. Ari — 4⭐ / 2 attack", "Ari — 182,0% kumulatif • rata-rata 91,0%",
            "Ari — 1 dari 2 attack", "Bima — 1 dari 1 attack (1× B0, 0× B1)",
            "Ari — 1 dari 2 attack (0× B0, 1× B1)", "Citra — 1 dari 2 ronde dimainkan",
        ):
            self.assertIn(text, report)
        self.assertNotIn("Ari lama", report)

    def test_incomplete_war_data_does_not_produce_a_final_snapshot(self):
        payload = sample_wars()[0]
        payload["opponent"]["members"][0]["attacks"][0].pop("destructionPercentage")
        self.assertIsNone(collect_round_player_stats(payload, CLAN))
        payload = sample_wars()[0]
        payload["opponent"]["members"].pop()
        self.assertIsNone(collect_round_player_stats(payload, CLAN))
        payload = sample_wars()[0]
        payload["opponent"]["members"][0].pop("attacks")
        self.assertIsNone(collect_round_player_stats(payload, CLAN))


class SeasonSummaryCycleTests(unittest.TestCase):
    def setUp(self):
        self.settings = Settings(CLAN, 600, 2, summary_enabled=True)
        self.wars = dict(zip(("#WAR1", "#WAR2"), sample_wars()))
        self.rows = {i: round_row(i, payload) for i, payload in enumerate(self.wars.values(), 1)}
        self.snapshots = {}
        self.client = Mock()
        self.client.get_leaguegroup.return_value = {
            "season": SEASON, "state": "ended",
            "rounds": [{"warTags": ["#WAR1"]}, {"warTags": ["#WAR2"]}],
        }
        self.client.get_clan.return_value = {"warLeague": {"name": "Master"}}
        self.client.get_war.side_effect = self.wars.get
        self.db = Mock()
        self.db.get_round.side_effect = lambda season, clan_tag, number: self.rows.get(number)
        self.db.upsert_season.return_value = None
        self.db.has_war_results.return_value = True
        self.db.get_round_player_stats.side_effect = lambda id_: self.snapshots.get(id_, [])
        self.db.save_round_player_stats.side_effect = self.snapshots.__setitem__
        self.db.is_notified.return_value = True
        self.db.is_season_summary_notified.return_value = False
        self.events = {}
        self.send = self.start_patch(patch.object(notify, "send_whatsapp"))
        self.start_patch(patch.object(deliveries, "is_published",
                                      side_effect=lambda *key: key in self.events))
        real_publish = deliveries.publish

        def publish(mode, clan, identity, kind, targets, build_body, **kwargs):
            if kwargs.get("dry_run"):
                return real_publish(mode, clan, identity, kind, targets, build_body, **kwargs)
            key = (mode, clan, identity, kind)
            if key in self.events:
                return False
            self.events[key] = (targets, build_body())
            return True

        self.publish = self.start_patch(patch.object(deliveries, "publish", side_effect=publish))
        self.start_patch(patch.dict(os.environ, GROUP_TARGET="group", WA_TARGET="dm"))
        for module in (cycle, season_summary, notifications):
            self.start_patch(patch.object(module, "db", self.db))

    def start_patch(self, patcher):
        self.addCleanup(patcher.stop)
        return patcher.start()

    def poll(self, **kwargs):
        return cycle.run_cycle(self.client, self.settings, **kwargs)

    def event(self, identity, kind):
        return self.events["cwl", CLAN, (identity,), kind]

    def test_flag_off_and_group_not_ended_do_not_prepare_summary(self):
        self.assertFalse(cycle.run_cycle(self.client, replace(self.settings, summary_enabled=False)))
        self.client.get_leaguegroup.return_value["state"] = "inWar"
        self.assertTrue(self.poll())
        self.db.is_season_summary_notified.assert_not_called()
        self.client.get_war.assert_not_called()
        self.send.assert_not_called()

    def test_placeholder_round_blocks_summary(self):
        self.client.get_leaguegroup.return_value["rounds"][1]["warTags"] = ["#0"]
        self.assertTrue(self.poll())
        self.db.is_season_summary_notified.assert_not_called()
        self.send.assert_not_called()

    def test_backfill_only_missing_snapshot_and_queue_once(self):
        self.snapshots[11] = collect_round_player_stats(self.wars["#WAR1"], CLAN)
        self.assertFalse(self.poll())
        self.assertFalse(self.poll())
        self.client.get_war.assert_called_once_with("#WAR2")
        self.assertIn(12, self.snapshots)
        self.publish.assert_called_once()
        targets, text = self.event(SEASON, "season summary")
        self.assertEqual(targets, ("group",))
        self.assertIn("Rekap Musim CWL", text)
        self.assertIn(CLAN, text)
        self.send.assert_not_called()

    def test_unavailable_war_delays_summary_and_backfills_other_rounds(self):
        first = self.wars.pop("#WAR1")
        with self.assertLogs("coc-bot", level="WARNING") as logs:
            self.poll()
        self.assertIn("round 1", logs.output[0])
        self.publish.assert_not_called()
        self.assertIn(12, self.snapshots)
        self.wars["#WAR1"] = first
        self.poll()
        self.publish.assert_called_once()
        self.assertEqual(self.client.get_war.call_args_list,
                         [call("#WAR1"), call("#WAR2"), call("#WAR1")])

    def test_dry_run_previews_latest_result_without_database_or_sending(self):
        with redirect_stdout(io.StringIO()) as output:
            self.poll(dry_run=True)
        self.assertIn("DRY RUN [result]", output.getvalue())
        self.assertIn("Round 2/2", output.getvalue())
        self.assertEqual(self.db.mock_calls, [])
        self.send.assert_not_called()

    def test_legacy_summary_history_prevents_replay_to_new_targets(self):
        self.db.is_season_summary_notified.return_value = True
        self.assertFalse(cycle.run_cycle(self.client, replace(self.settings, targets=("new",))))
        self.publish.assert_not_called()
        self.client.get_war.assert_not_called()

    def test_last_round_result_is_queued_before_season_summary(self):
        self.db.is_notified.side_effect = lambda *key: key == (11, "result")
        self.db.upsert_round.return_value = 12
        self.db.has_war_results.return_value = True

        self.assertTrue(self.poll())
        self.assertIn("CWL Selesai", self.event("#WAR2", "result")[1])
        self.assertEqual(len(self.events), 1)
        self.assertIn(12, self.snapshots)

        self.assertFalse(self.poll())
        self.assertEqual(len(self.events), 2)
        self.assertIn("Rekap Musim CWL", self.event(SEASON, "season summary")[1])
        self.send.assert_not_called()

    def test_snapshot_failure_does_not_prevent_normal_round_notification(self):
        self.client.get_leaguegroup.return_value["state"] = "inWar"
        self.db.upsert_round.side_effect = (11, 12)
        self.db.is_notified.side_effect = lambda *key: key == (12, "result")
        self.db.save_round_player_stats.side_effect = RuntimeError("offline")
        with self.assertLogs("coc-bot", level="ERROR"):
            self.poll()
        self.assertIn("CWL Selesai", self.event("#WAR1", "result")[1])
        self.send.assert_not_called()
        self.db.save_round_player_stats.assert_called_once()
        self.db.is_season_summary_notified.assert_not_called()
