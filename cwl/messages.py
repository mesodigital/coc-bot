"""Format pesan WhatsApp untuk setiap event CWL."""
from datetime import datetime

from .war import WIB, parse_api_time, sides

DAYS = ["Sen", "Sel", "Rab", "Kam", "Jum", "Sab", "Min"]
MONTHS = ["Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu",
          "Sep", "Okt", "Nov", "Des"]
MONTHS_FULL = ["Januari", "Februari", "Maret", "April", "Mei", "Juni",
               "Juli", "Agustus", "September", "Oktober", "November",
               "Desember"]


def fmt_time(dt):
    if not dt:
        return "-"
    return (f"{DAYS[dt.weekday()]}, {dt.day} {MONTHS[dt.month - 1]} "
            f"{dt.hour:02d}.{dt.minute:02d} WIB")


def fmt_pct(x):
    if x is None:
        return "-"
    return f"{x:.1f}%".replace(".", ",")


def season_label(season):
    try:
        y, m, _ = season.split("-")
        return f"{MONTHS_FULL[int(m) - 1]} {y}"
    except Exception:  # noqa: BLE001
        return season


def build_start_message(league_name, label, round_no, total_rounds, war,
                        rank, rank_total, rank_stars, transfers, *, clan_tag):
    ours, opp = sides(war, clan_tag)
    team = war.get("teamSize")
    lines = [
        f"⚔️ CWL Dimulai — Round {round_no}/{total_rounds}",
        f"🏆 {league_name} • {label}",
        "",
        (
            f"{ours['name']} (Lv {ours.get('clanLevel')}) vs "
            f"{opp['name']} (Lv {opp.get('clanLevel')})"
        ),
        f"👥 {team} vs {team}",
    ]
    if rank:
        lines.append(f"📊 Klasemen: peringkat {rank} dari {rank_total} ({rank_stars:d}⭐)")
    else:
        lines.append("📊 Klasemen: belum terbentuk — round pertama")
    start = fmt_time(parse_api_time(war.get("startTime")))
    end = fmt_time(parse_api_time(war.get("endTime")))
    lines.append(f"🕐 Battle: {start} – {end}")
    if transfers is not None:
        out_names, in_names = transfers
        lines += ["", "🔄 Transfer pemain:"]
        if out_names or in_names:
            if out_names:
                lines.append("Keluar: " + ", ".join(
                    f"{n} (TH{th:d})" for n, th in out_names))
            if in_names:
                lines.append("Masuk: " + ", ".join(
                    f"{n} (TH{th:d})" for n, th in in_names))
        else:
            lines.append("Tidak ada perubahan.")
    return "\n".join(lines)


def build_reminder_message(round_no, total_rounds, war, missing, end_time,
                           *, clan_tag, now=None):
    ours, opp = sides(war, clan_tag)
    now = now if now is not None else datetime.now(WIB)
    seconds = max(0, int((end_time - now).total_seconds()))
    mins = seconds // 60
    if mins >= 60:
        when = f"{mins // 60} jam"
        if mins % 60:
            when += f" {mins % 60} menit"
    elif mins:
        when = f"{mins} menit"
    else:
        when = f"{seconds} detik"
    lines = [
        f"⏰ CWL Round {round_no}/{total_rounds} — {when} lagi berakhir!",
        f"{ours['name']} vs {opp['name']}",
        "",
        f"Belum attack ({len(missing)} orang):",
    ]
    for m in missing:
        lines.append(f"• {m['name']} (TH{m.get('townhallLevel'):d})")
    lines += ["", f"Segera attack sebelum {fmt_time(end_time)}!"]
    return "\n".join(lines)


