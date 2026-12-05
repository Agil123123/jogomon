# Panduan Menambah OLT — Pantau

> **Status:** DRAFT — untuk review. Terakhir diperbarui: 5 Des 2026.
> Dokumen ini bagian dari dokumentasi pengguna Pantau (Fase 1). Panduan instalasi server ada di `INSTALL.md`.

Dokumen ini menjelaskan cara menambah OLT baru ke Pantau supaya mulai dipantau: dari menyiapkan data OLT, menjalankan wizard 4 langkah, sampai memastikan OLT tampil online di dashboard.

---

## 1. Sebelum mulai — yang harus disiapkan

| Yang disiapkan | Keterangan |
|---|---|
| **Server Pantau bisa menjangkau OLT** | OLT harus bisa dihubungi dari server Pantau — lewat LAN yang sama, atau lewat VPN/Tailscale kalau OLT ada di lokasi lain. Kalau server tidak bisa mencapai IP OLT, wizard akan gagal di tes koneksi (lihat Bagian 4). |
| **IP address OLT** | IP manajemen OLT (IP yang dipakai untuk login ke web/SSH OLT). |
| **Kredensial OLT** | Username + password untuk SSH/Telnet/Web OLT, sesuai vendor. Kredensial ini tersimpan terenkripsi di database Pantau dan hanya dipakai untuk polling. |
| **Nama OLT** | Nama yang mudah dikenali di dashboard, mis. `OLT POP A` atau `OLT Distribusi Utara`. Nama ini tampil di dashboard, wallboard, dan alarm. |
| **Vendor OLT** | Lihat daftar vendor yang didukung di Bagian 2. |

> **Catatan:** Anda tidak perlu menyiapkan apa pun di OLT (tidak perlu install agen atau mengubah konfigurasi OLT). Pantau hanya membaca data dari OLT — kecuali Anda memakai fitur provisioning, yang memang menulis konfigurasi (lihat `panduan-noc.md`).

---

## 2. Vendor OLT yang didukung

| Vendor | Model yang didukung | Cara Pantau terhubung |
|---|---|---|
| **HSGQ** | E04ID, XE04ID, G02ID | SSH / Telnet / Web + SNMP |
| **C-Data** | FD1604S | Web API |
| **HIOSO** | HA7304 | Web (port 80) — perangkat ini tidak punya SSH, dan agen SNMP-nya tidak aktif |
| **VSOL** | V1600D-MINI, V1601E04-DP | Web (port 80 atau 443, tergantung perangkat) — login wajib |

**Belum didukung:** Huawei (MA5600/MA5800), ZTE (C300/C600), FiberHome. Ketiganya masuk roadmap Fase 2 — tanyakan ke penyedia kalau OLT Anda salah satunya.

> **Catatan VSOL:** sebagian perangkat VSOL memakai HTTPS (port 443) dengan sertifikat self-signed. Sertifikat self-signed **diterima** — baik oleh tes koneksi wizard maupun oleh polling — karena Pantau memakai koneksi SSL tanpa verifikasi sertifikat untuk perangkat ini. Jadi tidak ada langkah tambahan: untuk perangkat VSOL HTTPS-only, isi port web **443** di wizard (port 443 = HTTPS, port lain = HTTP); untuk VSOL HTTP biasa, port 80.

---

## 3. Menambah OLT — wizard 4 langkah

Buka Pantau di browser, login sebagai admin, lalu masuk ke **Settings > Tambah OLT**. Wizard terdiri dari 4 langkah: **Info Dasar → Akses & Tes → Hasil Tes → Simpan**.

### Langkah 1 — Info Dasar

| Kolom | Diisi apa |
|---|---|
| Nama OLT | Nama yang mudah dikenali, mis. `OLT POP A`. |
| Alamat IP | IP manajemen OLT, mis. `192.168.1.10`. |
| Grup | Kelompok/area OLT, mis. `Klaten` (untuk pengelompokan di dashboard). |

### Langkah 2 — Akses & Tes

| Kolom | Diisi apa |
|---|---|
| Protokol Akses | Pilih cara Pantau menghubungi OLT: SSH, Telnet, Web, atau SNMP. HSGQ umumnya lewat SSH; HIOSO, VSOL, dan C-Data lewat Web. |
| Username + Password | Kredensial login OLT untuk protokol yang dipilih. Kalau protokolnya SNMP, kolom password berubah menjadi **Community String**. |
| Port | Port protokol yang dipilih. Nilai default diisi otomatis begitu Anda ganti protokol — SSH 22, Telnet 23, Web 80, SNMP 161. Web HIOSO memakai port 80. Web VSOL memakai port 80, atau port 443 kalau perangkatnya HTTPS-only (port 443 = HTTPS, port lain = HTTP). |
| Tambah SNMP sebagai pelengkap | Kotak centang opsional (tidak tampil kalau protokolnya SNMP). Kalau dicentang, Pantau juga membaca SNMP sebagai tambahan — "SNMP dipakai untuk info tambahan (uplink, trafik) saat polling." Isi **Community String** (default `public`) dan **Port** SNMP (default 161). |

