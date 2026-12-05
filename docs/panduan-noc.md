# Panduan NOC — Pantau

> **Status:** DRAFT — untuk review. Terakhir diperbarui: 5 Des 2026.
> Dokumen ini untuk staf NOC yang memantau jaringan sehari-hari. Untuk menambah OLT, lihat `panduan-tambah-olt.md`. Untuk pertanyaan umum, lihat `faq.md`.

---

## 1. Di mana melihat apa

| Layar | Alamat / menu | Isinya |
|---|---|---|
| **Dashboard** | Halaman utama setelah login | KPI (OLT online, ONU online, alarm aktif), trafik per OLT, kesehatan optik, peta POP |
| **Wallboard TV** | `/view` (buka di browser TV/monitor NOC) | Mode layar penuh: status OLT, ONU online, alarm aktif, ticker alarm, banner saat ada ONU putus. 5 tema tampilan. |
| **Halaman Alarm** | Menu Alarm | Semua alarm, aktif maupun sudah selesai (CLOSED). Ini satu-satunya sumber kebenaran untuk "alarm aktif". |
| **Detail OLT** | Klik OLT di dashboard / daftar OLT | Daftar PON + ONU di OLT itu, status, Rx power, alasan putus, dan menu Aksi per ONU |
| **Audit > SLA** | Halaman Audit, tab "SLA" | Uptime, waktu mati, kejadian putus, rata-rata perbaikan (MTTR), ekspor CSV Kominfo |
| **Audit > Trafik** | Halaman Audit, tab "Trafik" | Trafik GB per pelanggan (hanya HSGQ — VSOL/HIOSO/C-Data/G02ID tidak punya counter per-ONU, jadi tidak muncul di laporan, bukan 0 GB). Angka GB adalah estimasi, bukan untuk penagihan. |
| **Audit > Prediksi** | Halaman Audit, tab "Prediksi" | Watchlist "Sinyal Melemah" — ONU yang sinyalnya melemah (lihat Bagian 5) |
| **Audit > Penamaan** | Halaman Audit, tab "Penamaan Otomatis" | **Riwayat penamaan otomatis** — daftar ONU yang namanya diubah otomatis. Kartu ringkasan: ditampilkan, berhasil di-rename, gagal, gagal simpan, dipulihkan. Kolom tabel: Waktu, OLT (nama + IP), PON · ONU, Nama lama → Nama baru (plus penanda "Dipulihkan" kalau nama dipulihkan dari perangkat), Sumber (PPPoE / LCI / IP Statis), Status / Simpan (berhasil, gagal, atau gagal simpan — plus kode simpan dan pesan error). Bisa disaring per OLT, per sumber, dan per status; refresh otomatis tiap 30 detik. |

---

## 2. Membaca alarm

### 2.1 Jenis alarm

| Jenis alarm | Artinya |
|---|---|
| **LOS** | ONU tidak tersambung ke OLT (tidak ada sinyal optik). Pasti ada masalah di jalur. |
| **Sinyal melemah (high attenuation)** | Sinyal optik ONU lemah — belum putus, tetapi jalur sudah tidak sehat. Ini **bukan** downtime, dilaporkan terpisah sebagai "waktu degraded". |
| **OLT tidak terjangkau (OLT unreachable)** | Server Pantau tidak bisa menghubungi OLT sama sekali (polling gagal). Bisa OLT-nya mati, bisa jalur ke OLT putus. |

### 2.2 Alasan putus (disconnect reason)

Setiap ONU yang offline menampilkan **alasan putus terakhir** — inilah petunjuk pertama untuk diagnosis. Dua alasan yang paling sering muncul:

| Alasan | Artinya | Dugaan pertama |
|---|---|---|
| **Dying gasp** | ONU sempat mengirim pesan terakhir sebelum mati | **Listrik pelanggan mati** (mati lampu, adaptor lepas, MCB turun). Periksa ke pelanggan dulu sebelum kirim teknisi. |
| **Laser out** | Pemancar optik ONU bermasalah / tidak ada sinyal balik | ONT rusak, konektor kotor/rusak, atau fiber tertekuk. Perlu pengecekan perangkat/fiber. |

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

### 2.3 Status alarm: aktif vs selesai