def build_result_message(league_name, label, round_no, total_rounds, war,
                         *, clan_tag):
    ours, opp = sides(war, clan_tag)
    our_stars = ours.get("stars", 0)
    opp_stars = opp.get("stars", 0)
    if our_stars > opp_stars:
        result = "MENANG ✅"
    elif our_stars < opp_stars:
        result = "KALAH ❌"
    else:
        result = "SERI 🤝"
    team = war.get("teamSize")
    lines = [
        f"🏆 CWL Selesai — Round {round_no}/{total_rounds}",
        f"🏆 {league_name} • {label}",
        "",
        (
            f"{ours['name']} {our_stars:d}⭐ ({fmt_pct(ours.get('destructionPercentage'))}) vs "
            f"{opp['name']} {opp_stars:d}⭐ ({fmt_pct(opp.get('destructionPercentage'))})"
        ),
        f"Serangan: {ours.get('attacks', 0):d}/{team:d} vs {opp.get('attacks', 0):d}/{team:d}",
        f"Hasil: {result}",
    ]
    members = ours.get("members", [])
    no_attack = [m for m in members if not m.get("attacks")]
    low = []
    for m in members:
        atks = m.get("attacks") or []
        if atks and atks[0].get("stars", 0) <= 1:
            low.append((m, atks[0]))
    lines += ["", f"❌ Tidak attack ({len(no_attack)} orang):"]
    if no_attack:
        for m in no_attack:
            lines.append(f"• {m['name']} (TH{m.get('townhallLevel'):d})")
    else:
        lines.append("Tidak ada — semua sudah attack.")
    lines += ["", f"⚠️ Attack 0–1 bintang ({len(low)} orang):"]
    if low:
        for m, a in low:
            lines.append(
                f"• {m['name']} (TH{m.get('townhallLevel'):d}) — ⭐{a.get('stars', 0):d} "
                f"({fmt_pct(a.get('destructionPercentage'))})")
    else:
        lines.append("Tidak ada.")
    return "\n".join(lines)


def _summary_top(lines, title, players, key, render):
    ranked = sorted(players, key=lambda p: (*key(p), p.tag))[:3]
    lines.extend(["", title])
    if not ranked:
        lines.append("Tidak ada.")
    for rank, player in enumerate(ranked, start=1):
        lines.append(f"{rank}. {player.name} — {render(player)}")


def build_season_summary_message(league_name, label, rounds, players, *, clan_name=None):
    wins = losses = draws = 0
    for row in rounds:
        ours = (row["our_stars"], row["our_destruction"])
        opponent = (row["opp_stars"], row["opp_destruction"])
        if ours > opponent:
            wins += 1
        elif ours < opponent:
            losses += 1
        else:
            draws += 1
    stars = sum(r["our_stars"] for r in rounds)
    attacks = sum(r["our_attacks"] for r in rounds)
    lines = [
        f"📊 Rekap Musim CWL — {label}",
        f"🏆 {league_name} • {len(rounds)} ronde",
        f"Hasil: {wins} menang • {losses} kalah • {draws} seri",
        f"Total klan: {stars}⭐ • {attacks} attack",
    ]
    if clan_name:
        lines.insert(1, f"🛡️ {clan_name}")
    attacked = [p for p in players if p.attacks]
    _summary_top(lines, "⭐ Kontribusi bintang terbanyak", attacked,
                 lambda p: (-p.stars, -p.destruction_total),
                 lambda p: f"{p.stars}⭐ / {p.attacks} attack")
    _summary_top(lines, "💥 Destruction kumulatif tertinggi", attacked,
                 lambda p: (-p.destruction_total, -p.stars),
                 lambda p: f"{fmt_pct(p.destruction_total)} kumulatif • "
                           f"rata-rata {fmt_pct(p.destruction_total / p.attacks)}")
    _summary_top(lines, "🎯 Paling konsisten (3 bintang)",
                 (p for p in attacked if p.three_stars),
                 lambda p: (-p.three_stars, -p.stars),
                 lambda p: f"{p.three_stars} dari {p.attacks} attack")
    _summary_top(lines, "⚠️ Paling sering B0–B1", (p for p in attacked if p.low_stars),
                 lambda p: (-p.low_stars, -p.zero_stars),
                 lambda p: f"{p.low_stars} dari {p.attacks} attack "
                           f"({p.zero_stars}× B0, {p.one_star}× B1)")
    _summary_top(lines, "💤 Paling sering tidak attack", (p for p in players if p.missed),
                 lambda p: (-p.missed,),
                 lambda p: f"{p.missed} dari {p.rounds} ronde dimainkan")
    return "\n".join(lines)
