# COC-BOT — Monitor CWL dan Classic War

`monitor.py` menjalankan CWL dan [Classic War](#monitor-classic-war) dalam
satu service `coc-bot`. Classic War dicek tiap 10 menit secara default. CWL
menggunakan interval yang sama saat ada liga atau hasil/rekap masih diproses;
saat tidak aktif, bot hanya mengecek liga tiap 6 jam. Jadwalnya mengikuti
status dari API CoC, bukan tanggal tetap. Liga baru bisa terdeteksi hingga
satu interval idle setelah tersedia di API.

Kedua monitor menyimpan status di Postgres (`cocbot`) dan mengirim notifikasi
WhatsApp via Evolution API di server A5, tanpa lewat server Muse.

## Notifikasi per round

1. **War mulai** — nama dan level kedua klan, liga, round, jumlah pemain,
   posisi klasemen, jam battle WIB, dan daftar transfer pemain dibanding
   round sebelumnya (jika roster sebelumnya tersedia).
2. **H-2 jam sebelum war berakhir** — daftar peserta CWL yang belum attack
   (diambil dari daftar peserta war, bukan roster klan).
3. **War selesai** — skor (bintang, destruction %, serangan),
   menang/kalah/seri, yang tidak attack, dan yang attack 0–1 bintang.

## Rekap akhir musim CWL (opsional)

Rekap dikirim sekali per musim dan tag klan, setelah API menandai grup CWL
`ended`, semua ronde klan punya hasil yang sudah tercatat terkirim, dan
statistik pemain tiap ronde lengkap. Bot memeriksa kondisi ini saat polling,
bukan berdasarkan tanggal atau nomor ronde tetap. Tujuannya mengikuti aturan
normal: `GROUP_TARGET` jika terisi, atau `WA_TARGET` sebagai fallback. Rekap
tercatat setelah Evolution API menerima pesan. Jika proses berhenti tepat
antara penerimaan pesan dan pencatatan ke database, rekap bisa terkirim ulang.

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
| `monitor.py` | Entry point bersama: argumen CLI, log, dan jadwal polling Classic War dan CWL. |
| `cwl/config.py` | Baca `.env` dan konfigurasi polling. |
| `cwl/cycle.py` | Pilih round aktif, simpan data war, dan tentukan kapan notifikasi dipicu. |
| `cwl/war.py` | Baca payload war, pilih sisi klan, dan konversi waktu ke WIB. |
| `cwl/messages.py` | Format teks WhatsApp. Ubah file ini untuk menyesuaikan isi pesan. |
| `cwl/notifications.py` | Kirim notifikasi CWL, tambahkan catatan keterlambatan, dan catat pengiriman. |
| `cwl/season_stats.py` | Ekstraksi statistik roster final dan agregasi per pemain. |
| `cwl/season_summary.py` | Simpan snapshot, lengkapi data ronde lama, dan proses rekap akhir musim. |
| `coc.py`, `db.py`, `notify.py` | Integrasi dengan API CoC, Postgres, dan Evolution API. |
| `schema.sql` | Tabel data CWL, snapshot statistik per ronde, dan riwayat pengiriman. |
| `tests/` | Tes regresi lokal tanpa koneksi ke layanan. |

## Konfigurasi

`.env.example` mendokumentasikan variabel yang tersedia. Untuk instalasi baru,
isi `.env` dengan konfigurasi environment tersebut. Di Linux, gunakan izin
`chmod 600 .env`. Variabel yang sudah ada di environment didahulukan.

- `CLAN_TAG`: tag klan yang dipantau.
- `POLL_SECONDS`: interval Classic War dan CWL aktif, default `600` detik.
- `CWL_IDLE_POLL_SECONDS`: interval cek CWL saat tidak aktif, default `21600`
  detik (6 jam). Interval efektif tidak boleh lebih pendek dari `POLL_SECONDS`.
- `REMINDER_HOURS_BEFORE_END`: jarak waktu pengingat dari akhir war, default `2` jam.
- `GROUP_TARGET`: tujuan utama; jika kosong, pengiriman memakai `WA_TARGET`.
- `CWL_SUMMARY_ENABLED`: default mati. Tambahkan `CWL_SUMMARY_ENABLED=1` di `.env`
  atau environment service untuk mulai menyimpan statistik pemain dan mengirim
  rekap. Disarankan aktif sebelum ronde pertama agar tidak bergantung pada backfill.
  Mengubah nilai ini memerlukan restart service.

## Pengujian lokal tanpa menyentuh production

Tes memakai mock untuk database, API CoC, dan pengiriman WhatsApp. Tidak perlu
`.env`. Di Windows, pasang `tzdata` agar `zoneinfo` dapat membaca `Asia/Jakarta`.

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
# satu cycle untuk Classic War dan CWL, tanpa kirim notifikasi war
venv/bin/python monitor.py --once --dry-run

# kirim satu pesan tes sungguhan ke tujuan WhatsApp yang dikonfigurasi
venv/bin/python monitor.py --test-notify

# jalan terus (foreground)
/root/muse/coc-bot/venv/bin/python /root/muse/coc-bot/monitor.py
```

`--dry-run` bukan simulasi offline: kedua monitor tetap membaca API. CWL
menginisialisasi skema dan menyimpan status ke Postgres; Classic War tidak
mengakses Postgres. Opsi ini menahan notifikasi war, bukan peringatan token
CWL maupun perintah `--test-notify`. Jika rekap aktif dan memenuhi syarat,
`--dry-run` mencetak rekap tanpa mengirim atau menandainya sebagai terkirim.
Untuk validasi tanpa efek samping, gunakan tes di `tests/`.

## Deploy ke service yang sudah berjalan (systemd)

Untuk update di server yang sama, pertahankan `monitor.py`, `.env`, `venv/`,
unit systemd, dan database yang sudah ada. Startup menerapkan `schema.sql`
dan `classic_war/schema.sql` secara idempoten. Tidak perlu menjalankan SQL
manual jika user Postgres yang dipakai service memiliki izin membuat tabel
di skema aktif. Jika tidak, minta admin database menerapkan kedua skema dan
memberi akses baca/tulis ke tabel baru sebelum restart.

Jika sebelumnya ada unit Classic War terpisah, hentikan dan nonaktifkan unit
itu sebelum restart `coc-bot` agar kedua proses tidak mengirim pesan yang sama.
Tidak perlu mengubah `ExecStart` selama unit `coc-bot` menjalankan `monitor.py`.

Deploy pertama kali dengan `CWL_SUMMARY_ENABLED` kosong atau `0` agar tidak ada
pengiriman rekap baru. Dari checkout server, catat commit aktif untuk rollback,
lalu tarik perubahan dan jalankan tes lokal sebelum restart:

```bash
git rev-parse HEAD
git pull --ff-only && venv/bin/python -m unittest discover -s tests -v && systemctl restart coc-bot
systemctl status coc-bot
journalctl -u coc-bot -n 50 --no-pager
```

Jika pull atau tes gagal, jangan restart sampai masalahnya selesai. Jika
startup gagal karena izin skema, periksa `journalctl` dan izin user Postgres.
Setelah service stabil, aktifkan `CWL_SUMMARY_ENABLED=1` dan restart jika
rekap sudah diinginkan. Untuk menghentikan fitur rekap, set `0` dan restart;
tidak perlu menghapus tabel baru. Jangan jalankan instance CWL kedua dengan DB
dan target WA production sementara service CWL aktif.

## Jika pindah ke server Linux baru

1. Clone repo dan buat virtualenv baru dengan Python 3.9+:
   `python3 -m venv venv`, lalu `venv/bin/python -m pip install requests psycopg2-binary`.
   Pastikan data zona waktu sistem untuk `Asia/Jakarta` tersedia.
2. Salin `.env` dan unit service lama secara terpisah dari Git. Atur izin
   `.env` ke `600`, sesuaikan path Python dan `monitor.py` di `ExecStart`,
   serta periksa konfigurasi Postgres dan Evolution API di server tujuan.
3. Jalankan tes lokal terlebih dahulu. Jika database juga dipindahkan, hentikan
   service lama sebelum dump final, lalu restore database `cocbot` secara utuh
   di server tujuan. Pertahankan `notifications`, `season_summary_notifications`,
   dan `round_player_stats` agar riwayat pengiriman dan statistik tidak hilang.
   Jika tetap memakai database lama, cukup arahkan konfigurasi ke database
   tersebut; tidak perlu dump/restore.
4. Pastikan service lama sudah berhenti sebelum menyalakan service baru,
   kemudian periksa status dan log. Tidak perlu menyalin `venv/`, log lama,
   atau `__pycache__/`.

## Catatan operasional

- Notifikasi yang sukses dicatat di tabel `notifications` (`UNIQUE` pada pasangan
  round dan jenis), supaya tidak dikirim ulang setelah restart biasa.
- Pesan yang diproses lebih dari 15 menit setelah waktu pemicunya diberi catatan
  keterlambatan. Jika war sudah selesai, bot hanya memproses hasil, bukan
  mengirim ulang pesan mulai atau pengingat yang terlewat.
- Klasemen dihitung dari `war_results`: total bintang, dengan rata-rata
  destruction sebagai tiebreak.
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
| H-3 jam | Skor sementara, estimasi peluang menang, batas waktu dalam WIB, dan sisa jatah attack tiap peserta. |
| War selesai | Skor final dan hasil menang/kalah/seri. Destruction menjadi penentu jika bintang sama. Sorotan tim: Sipaling Gosonk (B0–B1), Sipaling Gercep (durasi attack terpendek), Sipaling Pikun (sisa jatah), dan Teguh (base diserang minimal dua kali, tetapi tidak rata). |

Peluang menang adalah **estimasi**, bukan angka resmi CoC. Simulasi memakai
hasil attack yang sudah masuk, mencoba serangan pada base yang belum rata, dan
mengasumsikan kedua klan memakai seluruh sisa jatah. Estimasi tidak ditampilkan
jika data serangan tidak cukup atau tidak cocok dengan skor resmi di API.

Pemicu H-3 dikirim pada polling pertama dalam tiga jam terakhir, bukan selalu
tepat pada menitnya. Bot tidak mengirim fase lama yang terlewat: jika pertama
kali melihat battle pada jendela H-3, bot hanya mengirim pengingat; jika API
sudah menandai war selesai, bot hanya mengirim hasil. Hasil hanya bisa dikirim
selama masih tersedia di endpoint `currentwar`.

### Konfigurasi dan cara menjalankan

Classic War menggunakan `.env` yang sama untuk CoC API, Postgres, dan Evolution
API. Pastikan war log setiap klan disetel publik. Atur `CLASSIC_CLAN_TAGS` untuk
memantau satu atau beberapa klan, dipisahkan dengan koma. Jika tidak diisi,
Classic War memakai `CLAN_TAG`. Dalam service gabungan, jika keduanya tidak
diisi, Classic War mengikuti klan default CWL. Tag berikut hanya ilustrasi:

```dotenv
CLASSIC_CLAN_TAGS="#TAGKLAN1,#TAGKLAN2"
POLL_SECONDS=600
```

Notifikasi rutin Classic War dikirim ke `GROUP_TARGET` atau, jika kosong, ke
`WA_TARGET`. Pengingatnya selalu H-3; `REMINDER_HOURS_BEFORE_END` hanya untuk CWL.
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
| `classic_war/cycle.py` | Pemicu notifikasi, pengiriman, dan mode preview. |
| `classic_war/war.py` | Membaca payload Classic War dan menentukan identitas war. |
| `classic_war/messages.py` | Edit file ini untuk menyesuaikan teks empat notifikasi. |
| `classic_war/forecast.py`, `classic_war/recap.py` | Simulasi peluang menang dan hitungan sorotan pemain. |
| `classic_war/storage.py`, `classic_war/schema.sql` | Arsip war dan riwayat pengiriman Classic War, terpisah dari CWL. |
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
skema dengan role service. Saat migrasi database, sertakan tabel arsip dan
`classic_war_notifications`. Tabel notifikasi mencegah kirim ulang saat
polling atau restart biasa. Jangan jalankan dua instance Classic War untuk
klan dan database yang sama. Jika proses berhenti setelah Evolution menerima
pesan tetapi sebelum riwayat tersimpan, pesan bisa dikirim ulang.
