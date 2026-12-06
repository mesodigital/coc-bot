# COC-BOT — Monitor Clan War League (CP Clan)

Monitor CWL otomatis di server A5. Polling API CoC tiap 10 menit,
status tersimpan di Postgres (`cocbot`), notifikasi WhatsApp dikirim
langsung dari A5 via Evolution API — tanpa lewat server Muse.

## Notifikasi per round (7 round per musim)

1. **War mulai** — lawan (nama, tag, level), liga, round X/7, jumlah
   pemain, posisi klasemen saat itu, jam battle WIB, transfer pemain
   (keluar/masuk vs round sebelumnya; round 1 tidak ada transfer).
2. **H-2 jam sebelum war berakhir** — daftar peserta CWL yang belum
   attack (diambil dari daftar peserta war, bukan roster klan).
3. **War selesai** — skor (bintang, destruction %, serangan),
   menang/kalah/seri, yang tidak attack, dan yang attack 0–1 bintang.

## File

- `monitor.py` — loop utama + format pesan
- `coc.py` — client API CoC (via `https://cocproxy.royaleapi.dev/v1`)
- `notify.py` — kirim WA via Evolution API
- `db.py` — Postgres (`cocbot` di container `evolution_postgres`)
- `schema.sql` — tabel: seasons, rounds, round_members, war_results,
  notifications
- `.env` — kredensial (chmod 600): token CoC, Evo API, Postgres, tag klan
- `venv/` — virtualenv Python (psycopg2 + requests)
- `monitor.log` — log berputar (1 MB x 3)

## Menjalankan

```bash
# uji satu cycle tanpa kirim WA
venv/bin/python monitor.py --once --dry-run

# kirim satu pesan tes ke WA
venv/bin/python monitor.py --test-notify

# jalan terus (foreground)
/root/muse/coc-bot/venv/bin/python /root/muse/coc-bot/monitor.py
```

## Service (systemd)

```bash
cp coc-bot.service /etc/systemd/system/coc-bot.service
systemctl daemon-reload
systemctl enable --now coc-bot
systemctl status coc-bot
journalctl -u coc-bot -f
```

## Catatan

- Tiap notifikasi dicatat di tabel `notifications` (UNIQUE round+kind),
  jadi restart service tidak bikin kirim ganda.
- Kalau A5 sempat mati: begitu nyala, event yang kelewat tetap dikirim
  (dengan catatan terlambat); pengingat H-2 yang kelewat dilewati saja.
- Klasemen dihitung dari `war_results` (total bintang, tiebreak
  rata-rata destruction) dari round-round yang sudah selesai.
- Postgres hidup di Docker (`evolution_postgres`, Postgres 15). Monitor
  terhubung via IP bridge container; kalau IP berubah, `db.py` refresh
  otomatis lewat `docker inspect`.
- Token API CoC bermasalah (403) -> monitor kirim satu peringatan WA
  per jam sampai token diperbaiki.
