"""Ekstraksi dan agregasi statistik peserta CWL berdasarkan tag pemain."""
from dataclasses import dataclass
from decimal import Decimal

from .war import sides


def collect_round_player_stats(war, clan_tag):
    """Snapshot roster final, atau None jika payload tidak cukup untuk rekap."""
    if not war or war.get("state") != "warEnded":
        return None
    if clan_tag not in (war.get("clan", {}).get("tag"), war.get("opponent", {}).get("tag")):
        return None
    ours, _ = sides(war, clan_tag)
    members = ours.get("members")
    if not isinstance(members, list) or not members or len(members) != war.get("teamSize"):
        return None

    players = []
    tags = set()
    for member in members:
        tag = member.get("tag")
        if not tag or tag in tags:
            return None
        tags.add(tag)
        attacks = member.get("attacks", [])
        if not isinstance(attacks, list):
            return None
        stars = []
        destruction = Decimal(0)
        for attack in attacks:
            score = attack.get("stars")
            percent = attack.get("destructionPercentage")
            if type(score) is not int or not 0 <= score <= 3:
                return None
            if type(percent) not in (int, float) or not 0 <= percent <= 100:
                return None
            stars.append(score)
            destruction += Decimal(str(percent))
        players.append({
            "player_tag": tag,
            "player_name": member.get("name") or "",
            "attacks": len(attacks),
            "stars": sum(stars),
            "destruction_total": destruction,
            "three_stars": stars.count(3),
            "zero_stars": stars.count(0),
            "one_star": stars.count(1),
        })
    if sum(p["attacks"] for p in players) != ours.get("attacks"):
        return None
    return players


@dataclass
class PlayerSeasonStats:
    tag: str
    name: str
    rounds: int = 0
    missed: int = 0
    attacks: int = 0
    stars: int = 0
    destruction_total: Decimal = Decimal(0)
    three_stars: int = 0
    zero_stars: int = 0
    one_star: int = 0

    @property
    def low_stars(self):
        return self.zero_stars + self.one_star


def summarize_players(round_players):
    """Gabungkan snapshot dalam urutan ronde agar nama terbaru yang tampil."""
    by_tag = {}
    for row in round_players:
        tag = row["player_tag"]
        if tag not in by_tag:
            by_tag[tag] = PlayerSeasonStats(tag=tag, name=tag)
        player = by_tag[tag]
        player.name = row["player_name"] or player.name
        player.rounds += 1
        player.missed += row["attacks"] == 0
        player.attacks += row["attacks"]
        player.stars += row["stars"]
        player.destruction_total += row["destruction_total"]
        player.three_stars += row["three_stars"]
        player.zero_stars += row["zero_stars"]
        player.one_star += row["one_star"]
    return list(by_tag.values())
