# COC-BOT 3.0 — Monitor CWL, Classic War, dan Raid Weekend

Satu service `coc-bot` bisa memantau beberapa klan. Pilih Classic War, CWL,
dan/atau Raid Weekend per klan, tentukan grup WhatsApp penerima, dan atur jadwal
pengingat masing-masing. Instalasi v1 bisa upgrade dengan `.env` dan unit
systemd yang sama; lihat [langkah migrasi](#upgrade-dari-v1-di-systemd).

Default polling aktif adalah 10 menit. Setiap klan CWL punya jadwal polling
sendiri: saat tidak aktif, bot hanya mengecek liga tiap 6 jam. Satu klan idle
tidak mengubah jadwal klan lain. Liga baru bisa terdeteksi hingga satu
interval idle setelah tersedia di API.

Ketiga monitor menyimpan status di Postgres (`cocbot`) dan mengirim notifikasi
WhatsApp via Evolution API di server A5, tanpa lewat server Muse.

## Raid Weekend

Uji empat pesan (mulai, H-18 jam, H-1 jam, selesai) dengan data simulasi:

```bash
python monitor.py --test-raid-notify --dry-run  # lihat pratinjau
python monitor.py --test-raid-notify           # kirim 4 pesan ke DM
```

Tes hanya memakai `WA_TARGET` pribadi dan konfigurasi Evolution dari `.env`
atau environment. Tidak memakai `GROUP_TARGET`, `whatsapp_groups`, API CoC,
atau database. Semua pesan tes ditandai **DATA SIMULASI**.

Setelah tes, aktifkan per klan di `clans.json` dengan `"raid_weekend": true`.
Atur `"raid_reminder_hours": [18, 1]` (default); `[]` hanya menonaktifkan
pengingat. Raid nonaktif jika `raid_weekend` tidak dicantumkan. Saat aktif,
notifikasi produksi menuju `whatsapp_groups` klan. Monitor otomatis membuat
skema roster pada startup atau dengan `--migrate-only`.

Bot memakai status serta waktu dari API CoC (ditampilkan dalam WIB), bukan
jadwal hardcoded. Pengingat membedakan anggota yang belum menyerang dari
peserta yang masih punya jatah serangan. Rekap memakai roster terakhir yang
berhasil diambil saat raid aktif, dan top 5 berdasarkan total Capital Gold.
Jika roster tidak tersedia, bot tidak menebak siapa yang absen. Rekap hanya
dijadwalkan dalam 48 jam setelah raid berakhir, setelah API memberi status
akhir; pengingat yang sudah lewat tidak ditumpuk.

## Notifikasi per round

1. **War mulai** — nama dan level kedua klan, liga, round, jumlah pemain,
   posisi klasemen, jam battle WIB, dan daftar transfer pemain dibanding
   round sebelumnya (jika roster sebelumnya tersedia).
2. **Pengingat sebelum war berakhir** — daftar peserta CWL yang belum attack,
   diambil dari roster war. Default H-2 jam; jadwalnya bisa lebih dari satu.
3. **War selesai** — skor (bintang, destruction %, serangan),
   menang/kalah/seri, yang tidak attack, dan yang attack 0–1 bintang.

## Rekap akhir musim CWL (opsional)

Rekap diantrekan sekali per musim dan klan ke tujuan yang sama dengan
notifikasi ronde. Syaratnya: grup CWL berstatus `ended`, semua hasil ronde
sudah diproses, dan statistik pemain lengkap. Keberhasilan pengiriman ke satu
grup tidak bergantung pada status pengiriman ke grup lain.

Rekap berisi hasil menang/kalah/seri (destruction jadi tiebreak jika bintang
sama), total bintang dan attack klan, serta maksimal tiga pemain per kategori:

| Statistik | Dasar perhitungan |
| --- | --- |
| Kontribusi bintang terbanyak | Jumlah bintang dari semua attack pemain, beserta jumlah attack. Ini bukan bintang yang tercatat di skor klan. |
| Destruction tertinggi | Jumlah persen destruction tiap attack, bisa melebihi 100%; rata-rata per attack juga ditampilkan. |
| Paling konsisten | Jumlah attack 3 bintang, dibanding total attack pemain. |
| Paling sering B0–B1 | Jumlah attack yang menghasilkan 0 atau 1 bintang, dengan rincian B0 dan B1. |
| Paling sering tidak attack | Ronde saat pemain masuk roster war tanpa attack. Ronde saat pemain tidak masuk roster tidak dihitung. |

Statistik digabung berdasarkan tag pemain agar pergantian nama tidak memecah
rekap. Klasemen final grup belum termasuk. Jika snapshot ronde lama belum ada,
bot mencoba mengambil ulang war untuk musim yang masih ditampilkan API.
Bila API tidak lagi menyediakan league group atau detail war, rekap tidak
bisa dikirim dari roster dan skor klan saja; rekap parsial sengaja tidak
dikirim.

## Struktur kode

| File | Tanggung jawab |
| --- | --- |
| `monitor.py` | Entry point bersama: argumen CLI, log, dan jadwal polling Classic War, CWL, dan Raid Weekend. |
| `app_config.py`, `cwl/config.py` | Baca `.env`, validasi konfigurasi per klan, dan pilih mode JSON atau legacy. |
| `reminders.py` | Tentukan jendela waktu tiap pengingat. |
| `cwl/cycle.py` | Proses ronde CWL per klan, simpan hasil, dan antrekan notifikasi. |
| `cwl/war.py` | Baca payload war, pilih sisi klan, dan konversi waktu ke WIB. |
| `cwl/messages.py` | Format teks WhatsApp. Ubah file ini untuk menyesuaikan isi pesan. |
| `cwl/notifications.py` | Terapkan rute dan riwayat lama CWL saat memasukkan pesan ke antrean. |
| `deliveries.py`, `deliveries.sql` | Antrean Postgres, riwayat per tujuan, dan retry WhatsApp. |
| `raid_weekend/` | Siklus Raid Weekend, format pesan, simulasi DM, dan penyimpanan roster. |
| `cwl/season_stats.py` | Ekstraksi statistik roster final dan agregasi per pemain. |
| `cwl/season_summary.py` | Simpan snapshot, lengkapi data ronde lama, dan proses rekap akhir musim. |
| `coc.py`, `db.py`, `notify.py` | Integrasi dengan API CoC, Postgres, dan Evolution API. |
| `schema.sql` | Tabel CWL, snapshot statistik, dan migrasi dari v1. |
| `tests/` | Tes regresi lokal tanpa koneksi ke layanan. |

## Konfigurasi

### Multi-clan (`clans.json`)

Salin `clans.example.json` menjadi `clans.json` di sebelah `monitor.py`. Jika
file disimpan di tempat lain, set `CLANS_CONFIG` ke path absolutnya. File JSON
menentukan rute dan jadwal; API key, token, dan database tetap di `.env` atau
environment service. `clans.json` diabaikan Git. Contoh satu entri di `clans`:

```json
{
  "tag": "#TAGKLAN1",
  "classic_war": true,
  "cwl": true,
  "whatsapp_groups": ["120000000000000001@g.us", "120000000000000002@g.us"],
  "classic_reminder_hours": [6, 3, 0.5],
  "cwl_reminder_hours": [8, 4, 2, 1, 0.5],
  "cwl_summary_enabled": false,
  "raid_weekend": false,
  "raid_reminder_hours": [18, 1]
}
```

- `classic_war` dan `cwl` menentukan jenis war yang dipantau untuk klan itu.
  Grup yang sama boleh dipakai beberapa klan. `whatsapp_groups: []` berarti
  monitor dan arsip saja, **tanpa** fallback ke tujuan lama.
- Angka pengingat adalah **jam sebelum war berakhir**, bukan interval sejak
  pesan terakhir. Contoh CWL di atas mengirim maksimal lima pengingat, di
  H-8, H-4, H-2, H-1, dan H-30 menit, selama battle masih berjalan. Gunakan
  titik desimal di JSON: `0.5` = 30 menit. `[]` menonaktifkan pengingat saja;
  pesan fase lain tetap aktif. Bila dihilangkan, Classic War memakai H-3 dan
  CWL memakai `REMINDER_HOURS_BEFORE_END` (default H-2).
- Bot mengecek pada polling pertama di tiap jendela. Jika beberapa waktu
  terlewat, hanya jendela terbaru yang berlaku; pengingat lama tidak dirapel.
  Offset sebelum battle dimulai diabaikan. Gunakan `POLL_SECONDS` lebih pendek
  daripada jarak antar-pengingat dan daripada offset terakhir agar setiap
  jendela sempat terpantau. Default `POLL_SECONDS=600` (10 menit).
- `cwl_summary_enabled` default `false`, diatur per klan. Aktifkan sebelum
  ronde pertama jika tidak ingin bergantung pada backfill statistik.
- `CWL_IDLE_POLL_SECONDS` default `21600` (6 jam) dan tidak boleh efektif lebih
  pendek dari interval aktif. Di mode JSON, `WA_TARGET` pribadi dipakai untuk
  peringatan token dan simulasi `--test-raid-notify`, bukan pesan raid produksi.
  `GROUP_TARGET` tidak dipakai di mode ini.

Jalankan `monitor.py --check-config` sebelum restart. Perubahan konfigurasi
baru dibaca saat restart service. Jadwal yang sudah diantrekan tetap mengikuti
masa berlaku aslinya.

### Kompatibilitas `.env` v1

Jika `clans.json` tidak ada dan `CLANS_CONFIG` tidak disetel, service memakai
`CLAN_TAG` untuk CWL, `CLASSIC_CLAN_TAGS` (atau `CLAN_TAG`) untuk Classic War,
dan `GROUP_TARGET` → `WA_TARGET` untuk keduanya. Jadwal tetap H-3 untuk
Classic War dan satu offset `REMINDER_HOURS_BEFORE_END` untuk CWL. Opsi rekap
lama `CWL_SUMMARY_ENABLED=1` tetap berlaku. Lihat `.env.example` untuk semua
aturan koneksi. Di Linux, lindungi `.env` dengan `chmod 600 .env`.

## Pengujian lokal tanpa menyentuh production

Tes tidak perlu `.env` atau koneksi production. API CoC dan WhatsApp dimock.
Tes integrasi SQL opsional memakai PGlite lokal: set `CLASSIC_WAR_TEST_PGLITE`
ke path absolut `@electric-sql/pglite/dist/index.js` dengan Node tersedia untuk
menguji migrasi CWL, arsip Classic War, roster Raid Weekend, dan antrean
WhatsApp. Di Windows,
pasang `tzdata` agar `zoneinfo` dapat membaca `Asia/Jakarta`.

```powershell
python -m venv venv
.\venv\Scripts\python.exe -m pip install requests psycopg2-binary tzdata
.\venv\Scripts\python.exe -m unittest discover -s tests -v
```

Di Linux dengan virtualenv yang sudah tersedia:

```bash
venv/bin/python -m unittest discover -s tests -v
```

## Menjalankan di Linux

```bash
# validasi klan, tujuan, dan jadwal tanpa menghubungi layanan apa pun
venv/bin/python monitor.py --check-config

# baca API CoC dan preview pesan, tanpa Postgres atau WhatsApp
venv/bin/python monitor.py --once --dry-run

# kirim satu pesan tes sungguhan ke grup yang terdaftar (ganti dengan JID asli)
venv/bin/python monitor.py --test-notify --target 120000000000000001@g.us

# jalan terus (foreground)
/root/muse/coc-bot/venv/bin/python /root/muse/coc-bot/monitor.py
```

`--dry-run` tetap membaca API CoC, tetapi tidak menyentuh Postgres dan tidak
mengirim WA, termasuk peringatan token. Preview CWL menampilkan ronde terbaru
yang dapat dipratinjau, tanpa klasemen dan transfer dari arsip atau rekap
musim. Di mode legacy, `--test-notify` tanpa `--target` masih memakai tujuan
lama. Padukan dengan `--dry-run` untuk memeriksa tujuan tanpa mengirim.

## Deploy v3.0 dari v2 di systemd

Tidak perlu mengubah `ExecStart`, membuat database baru, atau mengganti token.
Jika masih di v1, ikuti [langkah migrasi v1](#upgrade-dari-v1-di-systemd) dulu.

1. Catat revisi v2 dan backup `clans.json` serta PostgreSQL. Siapkan kode v3.0
   beserta folder `raid_weekend/`; jangan timpa `.env` atau `clans.json` produksi
   dengan file contoh. Jalankan tes sebelum cutover.
2. Untuk rollout bertahap, edit **entri klan yang sudah ada** di `clans.json`
   produksi: tambahkan `"raid_weekend": true` dan `"raid_reminder_hours": [18, 1]`
   pada satu klan dulu. Verifikasi `whatsapp_groups` klan tersebut; daftar itu
   juga dipakai Classic War dan CWL. Jangan menggantinya dengan `WA_TARGET`.
   Idealnya aktifkan sebelum raid berikutnya dimulai, di luar jendela rekap
   raid sebelumnya (48 jam setelah selesai), agar pesan pertama bukan rekap
   weekend lama tanpa roster tersimpan.
3. Dari direktori service, gunakan interpreter, user, dan environment yang sama
   dengan unit systemd. Jalankan `venv/bin/python monitor.py --check-config` dan
   pastikan hanya klan yang dipilih menampilkan baris `Raid Weekend`. Cek
   target grup dan pengingat H-18/H-1. Jika perlu, jalankan
   `venv/bin/python monitor.py --once --dry-run` untuk melihat data CoC tanpa
   mengirim pesan atau membuka Postgres. Preview raid muncul hanya jika ada
   pesan yang berlaku saat itu.
4. Hentikan service dengan `systemctl stop coc-bot`, lalu jalankan
   `venv/bin/python monitor.py --migrate-only`. Migrasi raid menambah tabel
   `raid_rosters` dan aman dijalankan ulang. Jangan start sampai perintah ini
   berhasil. Setelah itu jalankan `systemctl start coc-bot`; cek
   `systemctl status coc-bot` dan `journalctl -u coc-bot -n 50 --no-pager`.
5. Pantau pesan raid pertama di grup yang dipilih dan cek error polling atau
   pengiriman di log. Setelah rute itu terverifikasi, baru aktifkan klan lain.
   Jangan jalankan dua instance dengan rute yang sama.

**Rollback cepat:** ubah `raid_weekend` menjadi `false` pada klan yang terdampak,
validasi konfigurasi, lalu restart. Classic War dan CWL tetap aktif sesuai
konfigurasi. Jika harus kembali ke kode v2, hentikan v3, pulihkan kode dan
`clans.json` pra-v3 (v2 tidak mengenali key raid), lalu start v2. Tidak perlu
menghapus tabel tambahan. Retry raid tertahan selama fitur nonaktif; saat
diaktifkan kembali, pesan yang masih belum kedaluwarsa bisa dilanjutkan.

## Upgrade dari v1 di systemd

Tidak perlu membuat database baru, mengubah `ExecStart`, atau memindahkan
kredensial. Untuk upgrade pertama, **jangan buat `clans.json` dulu**. Pertahankan
`.env` lama (termasuk offset CWL untuk mencegah replay atas pengingat v1).

1. Catat commit v1 (`git rev-parse HEAD`). Siapkan kode v2 dan jalankan tes
   sebelum jadwal cutover. Jangan jalankan entry point v2 normal pada database
   production selagi service v1 aktif.
2. Hentikan `coc-bot` (`systemctl stop coc-bot`) dan unit Classic War terpisah
   jika ada. Ambil dan verifikasi backup PostgreSQL lengkap (mis. dump format
   custom dari `pg_dump -Fc` pada database `cocbot`). Simpan juga `.env` dan
   unit service lama secara terpisah.
3. Dari direktori service, gunakan kredensial dan environment yang sama dengan
   service. Jalankan `venv/bin/python monitor.py --check-config`, lalu
   `venv/bin/python monitor.py --migrate-only`. Perintah kedua hanya menjalankan
   skema, tanpa polling atau pengiriman. Role yang dipakai harus bisa mengubah
   tabel CWL lama dan membuat objek baru; minta admin menerapkannya dengan role
   pemilik yang sesuai jika perlu. Jangan start sampai migrasi berhasil.
4. Jalankan `systemctl start coc-bot`, lalu periksa `systemctl status coc-bot`
   dan `journalctl -u coc-bot -n 50 --no-pager`. Pastikan klan dan tujuan lama
   sesuai. Mulai mode JSON dengan klan dan grup yang sama, validasi dengan
   `--check-config`, lalu restart. Tambahkan klan, grup, atau jadwal lain
   setelah rute pertama terverifikasi.

Migrasi CWL berjalan dalam satu transaksi dan bisa diulang. ID ronde, roster,
snapshot pemain, dan riwayat notifikasi lama dipertahankan. Riwayat v1 tetap
mencegah kirim ulang event yang sudah tercatat. Jika kepemilikan historis CWL
tidak bisa disimpulkan dari ronde lama, data tersebut tetap disimpan, tetapi
tidak ikut klasemen klan mana pun. Mode JSON juga tidak mengirim hasil ronde
CWL yang sudah berakhir sebelum klan baru terdeteksi pada musim itu.

**Rollback:** bila yang bermasalah hanya konfigurasi baru, kembali ke mode
legacy di v2 (singkirkan `clans.json` dan hapus `CLANS_CONFIG`), lalu restart.
Setelah migrasi database berhasil, jangan hanya checkout kode v1: skemanya
sudah berubah. Jika benar-benar perlu kembali ke v1, hentikan v2, pulihkan
backup pra-upgrade, dan kembalikan kode serta konfigurasi v1. Perubahan dan
status kirim setelah backup tidak ikut terpulihkan; rekonsiliasi sebelum
menyalakan kembali pengiriman.

## Jika pindah ke server Linux baru

1. Clone repo dan buat virtualenv baru dengan Python 3.9+:
   `python3 -m venv venv`, lalu `venv/bin/python -m pip install requests psycopg2-binary`.
   Pastikan data zona waktu sistem untuk `Asia/Jakarta` tersedia.
2. Salin `.env`, `clans.json` jika dipakai, dan unit service secara terpisah
   dari Git. Atur izin `.env` ke `600`, sesuaikan path Python dan `monitor.py` di `ExecStart`,
   serta periksa konfigurasi Postgres dan Evolution API di server tujuan.
3. Jalankan tes lokal terlebih dahulu. Jika database juga dipindahkan, hentikan
   service lama sebelum dump final, lalu restore database `cocbot` secara utuh
   di server tujuan. Sertakan tabel `notification_events` dan
   `notification_deliveries`, serta tabel arsip dan riwayat v1, agar pengiriman
   yang sukses tidak diulang dan pesan yang masih tertunda bisa dilanjutkan.
   Jika tetap memakai database lama, cukup arahkan konfigurasi ke database
   tersebut; tidak perlu dump/restore.
4. Pastikan service lama sudah berhenti sebelum menyalakan service baru,
   kemudian periksa status dan log. Tidak perlu menyalin `venv/`, log lama,
   atau `__pycache__/`.

## Catatan operasional

- Keberhasilan kirim dicatat per event dan per tujuan. Hanya tujuan yang
  gagal yang dicoba lagi. Jika proses berhenti setelah Evolution menerima
  pesan tetapi sebelum Postgres mencatat sukses, pesan masih bisa terkirim
  ulang. Jalankan hanya satu instance monitor untuk rute yang sama.
- Tujuan ditetapkan saat event masuk antrean. Grup baru tidak menerima arsip
  lama. Grup yang dihapus tidak dikirimi retry selama tidak ada di rute aktif.
- Pesan yang diantrekan lebih dari 15 menit setelah pemicunya diberi catatan
  keterlambatan. Pengingat kedaluwarsa saat jendela berikutnya dimulai atau war
  berakhir. Hasil yang sudah diantrekan bisa diulang walau API CoC tak lagi
  menampilkan war tersebut.
- Klasemen dihitung dari `war_results` dalam cakupan klan yang dipantau:
  total bintang, dengan rata-rata destruction sebagai tiebreak.
- Postgres production berjalan di Docker (`evolution_postgres`, Postgres 15).
  Jika `PG_HOST` kosong, `db.py` mencari IP container lewat `docker inspect`.
- Monitor menulis `monitor.log` (rotasi 1 MB, 3 cadangan). Jika token CoC
  ditolak, monitor mencoba mengirim peringatan WA dengan jeda satu jam
  antara peringatan yang sukses.

## Monitor Classic War

Monitor ini memakai endpoint `/clans/{clanTag}/currentwar`, bukan endpoint
league group CWL. Notifikasi WhatsApp dikirim berdasarkan fase war saat polling:

| Notifikasi | Isi |
| --- | --- |
| Persiapan dimulai | Level, win streak, serta rekor menang/seri/kalah kedua klan sejauh tersedia di API, plus jadwal battle dalam WIB. |
| Battle dimulai | Jadwal battle dalam WIB dan jatah attack per pemain. |
| Pengingat (default H-3) | Skor sementara, estimasi peluang menang, batas waktu dalam WIB, dan sisa jatah attack tiap peserta. |
| War selesai | Skor final dan hasil menang/kalah/seri. Destruction menjadi penentu jika bintang sama. Sorotan tim: Sipaling Gosonk (B0–B1), Sipaling Gercep (durasi attack terpendek), Sipaling Pikun (sisa jatah), dan Teguh (base diserang minimal dua kali, tetapi tidak rata). |

Peluang menang adalah **estimasi**, bukan angka resmi CoC. Simulasi memakai
hasil attack yang sudah masuk, mencoba serangan pada base yang belum rata, dan
mengasumsikan kedua klan memakai seluruh sisa jatah. Jika lawan tak bisa
menyamai skor kita, peluang menang adalah 100%. Jika lawan masih bisa menyamai
skor tetapi tidak bisa melewatinya, pengingat menampilkan 100% tidak kalah
(menang atau seri). Estimasi tidak ditampilkan jika data serangan tidak cukup
atau tidak cocok dengan skor resmi di API.

Bot hanya memilih fase atau jendela pengingat yang sedang berlaku. Jika
pertama kali melihat battle pada jendela pengingat, bot tidak mengirim pesan
battle dimulai. Hasil hanya bisa dimasukkan ke antrean selama masih tersedia
di endpoint `currentwar`.

### Konfigurasi dan cara menjalankan

Pastikan war log setiap klan disetel publik. Mode standalone membaca rute dan
pengingat Classic War dari konfigurasi yang sama dengan service gabungan.
Dari root repo di Linux:

```bash
# Lihat pesan fase saat ini dari API, tanpa mengakses Postgres atau mengirim WA
venv/bin/python -m classic_war --once --dry-run

# Lihat empat contoh offline, tanpa data war asli, WA, atau Postgres
venv/bin/python -m classic_war.demo

# Kirim empat pesan dummy ke nomor pribadi WA_TARGET saja (tidak pernah ke grup)
venv/bin/python -m classic_war.demo --send

# Alternatif standalone: jangan jalankan jika service gabungan sudah aktif
venv/bin/python -m classic_war
```

Di Windows, gunakan `.\venv\Scripts\python.exe` sebagai pengganti `venv/bin/python`.
Preview `--dry-run` tetap membaca API CoC dan menampilkan pesan terlepas dari
riwayat kirim. Untuk pemakaian rutin, jalankan `monitor.py` lewat unit
`coc-bot` yang sama. Log kedua monitor masuk ke `monitor.log`. Mode standalone
`python -m classic_war` tetap tersedia dan menulis ke `classic-war.log`.

### Struktur folder Classic War

| File | Tanggung jawab |
| --- | --- |
| `classic_war/__main__.py` | Entry point, argumen CLI, dan loop per klan. |
| `classic_war/config.py` | Daftar tag klan dan interval polling. |
| `classic_war/cycle.py` | Pemicu notifikasi, antrean, dan mode preview. |
| `classic_war/war.py` | Membaca payload Classic War dan menentukan identitas war. |
| `classic_war/messages.py` | Edit file ini untuk menyesuaikan teks empat notifikasi. |
| `classic_war/forecast.py`, `classic_war/recap.py` | Simulasi peluang menang dan hitungan sorotan pemain. |
| `classic_war/storage.py`, `classic_war/schema.sql` | Arsip war dan riwayat Classic War v1. |
| `classic_war/demo.py` | Empat contoh pesan dari data simulasi. |

### Arsip dan analisis Classic War

Setiap polling normal menyimpan payload `currentwar` lengkap dari kedua sisi
ke `classic_war_snapshots` sebagai JSONB, termasuk roster, serangan, durasi,
destruction, dan data defense sejauh tersedia dari API. Snapshot yang identik
tidak dibuat ulang; waktu observasi terakhir diperbarui. `classic_wars`
menyimpan identitas dan jadwal war, sedangkan `classic_war_clan_profiles`
menyimpan profil yang berhasil diambil untuk pesan persiapan.

Arsip tidak bergantung pada pesan terkirim atau tidak. Data mulai terkumpul
setelah monitor versi ini berjalan; war yang sudah tak tersedia di API tidak
bisa diisi ulang dari riwayat pesan. `--dry-run` dan pesan dummy tidak mengisi
arsip.

View `classic_war_player_results` berisi satu baris per peserta klan yang
dipantau per war final, termasuk peserta yang tidak attack. `stars` adalah
jumlah bintang dari semua attack pemain, bukan selisih bintang pada skor klan.
Contoh menghitung kontribusi dan pemakaian jatah attack tahun 2027 (WIB):

```sql
SELECT player_tag,
       COUNT(*) AS war_diikuti,
       SUM(stars) AS bintang,
       SUM(attacks_used) AS attack_dipakai,
       ROUND(100.0 * SUM(attacks_used) / NULLIF(SUM(attacks_per_member), 0), 1) AS persen_jatah_dipakai,
       ROUND(SUM(stars)::NUMERIC / NULLIF(SUM(attacks_used), 0), 2) AS bintang_per_attack
FROM classic_war_player_results
WHERE end_time >= TIMESTAMPTZ '2027-01-01 00:00:00+07'
  AND end_time <  TIMESTAMPTZ '2028-01-01 00:00:00+07'
GROUP BY player_tag
ORDER BY bintang DESC, player_tag;
```

Startup normal menerapkan `classic_war/schema.sql` secara otomatis. User
Postgres service harus bisa membuat objek dan memiliki view tersebut agar
bisa menerapkan skema saat restart; jika tidak, mintalah admin menerapkan
skema dengan role service. Saat migrasi database, sertakan tabel arsip,
`classic_war_notifications` untuk riwayat v1, serta antrean bersama v2.
