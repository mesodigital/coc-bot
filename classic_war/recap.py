"""Hitung sorotan pemain dari roster dan serangan di payload war."""
from collections import Counter, defaultdict


def _attacks(member):
    return member.get("attacks") or []


def unused_attacks(war):
    for member in war.clan.get("members") or []:
        remaining = war.attacks_per_member - len(_attacks(member))
        if remaining > 0:
            yield member["name"], remaining


def low_star_hits(members):
    for member in members:
        counts = Counter(attack.get("stars") for attack in _attacks(member))
        if counts[0] or counts[1]:
            yield member["name"], counts[0], counts[1]


def fastest_hits(members):
    best_by_player = []
    for member in members:
        durations = [attack.get("duration") for attack in _attacks(member)]
        durations = [seconds for seconds in durations if type(seconds) is int and seconds >= 0]
        if durations:
            best_by_player.append((member["name"], min(durations)))
    if not best_by_player:
        return []
    fastest = min(seconds for _, seconds in best_by_player)
    return [(name, seconds) for name, seconds in best_by_player if seconds == fastest]


def _defense_score(attack):
    stars, damage = attack.get("stars"), attack.get("destructionPercentage")
    if type(stars) is int and type(damage) is int:
        return stars, damage
    return None


def resilient_defenses(war):
    incoming = defaultdict(list)
    for member in war.opponent.get("members") or []:
        for attack in _attacks(member):
            if attack.get("defenderTag"):
                incoming[attack["defenderTag"]].append(_defense_score(attack))

    for member in war.clan.get("members") or []:
        tag = member.get("tag")
        if not tag:
            continue
        hits = incoming[tag]
        count = max(member.get("opponentAttacks") or 0, len(hits))
        if count < 2:
            continue
        known = [hit for hit in hits if hit is not None]
        summary = _defense_score(member.get("bestOpponentAttack") or {})
        if summary is None and len(known) != count:
            continue  # Jangan sebut base bertahan kalau masih ada serangan yang tidak terlihat.
        if summary is not None:
            known.append(summary)
        if any(stars == 3 or damage == 100 for stars, damage in known):
            continue
        stars, damage = max(known)
        yield member["name"], count, stars, damage
