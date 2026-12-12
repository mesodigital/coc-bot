"""Template pesan WhatsApp Classic War."""
from cwl.messages import fmt_time
from reminders import reminder_label

from .forecast import forecast_outcome
from .recap import fastest_hits, low_star_hits, resilient_defenses, unused_attacks


def _matchup(war):
    return f"{war.clan['name']} vs {war.opponent['name']}"


def _profile_lines(side, profiles):
    profile = profiles.get(side["tag"], {})
    level = side.get("clanLevel") or profile.get("clanLevel")
    streak = profile.get("warWinStreak")
    streak_label = f"{streak}×" if streak is not None else "belum tersedia"
    record = [f"{profile[key]} {label}" for key, label in (
        ("warWins", "menang"), ("warTies", "seri"), ("warLosses", "kalah"),
    ) if profile.get(key) is not None]
    return [
        f"🏰 {side['name']} (Lv {level if level is not None else '—'})",
        f"🔥 Win streak: {streak_label}",
        "📊 Rekor war: " + (" • ".join(record) or "belum tersedia"),
    ]


def build_preparation_message(war, profiles=None):
    profiles = profiles or {}
    return "\n".join([
        "🛡️ Persiapan Classic War Dimulai!",
        f"Matchup kali ini: {_matchup(war)} ({war.team_size} vs {war.team_size})",
        "",
        *_profile_lines(war.clan, profiles),
        "",
        *_profile_lines(war.opponent, profiles),
        "",
        f"⚔️ Battle dimulai: {fmt_time(war.starts_at)}",
        "Yuk, isi CC dan cek base lawan sebelum battle dibuka.",
    ])


def build_start_message(war):
    return "\n".join([
        "⚔️ Classic War Dimulai",
        _matchup(war),
        f"👥 {war.team_size} vs {war.team_size} • {war.attacks_per_member} attack per pemain",
        f"🕐 Battle: {fmt_time(war.starts_at)} – {fmt_time(war.ends_at)}",
    ])


def _unused_lines(war):
    return [f"• {name} — sisa {remaining} attack" for name, remaining in unused_attacks(war)]


def build_reminder_message(war, *, reminder_seconds=10800):
    max_attacks = war.team_size * war.attacks_per_member
    lines = [
        f"⏰ Pengingat {reminder_label(reminder_seconds)} — Classic War",
        "Waktu tinggal sedikit, nih. Ini posisi kita sekarang:",
        _score_line(war.clan, max_attacks),
        _score_line(war.opponent, max_attacks),
        "",
    ]
    forecast = forecast_outcome(war)
    clan_name = war.clan['name']
    if forecast is None:
        lines.append("🔮 Peluang menang belum bisa dihitung dari data serangan yang tersedia.")
    elif forecast.guarantee == "win":
        lines += [f"✅ Peluang menang {clan_name}: 100%",
                  "Lawan tidak bisa menyamai skor kita meski memakai semua sisa jatah."]
    elif forecast.guarantee == "draw":
        lines.append("🤝 Hasil terkunci: seri. Kedua klan tidak bisa menambah skor.")
    elif forecast.guarantee == "win_or_draw":
        lines += [f"🛡️ Peluang tidak kalah {clan_name}: 100%",
                  "Lawan paling jauh bisa menyamai skor kita dan memaksa seri."]
    elif forecast.guarantee == "no_win":
        lines += [f"🔮 Peluang menang {clan_name}: 0%",
                  "Kita tidak bisa melewati skor lawan meski memakai semua sisa jatah."]
    else:
        lines += [f"🔮 Perkiraan peluang menang {clan_name}: {forecast.win_percent}%",
                  "Simulasi dari serangan sejauh ini, kalau kedua klan memakai semua sisa jatah."]
    lines += ["", f"🕐 War berakhir: {fmt_time(war.ends_at)}"]
    remaining = _unused_lines(war)
    roster_complete = len(war.clan.get("members") or []) == war.team_size
    if remaining:
        lines += ["", f"Masih punya jatah ({len(remaining)} orang). Yuk, pakai sebelum war tutup!",
                  *remaining]
    elif roster_complete:
        lines.append("Mantap, semua jatah attack sudah terpakai!")
    if not roster_complete:
        lines.append("Daftar peserta war dari API belum lengkap.")
    return "\n".join(lines)


def _score(side):
    return side["stars"], side["destructionPercentage"]


def _score_line(side, max_attacks):
    stars = f"{side['stars']}⭐" if side.get("stars") is not None else "—⭐"
    destruction = side.get("destructionPercentage")
    percentage = (f"{destruction:.2f}%".replace(".", ",") if destruction is not None else "—")
    return f"{side['name']}: {stars} ({percentage}) • {side.get('attacks', '—')}/{max_attacks} attack"


def _gosonk_lines(members):
    lines = []
    for name, zero, one in low_star_hits(members):
        hits = [f"{count}× B{stars}" for stars, count in enumerate((zero, one)) if count]
        lines.append(f"• {name} — {' + '.join(hits)}")
    return lines


def _duration_label(total_seconds):
    mins, seconds = divmod(total_seconds, 60)
    return f"{mins} mnt {seconds:02d} dtk" if mins else f"{seconds} dtk"


def build_result_message(war):
    ours, theirs = _score(war.clan), _score(war.opponent)
    if ours > theirs:
        result = "MENANG! GG, tim! ✅"
    elif ours < theirs:
        result = "KALAH. Kita balas di war berikutnya! ❌"
    else:
        result = "SERI! Ketat sampai akhir. 🤝"
    max_attacks = war.team_size * war.attacks_per_member
    members = war.clan.get("members") or []
    gosonk = _gosonk_lines(members)
    gercep = [f"• {name} — {_duration_label(seconds)}" for name, seconds in fastest_hits(members)]
    pikun = _unused_lines(war)
    teguh = [f"• {name} — diserang {count}×, hit terbaik lawan B{stars} ({damage}%)"
             for name, count, stars, damage in resilient_defenses(war)]
    lines = [
        "🏆 Classic War Selesai",
        _score_line(war.clan, max_attacks),
        _score_line(war.opponent, max_attacks),
        f"Hasil {war.clan['name']}: {result}",
        "",
        "🔥 Sipaling Gosonk — kena B0–B1",
        *(gosonk or ["Tidak ada B0–B1 yang tercatat."]),
        "",
        "⚡ Sipaling Gercep — durasi attack tercepat",
        *(gercep or ["Belum ada data durasi attack."]),
        "",
        "🧠 Sipaling Pikun — jatah attack masih tersisa",
        *(pikun or ["Semua jatah terpakai!" if len(members) == war.team_size
                     else "Daftar peserta war dari API belum lengkap."]),
    ]
    if teguh:
        lines += ["", "🛡️ Teguh (Tegar dan tangguh)", *teguh]
    return "\n".join(lines)
