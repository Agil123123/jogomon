# FAQ — Pantau (Monitoring OLT/ONU)

> **Status:** DRAFT — untuk review. Terakhir diperbarui: 5 Des 2026.
> Harga di dokumen ini adalah **usulan awal yang wajib divalidasi ke pelanggan pilot** — bukan harga final.

---

## Tentang produk

### 1. Apa itu Pantau?

Pantau adalah aplikasi monitoring OLT/ONU untuk jaringan FTTH, dibuat oleh orang NOC untuk orang NOC. Pantau menjawab satu pertanyaan paling penting di ruang NOC: **pelanggan mana yang putus, dan kenapa?** — langsung dari data OLT, dalam Bahasa Indonesia, di satu layar.

Yang membedakan Pantau dari NMS umum (LibreNMS, Zabbix, Cacti): Pantau dibangun khusus untuk FTTH (OLT → PON → ONU), fokus ke LOS / laser-out di OLT sebagai akar masalah, punya wallboard TV, alarm Telegram, penamaan ONU otomatis dari PPPoE, dan laporan SLA.

### 2. Apa bedanya Pantau dengan LibreNMS / Zabbix?

NMS umum bisa memantau segalanya — dan justru itu masalahnya: terlalu banyak klik untuk pertanyaan spesifik FTTH seperti "ONU mana yang LOS, di OLT dan PON mana, sejak kapan, dan kenapa putusnya?" Pantau menjawab pertanyaan itu langsung di satu layar, tanpa perlu konfigurasi berat.

Selain itu, NMS umum memantau PPPoE — dan PPPoE yang redial memicu alarm palsu. Pantau memantau OLT (lihat pertanyaan 13).

### 3. OLT vendor apa saja yang didukung?

| Vendor | Model |
|---|---|
| HSGQ | E04ID, XE04ID, G02ID |
| C-Data | FD1604S |
| HIOSO | HA7304 |
| VSOL | V1600D-MINI, V1601E04-DP |

Huawei (MA5600/MA5800), ZTE (C300/C600), dan FiberHome **belum** didukung — ketiganya masuk roadmap Fase 2. Kalau OLT Anda salah satunya, tanyakan ke penyedia.

### 4. Apakah data jaringan saya aman? Di mana data disimpan?

Pantau adalah aplikasi **self-hosted**: data Anda tersimpan di server Anda sendiri, bukan di server Pantau. Tidak ada data jaringan (nama pelanggan, IP, trafik) yang dikirim ke penyedia. Kredensial OLT tersimpan terenkripsi di database Anda, dan hanya dipakai untuk polling OLT.

### 5. Apakah saya butuh IP publik?

Server Pantau tidak wajib punya IP publik — yang wajib adalah **server Pantau bisa menjangkau IP OLT** (satu LAN yang sama, atau lewat VPN/Tailscale kalau OLT ada di lokasi lain). Server bisa berupa VPS atau server lokal di kantor Anda. Kalau server Anda VPS di internet dan OLT ada di belakang CGNAT (tanpa IP publik), gunakan VPN — lihat `panduan-tambah-olt.md` Bagian 1.

---

## Harga dan paket

### 6. Berapa harga Pantau?

Harga di bawah ini adalah **usulan awal untuk divalidasi ke pelanggan pilot** — bukan harga final.

| Paket | Batas | Harga/tahun (usulan) | Setara/bulan |
|---|---|---|---|
| **Starter** | s.d. 5 OLT, s.d. 500 ONU | Rp 5 juta | ~Rp 417 ribu |
| **Growth** | s.d. 20 OLT, s.d. 3.000 ONU | Rp 15 juta | Rp 1,25 juta |
| **Scale** | Tanpa batas OLT/ONU | Rp 30 juta | Rp 2,5 juta |
| **Setup sekali** (opsional) | Bantuan instalasi + onboarding awal | Rp 3–5 juta | — |

