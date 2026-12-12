"""WhatsApp message builders shared by the monitor and the private test."""
from reminders import reminder_label


def _header(title, clan):
    return [f'*{title}*', f'🛡️ Klan: {clan}']


def _time(when):
    return when.strftime('%d/%m/%Y %H:%M WIB')


def started(clan, start, end):
    return '\n'.join([*_header('🎉🏰 Raid Weekend Dimulai!', clan), '',
                      f'🗓️ Mulai: {_time(start)}', f'🏁 Selesai: {_time(end)}', '',
                      '⚔️ Pasukan siap? Yuk, serbu Clan Capital dan kumpulkan Capital Gold! 🪙'])


def _count(value):
    return f'{value:,}'.replace(',', '.')


def _ordered_roster(roster):
    return sorted(roster.items(), key=lambda item: (item[1].casefold(), item[0]))


def _section(lines, title, entries, *, empty='Tidak ada.'):
    lines.extend(('', f'*{title}*'))
    if entries:
        lines.extend(f'• {entry}' for entry in entries)
    else:
        lines.append(empty)


def reminder(clan, end, seconds, members, roster):
    urgent = seconds <= 3600
    icon = '🚨' if urgent else '⏳'
    lines = [*_header(f'{icon} Raid Weekend {reminder_label(seconds)}', clan),
             f'🏁 Selesai: {_time(end)}']
    no_attacks = []
    if roster is not None:
        for tag, name in _ordered_roster(roster):
            member = members.get(tag)
            if member is None or member['attacks'] == 0:
                suffix = f" — sisa {member['attackLimit']} attack dasar" if member else ''
                no_attacks.append(name + suffix)
    _section(lines, '🎯 Belum attack', no_attacks,
             empty='ℹ️ Daftar anggota tidak tersedia.' if roster is None
             else '✅ Semua anggota sudah attack!')

    partial = []
    for member in sorted(members.values(), key=lambda m: (m['name'].casefold(), m['tag'])):
        used = member['attacks']
        left = member['attackLimit'] + member['bonusAttackLimit'] - used
        if used > 0 and left > 0:
            partial.append(f"{member['name']} — sisa {left} attack")
    _section(lines, '⚔️ Sudah attack, masih ada sisa', partial,
             empty='✅ Tidak ada peserta dengan sisa attack.')
    if no_attacks or partial or roster is None:
        action = ('🔥 Kesempatan terakhir! Pakai sisa attack sebelum raid ditutup.' if urgent
                  else '💪 Masih ada waktu! Ayo cek jatah attack dan lanjutkan raid.')
    else:
        action = '🙌 Mantap, tim! Semua jatah attack sudah dipakai.'
    lines.extend(('', action))
    return '\n'.join(lines)


def ended(clan, end, members, roster):
    lines = [*_header('🏁 Raid Weekend Selesai!', clan), f'🕒 Selesai: {_time(end)}']
    no_attacks = [name for tag, name in _ordered_roster(roster or {})
                  if tag not in members or members[tag]['attacks'] == 0]
    _section(lines, '📋 Tidak attack sama sekali', no_attacks,
             empty='ℹ️ Roster saat raid aktif tidak tersedia.' if roster is None
             else '✅ Semua anggota ikut menyerang!')
    top = sorted((m for m in members.values() if m['attacks'] > 0),
                 key=lambda m: (-m['capitalResourcesLooted'], m['tag']))[:5]
    lines.extend(('', '*🏆 Top 5 — Total Capital Gold*'))
    podium = ('🥇', '🥈', '🥉', '⭐', '⭐')
    lines.extend(f"{icon} {i}. {m['name']} — {_count(m['capitalResourcesLooted'])} Capital Gold "
                 f"({m['attacks']} attack)" for i, (icon, m) in enumerate(zip(podium, top), 1))
    if top:
        lines.extend(('', '🎉 GG, tim! Sampai jumpa di Raid Weekend berikutnya.'))
    else:
        lines.append('ℹ️ Tidak ada pemain yang attack.')
    return '\n'.join(lines)