- **Alarm aktif** = alarm yang statusnya belum CLOSED. Inilah angka yang tampil di Dashboard dan wallboard.
- Alarm menjadi selesai (CLOSED) otomatis saat ONU/OLT pulih dan polling mengonfirmasi kondisi sudah normal. Waktu dari putus sampai CLOSE inilah yang dipakai menghitung **MTTR** di laporan SLA.
- **NOC bisa menutup alarm secara manual** — tetapi lewat dua langkah yang berbeda, dan keduanya khusus admin:
  - **Ack** (tombol "Ack" di baris alarm yang masih aktif): menandai alarm "sudah dilihat / sedang ditangani" dan mencatat siapa yang ack dan kapan. Alarm yang sudah di-ack **tetap dihitung sebagai alarm aktif** (angka alarm aktif di Dashboard tidak turun) — Ack bukan "selesai", hanya jejak bahwa seseorang sudah menanganinya.
  - **Selesaikan** (tombol "Selesaikan" di baris alarm yang sudah di-ack): menutup alarm secara manual dan mencatat waktu tutupnya. Alarm yang ditutup manual tidak akan terbuka lagi dengan sendirinya.
  - Selain itu, alarm juga **tertutup otomatis** saat ONU/OLT pulih dan polling mengonfirmasi kondisi sudah normal — ini jalur yang paling umum.
  - Setiap baris alarm juga punya tombol kirim ulang ke Telegram (ikon TG) untuk mengirim ulang alarm tersebut ke grup NOC.

### 2.4 Urutan prioritas

Kerjakan dari yang dampaknya paling besar dulu:

1. **Satu OLT mati** (semua ONU di OLT itu offline) — potensi gangguan massal.
2. **Satu PON mati** (banyak ONU sekaligus di satu PON) — potensi gangguan satu area/ODP.
3. **Satu ONU LOS** — gangguan satu pelanggan.
4. **Sinyal melemah** — belum putus; jadwalkan pengecekan, bukan darurat.

---

## 3. Tindak lanjut alarm

### 3.1 Alur tindak lanjut (di dalam Pantau)

1. **Lihat alarmnya** di halaman Alarm atau dari banner di wallboard. Catat: OLT mana, PON mana, ONU mana (nama + nomor), sejak kapan, dan alasan putusnya.
2. **Buka halaman detail OLT** untuk melihat konteks: apakah hanya ONU itu yang mati, atau satu PON, atau satu OLT? Lihat Rx power terakhir ONU tersebut.
3. **Tentukan tindakan** sesuai Bagian 4 di bawah.
4. **Pantau sampai pulih** — alarm akan tertutup otomatis saat ONU/OLT kembali normal. Pastikan alarm benar-benar CLOSED sebelum menganggap kasus selesai; kalau alarm muncul lagi (flapping), cari akar masalahnya, jangan hanya menunggu.

### 3.2 Aksi yang bisa dilakukan dari Pantau (menu Aksi per ONU)

Di halaman detail OLT, setiap baris ONU punya menu **Aksi ▾**:

| Aksi | Kegunaan | Hati-hati |
|---|---|---|
| **Reboot** | Restart ONU dari jauh. Berguna kalau ONU menggantung (hang) tetapi fiber dan listriknya baik. | Pelanggan akan terputus sebentar selama ONU restart. Jangan reboot ONU yang sedang LOS karena fiber putus — tidak akan membantu. |
| **Rename** | Ubah nama ONU secara manual (nama tersimpan permanen di OLT). | Nama ditulis dengan huruf besar, mengikuti gaya penamaan yang sudah disepakati. Jangan menulis nama pelanggan lain ke ONU ini — pastikan nama yang ditulis memang milik pelanggan ONU tersebut (cek dari data PPPoE). |
| **Hapus** | Menghapus (deregister) ONU dari OLT. | **Tindakan permanen dan berbahaya kalau salah sasaran.** Hanya untuk ONU yang memang sudah tidak dipakai / sudah dicabut. Periksa dua kali nama dan nomor ONU sebelum menekan "Ya, Hapus". |

### 3.3 Tiket

Pantau **tidak punya fitur tiket bawaan** — tidak ada halaman tiket, tidak ada tombol "buat tiket", dan alarm tidak membuat tiket otomatis. Tindak lanjut alarm dicatat di sistem tiket yang sudah dipakai ISP Anda (di luar Pantau).