Yang termasuk di semua paket: semua fitur, update selama masa lisensi, dukungan via grup pelanggan (respons 1×24 jam kerja). Yang **tidak** termasuk: instalasi di tempat (onsite) — ditagih terpisah; kustomisasi khusus — ditagih per proyek.

### 7. Bagaimana cara bayar dan bagaimana kalau telat bayar?

**Saat ini belum ada sistem lisensi dan penagihan.** Tidak ada aktivasi lisensi, tidak ada pembayaran di dalam aplikasi, dan tidak ada yang terjadi kalau "lisensi kedaluwarsa" — karena konsep lisensi kedaluwarsa itu sendiri belum ada di aplikasi. Harga di pertanyaan 6 adalah usulan paket, dan batas OLT/ONU per paket belum ditegakkan oleh aplikasi.

Sistem lisensi dan penagihan (aktivasi, cara bayar, dan apa yang terjadi kalau tidak bayar) masuk rencana Fase 4 dan belum dibangun. **Jangan menjanjikan apa pun ke pelanggan soal ini** sebelum Fase 4 selesai — dokumen ini akan diperbarui begitu sistemnya ada.

---

## Instalasi dan server

### 8. Spesifikasi server minimum untuk instalasi?

| | |
|---|---|
| Server | Ubuntu 22.04 / 24.04 atau Debian 12, 2 vCPU, RAM 4 GB, disk 20 GB |
| Akses | SSH (root atau user dengan sudo), internet |
| Port | **80** terbuka (HTTP). 443 hanya kalau nanti pasang HTTPS |
| Domain | Opsional — IP server saja sudah cukup untuk mulai |

Pantau jalan sebagai 4 container Docker: database (Postgres 16), backend, frontend, dan nginx. Anda tidak perlu install Postgres, Node, atau Python secara manual. Detail lengkap ada di Panduan Instalasi (`INSTALL.md`).

Satu catatan soal disk: 20 GB cukup untuk mulai, tapi tabel riwayat optik tumbuh seiring jumlah ONU dan waktu. Untuk paket Growth, siapkan **50 GB dari awal** atau atur kebijakan retensi data.

### 9. Berapa lama instalasi dari nol?

Instalasi di server baru yang masih kosong, oleh orang yang bisa SSH + perintah dasar Linux tapi belum pernah melihat aplikasi ini, selesai dalam **30–45 menit** (di luar waktu unduh image Docker, sekitar 5–10 menit tergantung kecepatan internet).

### 10. Bagaimana cara backup data?

Data tersimpan di volume Docker `pgdata`. Backup database secara berkala:

```bash
docker compose exec -T db pg_dump -U pantau pantau > backup-$(date +%F).sql
```

Jangan memakai `docker compose down -v` — perintah itu menghapus volume dan seluruh data ikut hilang. `docker compose down` biasa **tidak** menghapus data.

---

## Telegram dan wallboard

### 11. Bagaimana cara setting alarm Telegram?

1. Buat bot Telegram lewat @BotFather, salin token bot-nya.
2. Buat grup Telegram untuk NOC, tambahkan bot ke grup, lalu cari chat ID grup tersebut.
3. Di Pantau, buka **Settings > Telegram**: isi token bot + chat ID, lalu tekan **"Kirim Pesan Uji"**.
4. Kalau pesan uji masuk ke grup, alarm OLT akan masuk ke grup yang sama.

Token bot dan chat ID disimpan terenkripsi di database — **bukan** di file `.env`.

### 12. Apa itu wallboard TV?

Wallboard adalah mode layar penuh untuk TV/monitor di ruang NOC: buka `/view` di browser TV. Di sana tampil status OLT, ONU online, alarm aktif, kesehatan optik, dan ticker alarm — tanpa perlu login dan mengklik sana-sini. Kalau ada ONU putus, muncul banner. Tersedia 5 tema tampilan.

### 13. Apakah ada notifikasi WhatsApp?

Belum. Saat ini notifikasi hanya lewat Telegram. WhatsApp adalah fitur yang paling banyak diminta dan masuk roadmap (Fase 2B) — tetapi belum ada tanggal rilisnya.

---

