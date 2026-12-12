import random
import unittest
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from classic_war.forecast import estimate_win_percent
from classic_war.messages import build_reminder_message
from classic_war.war import War


def _war(ours, theirs, our_score, their_score, *, quota=2, state="inWar"):
    def side(prefix, enemy, logs, official_score):
        members = []
        for i, log in enumerate(logs):
            member = {"tag": f"#{prefix}{i}", "name": f"{prefix}{i}"}
            if log:
                member["attacks"] = [
                    {"defenderTag": f"#{enemy}{base}", "stars": stars,
                     "destructionPercentage": damage}
                    for base, stars, damage in log
                ]
            members.append(member)
        return {"name": prefix, "members": members, "attacks": sum(map(len, logs)),
                "stars": official_score[0], "destructionPercentage": official_score[1]}

    start = datetime(2026, 12, 3, tzinfo=timezone.utc)
    return War(state, side("A", "B", ours, our_score), side("B", "A", theirs, their_score),
               len(ours), quota, None, start, start + timedelta(days=1))


def _in_progress():
    return _war([[(0, 2, 80)], []], [[(0, 2, 70)], []], (2, 40), (2, 35))


class ClassicWarForecastTests(unittest.TestCase):
    def test_requires_complete_disjoint_tagged_rosters(self):
        for label, corrupt in (
            ("missing roster", lambda w: w.opponent.pop("members")),
            ("short roster", lambda w: w.clan["members"].pop()),
            ("missing tag", lambda w: w.clan["members"][0].pop("tag")),
            ("duplicate tag", lambda w: w.clan["members"][1].update(tag="#A0")),
            ("overlap", lambda w: w.opponent["members"][1].update(tag="#A1")),
        ):
            with self.subTest(label=label):
                war = _in_progress()
                corrupt(war)
                self.assertIsNone(estimate_win_percent(war))

    def test_requires_positive_integer_size_and_quota(self):
        for changes in ({"team_size": True}, {"team_size": 0}, {"attacks_per_member": -1},
                        {"attacks_per_member": 2.0}):
            with self.subTest(changes=changes):
                self.assertIsNone(estimate_win_percent(replace(_in_progress(), **changes)))

    def test_requires_raw_logs_and_official_scores_to_agree(self):
        for label, corrupt in (
            ("missing count", lambda side, _: side.pop("attacks")),
            ("unlogged attack", lambda side, _: side.update(attacks=2)),
            ("extra raw attack", lambda side, _: side.update(attacks=0)),
            ("missing stars", lambda side, _: side.pop("stars")),
            ("wrong stars", lambda side, _: side.update(stars=1)),
            ("missing destruction", lambda side, _: side.pop("destructionPercentage")),
            ("wrong destruction", lambda side, _: side.update(destructionPercentage=35.01)),
            ("nonfinite destruction", lambda side, _: side.update(destructionPercentage=float("nan"))),
            ("missing raw list", lambda side, _: side["members"][0].pop("attacks")),
            ("missing defender", lambda _, hit: hit.pop("defenderTag")),
            ("own defender", lambda _, hit: hit.update(defenderTag="#B1")),
            ("invalid defender", lambda _, hit: hit.update(defenderTag=[])),
            ("invalid stars", lambda _, hit: hit.update(stars=4)),
            ("noninteger damage", lambda _, hit: hit.update(destructionPercentage=70.0)),
            ("out-of-range damage", lambda _, hit: hit.update(destructionPercentage=101)),
            ("impossible triple", lambda _, hit: hit.update(stars=3)),
        ):
            with self.subTest(label=label):
                war = _in_progress()
                corrupt(war.opponent, war.opponent["members"][0]["attacks"][0])
                self.assertIsNone(estimate_win_percent(war))

    def test_checks_per_player_quota_even_when_total_count_matches(self):
        war = _war([[(0, 2, 80), (1, 1, 55)], []], [[(0, 2, 70)], []],
                   (3, 67.5), (2, 35), quota=1)
        self.assertIsNone(estimate_win_percent(war))

    def test_does_not_forecast_unresolved_war_from_prior_alone(self):
        self.assertIsNone(estimate_win_percent(_war([[]], [[]], (0, 0), (0, 0))))
        self.assertIsNone(estimate_win_percent(_war([[(0, 2, 70)]], [[]], (2, 70), (0, 0))))

    def test_resolved_scores_rank_stars_then_destruction_and_ties_are_not_wins(self):
        for opponent, expected in (((1, 90), 100), ((2, 59), 100), ((2, 60), 0), ((2, 61), 0)):
            with self.subTest(opponent=opponent):
                war = _war([[(0, 2, 60)]], [[(0, *opponent)]], (2, 60), opponent, quota=1)
                self.assertEqual(estimate_win_percent(war), expected)

    def test_finished_war_does_not_project_unused_quota(self):
        war = _war([[(0, 1, 55)]], [[]], (1, 55), (0, 0), state="warEnded")
        self.assertEqual(estimate_win_percent(war), 100)
        war.opponent.pop("attacks")
        self.assertIsNone(estimate_win_percent(war))

    def test_locked_win_and_perfect_draw_with_slots_left(self):
        perfect = [[(0, 3, 100)], [(1, 3, 100)]]
        behind = [[(0, 2, 95), (1, 2, 70)], [(0, 1, 98)]]
        win = _war(perfect, behind, (6, 100), (4, 82.5))
        self.assertEqual(estimate_win_percent(win), 100)
        self.assertEqual(estimate_win_percent(replace(win, clan=win.opponent, opponent=win.clan)), 0)
        self.assertEqual(estimate_win_percent(_war(perfect, perfect, (6, 100), (6, 100))), 0)

    def test_reminder_shows_100_percent_no_loss_for_perfect_lead(self):
        ours = [[(i, 3, 100)] for i in range(35)]
        for i in range(7):
            ours[i].append((i, 3, 100))
        theirs = [[(i, 3, 100)] for i in range(18)] + [[(18, 2, 86)]] + [[] for _ in range(16)]
        for i in range(5):
            theirs[i].append((i, 3, 100))
        war = _war(ours, theirs, (105, 100), (56, 53.89))
        war.clan["name"] = "CP Clan"
        war.opponent["name"] = "LEGION.ID"

        message = build_reminder_message(war)
        self.assertIn("CP Clan: 105⭐ (100,00%) • 42/70 attack", message)
        self.assertIn("LEGION.ID: 56⭐ (53,89%) • 24/70 attack", message)
        self.assertIn("Peluang tidak kalah CP Clan: 100%", message)
        self.assertIn("memaksa seri", message)
        self.assertNotIn("Perkiraan peluang menang", message)

    def test_reminder_distinguishes_locked_win_from_locked_draw(self):
        perfect = [[(0, 3, 100)], [(1, 3, 100)]]
        behind = [[(0, 2, 95), (1, 2, 70)], [(0, 1, 98)]]
        win = build_reminder_message(_war(perfect, behind, (6, 100), (4, 82.5)))
        draw = build_reminder_message(_war(perfect, perfect, (6, 100), (6, 100)))
        self.assertIn("Peluang menang A: 100%", win)
        self.assertIn("Hasil terkunci: seri", draw)
        for message in (win, draw):
            self.assertNotIn("Simulasi dari serangan", message)

    def test_uses_one_best_attack_per_base_and_checks_optional_summary(self):
        war = _war([[(0, 1, 99), (1, 2, 65)], [(0, 2, 70), (1, 2, 59)]],
                   [[(0, 2, 67)], [(1, 2, 67)]], (4, 67.5), (4, 67), state="warEnded")
        base = war.opponent["members"][0]
        base["bestOpponentAttack"] = war.clan["members"][1]["attacks"][0]
        self.assertEqual(estimate_win_percent(war), 100)
        base["bestOpponentAttack"] = war.clan["members"][0]["attacks"][0]
        self.assertIsNone(estimate_win_percent(war))
        base["bestOpponentAttack"] = war.clan["members"][1]["attacks"][0]
        war.clan["members"][1]["attacks"].pop(0)
        self.assertIsNone(estimate_win_percent(war))

    def test_accepts_two_decimal_official_destruction(self):
        war = _war([[(0, 2, 80)], [], []], [[], [], []], (2, 26.67), (0, 0), state="warEnded")
        self.assertEqual(estimate_win_percent(war), 100)
        war.clan["destructionPercentage"] = 26.66
        self.assertIsNone(estimate_win_percent(war))

    def test_simulates_only_untripled_bases_and_uses_clans_own_attack_mix(self):
        ours = [[(0, 3, 100), (1, 2, 65)], [(1, 0, 20)]]
        theirs = [[(0, 3, 100), (1, 2, 65)], [(0, 2, 66), (1, 2, 58)]]
        war = _war(ours, theirs, (5, 82.5), (5, 82.5))
        # One slot remains, and only hits > (2, 65) on the untripled base win.
        # The original pool has 3/7 such hits; adding a repeat triple lifts it to 4/7.
        stronger = _war([ours[0], [(0, 3, 100)]], theirs, (5, 82.5), (5, 82.5))
        low, high = estimate_win_percent(war), estimate_win_percent(stronger)
        self.assertAlmostEqual(low, 300 / 7, delta=4)
        self.assertAlmostEqual(high, 400 / 7, delta=4)

    def test_forecast_is_deterministic_without_mutating_snapshot_or_global_rng(self):
        war = _in_progress()
        before = deepcopy(war)
        rng_state = random.getstate()
        expected = estimate_win_percent(war)
        self.assertIs(type(expected), int)
        self.assertTrue(0 < expected < 100)
        self.assertEqual(estimate_win_percent(war), expected)
        self.assertEqual(war, before)
        self.assertEqual(random.getstate(), rng_state)
        for side in (war.clan, war.opponent):
            side["members"].reverse()
        self.assertEqual(estimate_win_percent(war), expected)


if __name__ == "__main__":
    unittest.main()