---

## 4. Kasus yang sering terjadi

### 4.1 Satu ONU LOS (satu pelanggan putus)

1. Lihat **alasan putus** di daftar ONU:
   - **Dying gasp** → kemungkinan listrik pelanggan mati. Hubungi pelanggan (telepon/WA): tanyakan apakah listrik di rumahnya mati / adaptor ONT terlepas. Kalau listrik sudah kembali tetapi ONU tetap LOS, lanjut ke langkah 2.
   - **Laser out** → kemungkinan ONT rusak / konektor kotor / fiber tertekuk. Kirim teknisi untuk cek ONT dan konektor di rumah pelanggan.
   - Alasan lain / kosong → lanjut ke langkah 2.
2. Lihat **Rx power terakhir** ONU itu: kalau Rx mendadak hilang padahal sebelumnya normal (mis. -20 dBm lalu hilang), kemungkinan fiber putus / konektor lepas di tengah jalan. Kalau Rx sudah melemah bertahap selama berhari-hari sebelum putus, kemungkinan fiber tertekuk / konektor memburuk.
3. Cek **tetangga di PON yang sama**: kalau hanya ONU ini yang mati, masalahnya di jalur pelanggan itu saja (dropcore, ONT, listrik). Kalau banyak ONU di PON yang sama mati, lihat 4.2.
4. Kalau ONU tidak juga pulih setelah listrik dan fiber dicek, coba **Reboot** dari menu Aksi. Kalau tetap LOS, ONT kemungkinan rusak — ganti ONT.

### 4.2 Satu PON mati (banyak ONU sekaligus di satu PON)

1. Buka halaman detail OLT, lihat PON tersebut: berapa ONU yang offline, sejak kapan, dan apakah semuanya mulai di waktu yang sama.
2. Kalau **semua ONU di PON itu mati bersamaan**, masalahnya hampir pasti di sisi jaringan (bukan di rumah pelanggan): fiber feeder/ODP, splitter, atau port PON di OLT.
3. Cek apakah ada pekerjaan / gangguan yang diketahui di area itu (galian, pohon tumbang, pemadaman listrik area).
4. Kirim teknisi lapangan ke ODP/splitter PON tersebut. NOC tidak bisa memperbaiki ini dari jauh.
5. Jangan reboot ONU satu per satu — tidak ada gunanya kalau PON-nya sendiri yang mati.

### 4.3 Satu OLT mati (semua ONU di OLT itu offline)

1. **Cek listrik OLT dulu** — apakah OLT menyala? OLT yang mati listrik akan membuat semua ONU-nya offline sekaligus.
2. **Cek jalur dari server Pantau ke OLT**: apakah IP OLT masih bisa dijangkau (satu LAN, atau VPN/Tailscale masih tersambung)? Kalau VPN putus, semua OLT di balik VPN itu akan tampil offline bersamaan — periksa VPN-nya, bukan OLT-nya.
3. **Cek kredensial**: apakah password OLT baru saja diganti? Kalau ya, perbarui di halaman detail OLT, lalu tunggu satu siklus polling.
4. **Jangan panik dulu**: status "OLT tidak terjangkau" berarti Pantau tidak bisa menghubungi OLT — belum tentu pelanggan mati. Periksa lewat cara lain (mis. dari router: apakah trafik pelanggan di OLT itu masih jalan?) sebelum menyatakan gangguan massal.
5. Kalau OLT memang mati, tangani sebagai gangguan massal: beri tahu pelanggan terdampak, catat waktu mulai, dan pantau sampai OLT kembali online — alarm akan tertutup otomatis.

### 4.4 Sinyal melemah (belum putus, tapi perlu dicek)

1. Buka **Audit > Prediksi** (watchlist "Sinyal Melemah"). Daftar ini berisi ONU yang Rx-nya melemah selama 7 hari terakhir, dengan proyeksi kapan sinyal menembus -27 dBm "jika tren berlanjut".
2. Prioritaskan ONU yang proyeksinya paling dekat / paling cepat memburuk.
3. Jadwalkan teknisi untuk cek fiber/konektor ONU tersebut **sebelum** putus.
4. Ingat: ini **daftar periksa, bukan ramalan**. Backtest membuktikan tren Rx tidak memprediksi LOS (LOS terjadi mendadak) — jadi jangan menjanjikan ke pelanggan bahwa "ONU ini akan putus tanggal sekian". Gunakan daftar ini untuk perawatan preventif, bukan untuk menakut-nakuti pelanggan.