## Alarm dan istilah teknis

### 14. Apa itu LOS?

LOS = *Loss of Signal*. Artinya ONU tidak tersambung ke OLT — tidak ada sinyal optik yang sampai. Kalau OLT bilang ONU LOS, itu **pasti** ada masalah di jalur (fiber putus, konektor lepas, ONT mati, atau listrik pelanggan mati) — bukan sekadar gangguan sementara. Karena itu Pantau menjadikan LOS sebagai alarm utama.

### 15. Apa itu dying gasp?

*Dying gasp* adalah pesan terakhir yang dikirim ONU sesaat sebelum ia mati — biasanya karena **listrik di tempat pelanggan mati**. ONU sempat mengirim sinyal "saya mau mati" ke OLT, lalu padam. Jadi kalau alasan putus ONU adalah *dying gasp*, kemungkinan besar penyebabnya listrik pelanggan (mati lampu, adaptor lepas, MCB turun), bukan fiber putus. Periksa dulu ke pelanggan sebelum mengirim teknisi ke lapangan.

### 16. Apa itu laser out / laser-out?

*Laser out* berarti pemancar optik (laser) di ONU bermasalah — ONU tidak memancarkan sinyal balik ke OLT, atau sinyalnya terlalu lemah. Berbeda dengan *dying gasp* (ONU mati total), pada *laser out* ONU-nya masih hidup tetapi tidak bisa berkomunikasi lewat fiber. Penyebab yang umum: ONT rusak, konektor kotor/rusak, atau fiber tertekuk.

Daftar lengkap alasan putus yang bisa tampil di Pantau:

| Alasan | Artinya | Dari vendor |
|---|---|---|
| **Dying gasp** | ONU sempat mengirim pesan terakhir sebelum mati | HSGQ, HIOSO |
| **Laser out** | Pemancar optik ONU bermasalah / tidak ada sinyal balik | HSGQ |
| **Manual Reboot** | ONU di-reboot manual dari OLT | HSGQ |
| **Timeout** | ONU tidak merespons | HIOSO |
| **onu_init / olt_init** | ONU/OLT sedang inisialisasi ulang (ditampilkan apa adanya, tanpa label khusus) | HIOSO |
| **reject_blacklist / reject_whitelist** | ONU ditolak OLT karena daftar hitam/putih (ditampilkan apa adanya) | HIOSO |
| **unknown** | Perangkat tidak menulis alasan (ditampilkan apa adanya) | HSGQ |
| **(tanpa alasan tercatat)** | Tidak ada alasan yang tercatat — ini yang tampil untuk **VSOL dan C-Data** (kedua vendor itu tidak memberi data alasan putus sama sekali), dan untuk alarm dari sebelum 25 Nov 2026 | VSOL, C-Data |

Alasan "PON mati" dan "OLT tidak terjangkau" bukan alasan putus per-ONU — keduanya adalah label di laporan SLA untuk downtime level PON dan level OLT.

### 17. Kenapa PPPoE yang redial tidak memicu alarm?

Karena Pantau memantau **OLT**, bukan PPPoE. PPPoE yang redial (putus lalu tersambung lagi sendiri) adalah hal yang normal — pelanggannya baik-baik saja, hanya sesinya yang berganti. Kalau Pantau memakai PPPoE sebagai sumber alarm, NOC akan kebanjiran alarm palsu dan akhirnya mengabaikan semua alarm, termasuk yang benar-benar penting.

Pantau hanya menaikkan alarm kalau **OLT bilang ONU tidak nyambung (LOS)**. Itu pasti masalah jalur, bukan redial. Alarm jadi sedikit, tetapi akurat.

### 18. Apa itu "Sinyal Melemah" (watchlist Prediksi)?

"Sinyal Melemah" adalah daftar ONU yang sinyal optiknya (Rx power) melemah dari minggu ke minggu, dihitung dari tren 7 hari terakhir dengan proyeksi kapan sinyal akan menembus -27 dBm "jika tren berlanjut". Daftar ini ada di halaman **Audit > Prediksi**.