**Apakah SNMP wajib?** Tidak. SNMP hanya dipakai untuk data trafik (trafik uplink + GB per pelanggan, HSGQ saja). Kalau kotak "Tambah SNMP sebagai pelengkap" **tidak** dicentang, OLT tetap bisa disimpan dan dipantau normal — status ONU, sinyal optik, alarm, dan penamaan tetap jalan; yang hilang hanya angka trafik. Kalau kotak itu dicentang tetapi Community String dikosongkan, OLT **tidak bisa disimpan** (aplikasi menolak: community wajib kalau SNMP diaktifkan).

Lalu tekan tombol **"Tes Koneksi"** (selama pengujian, labelnya berubah menjadi "Menguji koneksi..."). Tes ini hanya membaca identifikasi perangkat (banner / versi / deskripsi sistem) — tidak mengubah konfigurasi OLT dan tidak menyimpan apa pun — dengan batas waktu 15 detik. Hasilnya:

- **Terjangkau** — lanjut ke Langkah 3. Hasil tes menampilkan vendor yang terdeteksi, firmware, dan model perangkat.
- **Tidak Terjangkau** — perbaiki data sesuai Bagian 4, lalu tes lagi. OLT **tidak** akan disimpan kalau tes koneksi gagal; tombol simpan baru aktif setelah tes dilakukan.

### Langkah 3 — Hasil Tes

Pantau mengenali vendor dan firmware OLT dari respons perangkat, lalu menyesuaikan kolektor (cara membaca data) dengan vendor tersebut. Anda tidak perlu memilih kolektor secara manual.

Ada dua kemungkinan hasil:

- **Didukung** — "Didukung — OLT ini bisa dipantau." Lanjut ke Langkah 4.
- **Vendor belum didukung** — perangkat terjangkau, tetapi kolektor untuk vendor itu belum ada (mis. Huawei, ZTE, FiberHome). OLT tetap bisa didaftarkan, tetapi polling tidak akan jalan sampai kolektor vendor tersebut ditambahkan.

### Langkah 4 — Simpan

Di langkah ini ada kolom **"Vendor (terdeteksi otomatis, bisa diubah)"** — vendor sudah terisi dari hasil tes di Langkah 3. Anda boleh membiarkannya, atau mengubahnya manual dari daftar: HSGQ-E04MID, HSGQ-G02ID, HSGQ-JL04-L3, HSGQ-XE04ID, HSGQ-E04R, C-Data-FD1604S, Huawei, ZTE, FiberHome, VSOL. (Kalau hasil tes mendeteksi vendor di luar daftar ini, vendor tersebut ditambahkan otomatis ke daftar.) Kalau vendor yang terdeteksi salah, ubah di sini sebelum menyimpan — jangan lanjutkan kalau vendor salah, karena data ONU yang dibaca bisa salah.

Tekan **"Simpan OLT"**. Pesan "OLT berhasil didaftarkan! Polling dimulai otomatis pada siklus berikutnya." akan tampil, dan OLT langsung masuk ke daftar OLT. **Polling berjalan otomatis setiap 60 detik** — Anda tidak perlu menekan tombol apa pun lagi.

ONU-ONU di OLT tersebut akan muncul di halaman detail OLT setelah polling pertama berhasil. Menyimpan OLT tidak langsung memicu polling — OLT baru ikut siklus polling berikutnya — jadi ONU pertama biasanya muncul **1–2 menit** setelah Anda menekan simpan.

Setelah itu:

1. Buka halaman OLT tersebut dan periksa jumlah ONU yang terbaca — cocokkan dengan jumlah ONU yang Anda ketahui di lapangan.
2. Periksa nama-nama ONU: nama pelanggan akan terisi otomatis dari data PPPoE oleh penamaan otomatis (lihat Bagian 5). ONU yang belum bernama akan tampil sebagai placeholder (mis. `ONU01/01`).

---

## 4. Kalau tes koneksi gagal

Periksa dari yang paling sering terjadi, urut dari atas:

1. **IP salah ketik.** Periksa kembali IP OLT — satu angka salah saja sudah gagal.
2. **Server tidak bisa menjangkau OLT.** Pastikan ada jalur jaringan dari server Pantau ke OLT: satu LAN yang sama, atau VPN/Tailscale sudah tersambung kalau OLT di lokasi lain. Coba dari server: apakah IP OLT bisa di-ping?
3. **Port tertutup / salah port.** Pastikan port yang diisi sesuai dengan yang dipakai OLT (mis. web di port 80, atau port lain kalau OLT Anda memakai port non-standar).
4. **Kredensial salah.** Username/password SSH, Telnet, atau Web tidak cocok. Coba login manual ke OLT dengan kredensial yang sama untuk memastikan.
5. **OLT mati / tidak terjangkau.** Pastikan OLT menyala dan bisa diakses dari jaringan Anda (bukan hanya dari Pantau).
6. **Firewall di tengah jalan.** Ada firewall antara server Pantau dan OLT yang memblokir port SSH/Telnet/Web/SNMP? Minta bagian jaringan membuka port yang dipakai.
7. **Vendor belum didukung.** Kalau OLT Anda Huawei/ZTE/FiberHome atau model lain di luar Bagian 2, tes koneksi akan melaporkan perangkat "Terjangkau" tetapi "Vendor belum didukung". OLT tetap bisa didaftarkan, tetapi polling tidak akan jalan sampai kolektor untuk vendor itu ditambahkan — jadi jangan heran kalau OLT tersebut tampil tanpa data ONU.

Kalau semua di atas sudah benar tapi tetap gagal, catat pesan error yang tampil di wizard dan hubungi penyedia (sertakan nama vendor + model + firmware OLT).

---

## 5. Setelah OLT ditambahkan

### Apa arti "online"?

- **OLT online** = server Pantau berhasil menghubungi OLT dan polling terakhir berhasil. Jumlah ONU, status PON, dan data optik tampil di halaman detail OLT.
- **OLT offline / tidak terjangkau** = polling gagal. Pantau menaikkan alarm "OLT tidak terjangkau". Artinya bisa OLT-nya mati, bisa juga jalur jaringan ke OLT putus — Pantau tidak bisa membedakannya sendiri (lihat `panduan-noc.md` Bagian 4.3).

### Penamaan ONU otomatis

Setelah OLT dipantau, Pantau akan memberi nama pelanggan pada ONU secara otomatis: nama diambil dari data PPPoE (dicocokkan lewat MAC ONU). Proses ini berjalan setiap 60 menit, maksimal 5 ONU per OLT per siklus — jadi OLT dengan ratusan ONU tanpa nama akan selesai bertahap, bukan sekaligus. ONU yang sudah bernama tidak diubah.

Anda juga bisa mengubah nama ONU secara manual dari halaman detail OLT: menu **Aksi ▾** di baris ONU → **Rename**.

### Mengubah atau menghapus OLT

- **Ubah data OLT** (IP, kredensial, nama): buka halaman detail OLT, lalu tekan tombol **"Ubah"** di kanan atas halaman, di samping badge "Terakhir polling" (khusus admin). Jendela "Ubah OLT" akan terbuka. Kolom password/community yang dikosongkan berarti "jangan ubah" — kredensial lama tetap dipakai.
- **Hapus OLT**: ada — di dalam jendela "Ubah OLT" yang sama, bagian bawah ada tombol **"Hapus"** (khusus admin). Sebelum terhapus, Anda harus mengetik nama OLT sebagai konfirmasi, lalu menekan **"Hapus permanen"**. Peringatannya jelas: *"Tindakan ini permanen. Semua PON, ONU, riwayat optik, dan alarm milik OLT ini akan ikut terhapus."* Artinya: PON, ONU, riwayat optik, trafik, alarm, dan log polling OLT itu **ikut terhapus semua** — termasuk riwayat SLA-nya, karena laporan SLA dihitung dari alarm. Yang **tidak** ikut terhapus: riwayat penamaan otomatis dan preset provisioning — barisnya tetap ada, tetapi kehilangan kaitan ke OLT (nama dan IP OLT tetap tercatat sebagai teks di riwayat). Karena itu, hapus OLT hanya kalau OLT tersebut memang sudah tidak dipakai lagi.

### Batas paket

Jumlah OLT yang bisa ditambahkan mengikuti paket lisensi Anda:

| Paket | Batas OLT | Batas ONU |
|---|---|---|
| Starter | s.d. 5 OLT | s.d. 500 ONU |
| Growth | s.d. 20 OLT | s.d. 3.000 ONU |
| Scale | Tanpa batas | Tanpa batas |

Harga paket adalah usulan awal dan wajib divalidasi ke pelanggan pilot sebelum ditetapkan — lihat `faq.md`. Catatan: saat ini batas OLT/ONU per paket **belum ditegakkan oleh aplikasi** (belum ada sistem lisensi) — angka di tabel adalah rencana paket, bukan batas yang dikunci.

---

*DRAFT — untuk review. Jangan disebarkan ke pelanggan sebelum direview.*
