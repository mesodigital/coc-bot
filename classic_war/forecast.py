"""Estimate Classic War wins at H-3 from the current war snapshot."""
from dataclasses import dataclass
from math import isclose
from random import Random
from typing import Literal, Optional

from classic_war.war import War

_Score = tuple[int, int]  # Stars, then destruction (summed across bases for a clan).
_EMPTY = (0, 0)
_TRIPLE = (3, 100)
_PRIOR = ((0, 25), (1, 50), (2, 75), _TRIPLE)
_TRIALS = 2000


@dataclass(frozen=True)
class WinForecast:
    win_percent: Optional[int]
    guarantee: Optional[Literal["win", "draw", "no_win", "win_or_draw"]] = None


@dataclass(frozen=True)
class _Side:
    score: _Score
    open_bases: tuple[_Score, ...]
    remaining: int
    observed: tuple[_Score, ...]

    def ceiling(self) -> _Score:
        # No future attack can improve the score by more than tripling its target.
        gains = sorted(((3 - stars, 100 - damage) for stars, damage in self.open_bases),
                       reverse=True)[:self.remaining]
        return self.score[0] + sum(s for s, _ in gains), self.score[1] + sum(d for _, d in gains)


def _roster(side, size):
    members = side.get("members") if isinstance(side, dict) else None
    if not isinstance(members, list) or len(members) != size:
        return None
    roster = {}
    for member in members:
        tag = member.get("tag") if isinstance(member, dict) else None
        if not isinstance(tag, str) or not tag.strip() or tag in roster:
            return None
        roster[tag] = member
    return roster


def _attack_score(attack) -> Optional[_Score]:
    if not isinstance(attack, dict):
        return None
    stars, damage = attack.get("stars"), attack.get("destructionPercentage")
    if type(stars) is not int or not 0 <= stars <= 3:
        return None
    if type(damage) is not int or not 0 <= damage <= 100:
        return None
    if (stars == 3) != (damage == 100):
        return None
    return stars, damage


def _read_side(side, attackers, defenders, quota) -> Optional[_Side]:
    best = {}
    observed = []
    for member in attackers.values():
        attacks = member.get("attacks", [])
        if not isinstance(attacks, list) or len(attacks) > quota:
            return None
        for attack in attacks:
            score = _attack_score(attack)
            if score is None:
                return None
            tag = attack.get("defenderTag")
            if not isinstance(tag, str) or tag not in defenders:
                return None
            observed.append(score)
            best[tag] = max(best.get(tag, _EMPTY), score)

    used = side.get("attacks")
    if type(used) is not int or used != len(observed):
        return None

    for tag, member in defenders.items():
        summary = member.get("bestOpponentAttack")
        if summary is not None:
            score = _attack_score(summary)
            if score is None or score != best.get(tag) or summary.get("defenderTag", tag) != tag:
                return None

    stars = sum(s for s, _ in best.values())
    damage = sum(d for _, d in best.values())
    official_stars, official_damage = side.get("stars"), side.get("destructionPercentage")
    if type(official_stars) is not int or official_stars != stars:
        return None
    if type(official_damage) not in (int, float) or not 0 <= official_damage <= 100:
        return None
    # Accept a full-precision average or one rounded to two decimal places.
    if not isclose(official_damage, damage / len(defenders), rel_tol=0, abs_tol=0.005000001):
        return None

    open_bases = sorted(best.get(tag, _EMPTY) for tag in defenders
                        if best.get(tag) != _TRIPLE)
    return _Side((stars, damage), tuple(open_bases), quota * len(attackers) - used,
                 tuple(sorted(observed)))


def _play_out(side: _Side, outcomes: tuple[_Score, ...], rng: Random) -> _Score:
    targets = list(side.open_bases)
    stars, damage = side.score
    for _ in range(side.remaining):
        if not targets:
            break
        i = rng.randrange(len(targets))
        old = targets[i]
        hit = rng.choice(outcomes)
        if hit > old:
            stars += hit[0] - old[0]
            damage += hit[1] - old[1]
            if hit == _TRIPLE:
                targets.pop(i)
            else:
                targets[i] = hit
    return stars, damage


def forecast_outcome(war: War) -> Optional[WinForecast]:
    """Report mathematical guarantees separately from the outright win chance.

    Require two full, disjoint tagged rosters and raw attacks that match both
    official attack counts and reconstructed scores. An absent player attack
    list means zero attacks only if the counts reconcile. Optional defender
    best-attack summaries corroborate the raw attacks, never replace them.

    For an unresolved war, assume all unused slots are played. Pool each clan's
    observed (stars, destruction) pairs with one common pseudo-attack for each
    star count: 0/25, 1/50, 2/75, 3/100. For each slot, draw from that pool with
    replacement and target a uniformly random untripled base (retries allowed).
    This ignores individual skill, matchups and targeting strategy. No estimate
    is made if a clan still needs simulated attacks but has no observed hits.

    Compare summed best-per-base stars, then summed best-per-base destruction
    (equivalent to the average for equal roster sizes). Draws are not wins.
    Use 2,000 trials with a fixed local seed when the win chance isn't exact.
    """
    size, quota = war.team_size, war.attacks_per_member
    if type(size) is not int or size < 1 or type(quota) is not int or quota < 1:
        return None
    clan = _roster(war.clan, size)
    opponent = _roster(war.opponent, size)
    if clan is None or opponent is None or clan.keys() & opponent.keys():
        return None
    ours = _read_side(war.clan, clan, opponent, quota)
    theirs = _read_side(war.opponent, opponent, clan, quota)
    if ours is None or theirs is None:
        return None

    our_best, their_best = (ours.score, theirs.score) if war.state == "warEnded" else (
        ours.ceiling(), theirs.ceiling())
    if ours.score > their_best:
        return WinForecast(100, "win")
    if ours.score == our_best == theirs.score == their_best:
        return WinForecast(0, "draw")
    if our_best <= theirs.score:
        return WinForecast(0, "no_win")

    guarantee = "win_or_draw" if ours.score == their_best else None
    if any(side.remaining and side.open_bases and not side.observed for side in (ours, theirs)):
        return WinForecast(None, guarantee) if guarantee else None

    our_outcomes = ours.observed + _PRIOR
    their_outcomes = theirs.observed + _PRIOR
    rng = Random(0)
    wins = sum(_play_out(ours, our_outcomes, rng) > _play_out(theirs, their_outcomes, rng)
               for _ in range(_TRIALS))
    return WinForecast(round(100 * wins / _TRIALS), guarantee)


def estimate_win_percent(war: War) -> Optional[int]:
    """Return the clan's outright win chance, rounded to a whole percent."""
    forecast = forecast_outcome(war)
    return forecast.win_percent if forecast is not None else None