### 4.5 Nama ONU masih placeholder (ONU01/01)

1. Penamaan otomatis berjalan setiap 60 menit (maksimal 5 ONU per OLT per siklus) — OLT dengan banyak ONU tanpa nama akan selesai bertahap. Tunggu satu-dua siklus dulu.
2. Kalau setelah itu nama masih placeholder, kemungkinan ONU tersebut **tidak punya sesi PPPoE aktif** (belum dipakai pelanggan, atau pelanggan memakai IP statis tanpa PPPoE) — Pantau tidak bisa menemukan namanya dari PPPoE.
3. Kalau Anda tahu nama pelanggannya, ubah manual lewat menu **Aksi ▾ → Rename** di baris ONU tersebut.

---

## 5. Rutinitas harian NOC

### Pagi (awal shift)

1. Buka **Dashboard** dan **wallboard** (`/view`): berapa alarm aktif? Adakah OLT offline? Adakah PON yang mati semalam?
2. Buka **halaman Alarm**: catat semua ONU LOS baru sejak shift sebelumnya. Kerjakan sesuai prioritas Bagian 2.4.
3. Cek serah terima shift sebelumnya: adakah alarm yang belum selesai / kasus yang masih menunggu teknisi?

### Siang (tindak lanjut)

1. Tindak lanjuti kasus pagi: hubungi pelanggan (untuk *dying gasp*), kirim teknisi (untuk PON/OLT down, *laser out*).
2. Buka **Audit > Prediksi**: adakah ONU baru masuk watchlist "Sinyal Melemah"? Jadwalkan pengecekan fiber.
3. Buka **Audit > Trafik** kalau ada komplain "internet lambat": lihat pemakaian GB pelanggan tersebut — ingat, angka ini estimasi (bukan untuk penagihan) dan hanya tersedia untuk OLT HSGQ.

### Sore / akhir shift

1. Buka **Audit > SLA**: bagaimana uptime hari ini? Adakah kejadian putus yang belum tertutup?
2. Pastikan tidak ada alarm aktif yang menggantung tanpa tindak lanjut. Tulis serah terima untuk shift berikutnya: alarm yang masih terbuka, teknisi yang sedang di lapangan, dan kasus yang menunggu pelanggan.
3. Pastikan wallboard TV tetap menyala dan menampilkan data terbaru sebelum meninggalkan ruangan.

### Bulanan

1. Buka **Audit > SLA**, pilih periode satu bulan, ekspor **CSV format Kominfo** untuk laporan bulanan.
2. Periksa daftar "Sinyal Melemah" sebulan terakhir: adakah area yang berulang kali muncul (kemungkinan fiber/ODP bermasalah di area itu)?

---

## 6. Yang tidak boleh dilakukan

- **Jangan menghapus ONU yang masih dipakai pelanggan** (menu Aksi → Hapus). Hapus hanya untuk ONU yang memang sudah tidak dipakai / sudah dicabut. Salah hapus = pelanggan putus dan harus daftar ulang ke OLT.
- **Jangan mengubah nama ONU menjadi nama pelanggan lain.** Pastikan nama yang ditulis memang milik pelanggan ONU tersebut (cek dari data PPPoE).
- **Jangan reboot OLT dari Pantau** — tidak ada fitur itu di UI (yang ada hanya reboot **per-ONU** dari menu Aksi), dan jangan coba-coba me-reboot OLT lewat jalur lain saat sedang memantau. Kalau OLT perlu di-reboot, lakukan lewat akses perangkat langsung (web/CLI OLT) di luar Pantau, dan beri tahu shift berikutnya supaya tidak dikira gangguan.
- **Jangan mengandalkan angka trafik GB untuk penagihan.** Angka GB di tab Trafik adalah estimasi dari sampling — bukan data billing.
- **Jangan menjanjikan prediksi putus ke pelanggan** berdasarkan watchlist "Sinyal Melemah" (lihat 4.4).

---

*DRAFT — untuk review. Jangan disebarkan ke pelanggan sebelum direview.*