Yang penting dan harus jujur: **tren Rx tidak terbukti memprediksi LOS**. Backtest di jaringan produksi menunjukkan LOS terjadi mendadak (bukan degradasi bertahap), jadi daftar ini adalah **daftar periksa** — ONU yang sebaiknya dicek fibernya sebelum putus — **bukan ramalan** "ONU ini akan putus dalam N hari". Jangan menjanjikan prediksi putus ke pelanggan.

### 19. OLT saya tampil offline — apa yang harus dilakukan?

Urutan pengecekan (lihat juga `panduan-noc.md` Bagian 4.3):

1. **Cek listrik OLT** — apakah OLT menyala?
2. **Cek jalur jaringan** — apakah server Pantau masih bisa menjangkau IP OLT (satu LAN, atau VPN/Tailscale masih tersambung)?
3. **Cek kredensial** — apakah password OLT berubah? Kalau ya, perbarui di halaman detail OLT.
4. **Lihat alarmnya** — halaman Alarm menampilkan sejak kapan OLT tidak terjangkau dan hasil polling terakhir.

Catatan: kalau OLT "tidak terjangkau" oleh Pantau, belum tentu pelanggan mati — bisa jadi hanya jalur monitoring yang putus. Periksa dengan cara lain (mis. cek dari router) sebelum menyatakan gangguan massal.

### 20. Apa itu laporan SLA? Bagaimana cara membacanya?

Laporan SLA ada di halaman **Audit > SLA**. Isinya:

- **Uptime** — persentase waktu layanan hidup dalam periode yang dipilih.
- **Waktu mati** — total jam layanan mati (LOS + PON down + OLT mati).
- **Kejadian putus** — jumlah insiden putus dalam periode.
- **Rata-rata perbaikan (MTTR)** — rata-rata waktu dari putus sampai pulih (alarm CLOSE).

Yang **bukan** downtime: sinyal melemah (*high attenuation*) — itu dilaporkan terpisah sebagai "waktu degraded". Laporan bulanan bisa diekspor ke CSV format Kominfo dari tab yang sama.

**Tanggal baseline SLA: 2 Desember 2026.** Perhitungan SLA dimulai dari tanggal ini — alarm sebelum tanggal itu tidak dihitung (tetapi tetap tersimpan dan tetap tampil di halaman Alarm). Baseline ini **tertulis di kode aplikasi dan berlaku sama untuk semua instalasi, termasuk instalasi baru** — jadi instalasi baru pun menghitung SLA mulai 2 Des 2026, bukan sejak tanggal instalasi. Baseline **tidak bisa diubah dari UI** (tidak ada pengaturannya di Settings maupun di halaman Audit); mengubahnya harus lewat perubahan kode oleh penyedia. Kalau Anda memasang Pantau baru dan ingin baseline-nya tanggal instalasi Anda, sampaikan ke penyedia sebelum laporan SLA dipakai untuk pelanggan.

---

## Lain-lain

### 21. Bagaimana kalau lupa password admin?

Tidak ada reset password lewat CLI. Jaga baik-baik password admin pertama (password seed dari `.env`); setelah login pertama, segera ganti lewat **Settings > Ganti Password**, dan ganti berkala. Kalau benar-benar terkunci, hubungi penyedia.

### 22. Apakah Pantau bisa dibuka dari HP?

Bisa — Pantau dibuka dari browser HP seperti biasa. Tetapi tampilan mobile saat ini fungsional dan **belum dioptimalkan** untuk pengecekan cepat di lapangan (itu masuk roadmap). Untuk pemakaian NOC sehari-hari, tetap disarankan memakai laptop/komputer atau TV wallboard.

### 23. Apakah ada API publik untuk integrasi ke billing/CRM saya?

Belum. API yang ada saat ini bersifat internal. API publik dengan kunci API + dokumentasi masuk roadmap (Fase 2B) — tanyakan ke penyedia untuk kabar terbaru.

---

*DRAFT — untuk review. Jangan disebarkan ke pelanggan sebelum direview.*
