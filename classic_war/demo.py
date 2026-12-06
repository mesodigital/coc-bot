"""Pratinjau/simulasi keempat pesan, tanpa CoC API atau Postgres."""
import argparse
import os
import re
from datetime import datetime

from cwl.config import load_dotenv
from cwl.war import WIB
from notify import send_whatsapp

from . import messages
from .war import War


def _side(tag, name, level, players, defender_tag, hits):
    members = [{"tag": f"{tag}{i}", "name": player} for i, player in enumerate(players, 1)]
    best = {}
    for attacker, defender, stars, damage, duration in hits:
        target = f"{defender_tag}{defender}"
        members[attacker - 1].setdefault("attacks", []).append({
            "defenderTag": target, "stars": stars, "destructionPercentage": damage,
            "duration": duration,
        })
        best[target] = max(best.get(target, (0, 0)), (stars, damage))
    return {"tag": tag, "name": name, "clanLevel": level, "members": members,
            "attacks": len(hits), "stars": sum(s for s, _ in best.values()),
            "destructionPercentage": sum(d for _, d in best.values()) / len(players)}


def _sample_war(state):
    our_hits = [(2, 1, 0, 42, 142), (3, 1, 2, 89, 120), (3, 2, 3, 100, 110),
                (4, 3, 2, 79, 113), (4, 4, 3, 100, 130), (5, 5, 2, 91, 108),
                (5, 5, 1, 77, 124)]
    their_hits = [(1, 1, 1, 51, 146), (1, 2, 3, 100, 117), (2, 1, 2, 84, 137),
                  (3, 3, 3, 100, 100), (4, 4, 2, 79, 129), (5, 5, 2, 91, 135)]
    if state == "warEnded":
        our_hits.append((2, 3, 3, 100, 87))
        their_hits += [(2, 4, 3, 100, 124), (3, 5, 2, 95, 133)]
    ours = _side("#KITA", "Klan Kita", 24, ["Ari", "Bima", "Citra", "Dewi", "Eka"],
                 "#LAWAN", our_hits)
    theirs = _side("#LAWAN", "Klan Lawan", 22, ["Fani", "Galih", "Hana", "Iqbal", "Jihan"],
                   "#KITA", their_hits)
    return War(state, ours, theirs, 5, 2,
               datetime(2026, 12, 6, 19, tzinfo=WIB), datetime(2026, 12, 7, 19, tzinfo=WIB),
               datetime(2026, 12, 8, 19, tzinfo=WIB))


def build_samples():
    war = _sample_war("inWar")
    profiles = {
        "#KITA": {"warWinStreak": 4, "warWins": 138, "warTies": 9, "warLosses": 52},
        "#LAWAN": {"warWinStreak": 2, "warWins": 122, "warTies": 11, "warLosses": 68},
    }
    return [messages.build_preparation_message(war, profiles), messages.build_start_message(war),
            messages.build_reminder_message(war), messages.build_result_message(_sample_war("warEnded"))]


def send_samples(samples, target):
    # Gagal tertutup: jangan pernah menyerahkan tujuan kosong ke fallback GROUP_TARGET.
    if not re.fullmatch(r"\+?[1-9][0-9]{7,14}(?:@s\.whatsapp\.net)?", target):
        raise ValueError("WA_TARGET harus berisi nomor pribadi yang valid, bukan grup.")
    number = target.split("@", 1)[0].lstrip("+")
    for index, body in enumerate(samples, 1):
        try:
            response = send_whatsapp(f"[CONTOH CLASSIC WAR]\n\n{body}", number=number)
        except Exception as exc:
            status = re.match(r"Evolution API HTTP [0-9]{3}", str(exc))
            cause = status.group() if status else type(exc).__name__
            raise RuntimeError(f"Pengiriman berhenti pada contoh {index}/{len(samples)}: {cause}.") from None
        if isinstance(response, dict) and response.get("status") == "ERROR":
            raise RuntimeError(f"Evolution API menolak contoh {index}/{len(samples)}.")
        print(f"Evolution API menerima contoh {index}/{len(samples)} ke nomor pribadi.", flush=True)


def main():
    parser = argparse.ArgumentParser(description="Pratinjau pesan dummy Classic War")
    parser.add_argument("--send", action="store_true", help="kirim empat contoh hanya ke WA_TARGET")
    args = parser.parse_args()
    samples = build_samples()
    if not args.send:
        print("\n\n---\n\n".join(samples))
        return
    load_dotenv()
    try:
        send_samples(samples, os.environ.get("WA_TARGET", "").strip())
    except (ValueError, RuntimeError) as exc:
        raise SystemExit(str(exc)) from None


if __name__ == "__main__":
    main()
