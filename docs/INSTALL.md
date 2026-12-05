# Panduan Instalasi Pantau / JOGO-MON (Docker)

Instalasi di server baru yang masih kosong, dari nol sampai bisa login.
Target: orang yang kompeten (bisa SSH + perintah dasar Linux) tapi belum
pernah melihat aplikasi ini, selesai dalam **30–45 menit**.

> **Catatan:** panduan ini untuk instalasi **baru / komersial** (merek
> "Pantau"). Instalasi produksi Joglonet (systemd + nginx host, tanpa
> Docker) tidak memakai panduan ini — lihat `deploy/README.md` untuk
> jalur lama. **Jangan jalankan panduan ini di server produksi.**

---

## 1. Yang dibutuhkan

| | |
|---|---|
| Server | Ubuntu 22.04 / 24.04 atau Debian 12, 2 vCPU, RAM 4 GB, disk 20 GB |
| Akses | SSH (root atau user dengan sudo), internet |
| Port | **80** terbuka (HTTP). 443 hanya kalau nanti pasang HTTPS |
| Domain | Opsional — IP server saja sudah cukup untuk mulai |

Tidak perlu install Postgres, Node, atau Python secara manual — semuanya
jalan di dalam container Docker.

---

## 2. Install Docker

Di server baru, sebagai root / sudo:

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl git
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
```

> Debian: ganti `ubuntu` menjadi `debian` pada dua baris URL di atas,
> dan `"$VERSION_CODENAME"` tetap sama.

Verifikasi:

```bash
docker --version          # Docker version 26.x atau lebih baru
docker compose version    # Docker Compose version v2.x
```

Supaya tidak perlu `sudo` di setiap perintah docker (opsional, perlu
login ulang setelahnya):

```bash
sudo usermod -aG docker $USER
# lalu logout + login SSH lagi
```

---

## 3. Ambil kode sumber

```bash
git clone https://github.com/Agil123123/jogomon.git
cd jogomon
```

---

## 4. Isi konfigurasi (`.env`)

```bash
cp .env.example .env
nano .env
```

Isi **semua** nilai `CHANGEME`. Yang wajib diganti:

| Nilai | Cara generate |
|---|---|
| `POSTGRES_PASSWORD` | `openssl rand -hex 16` (huruf+angka saja — jangan pakai `@ : / # ?` karena password ini dipakai di dalam `DATABASE_URL`) |
| `SECRET_KEY` | `python3 -c "import secrets; print(secrets.token_urlsafe(48))"` |
| `CREDENTIAL_KEY` | `python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` (butuh `pip install cryptography` kalau belum ada; boleh dikosongkan, tapi kredensial OLT jadi tersimpan plain-text) |
| `SEED_ADMIN_PASSWORD` | Password admin pertama, minimal 8 karakter. Ganti lagi setelah login pertama |
| `DATABASE_URL` | Samakan password-nya dengan `POSTGRES_PASSWORD` di atas |

Yang boleh dibiarkan apa adanya untuk instalasi pertama:

- `HTTP_PORT=80` (ubah ke mis. `8080` kalau port 80 sudah dipakai aplikasi lain)
- `BRAND_APP_NAME=Pantau` / `BRAND_COMPANY_NAME=Pantau` (ganti kalau mau merek lain)
- `BRAND_LOGO_URL=` (kosongkan dulu; isi URL logo kalau sudah punya — lihat `docs/white-label.md`)
- `CORS_ORIGINS` (tambahkan domain publik instalasi ini kalau nanti diakses lewat domain)

> **Telegram TIDAK diisi di `.env`.** Token bot + chat id diisi lewat
> Settings > Telegram di UI setelah login pertama (tersimpan
> terenkripsi di database).

Simpan (Ctrl+O, Enter, Ctrl+X di nano), lalu pastikan tidak ada lagi
kata `CHANGEME` yang tersisa:

```bash
grep -c CHANGEME .env   # harus 0
```

---

## 5. Build & jalankan

```bash
docker compose up -d --build
```

Build pertama mengunduh image + install dependensi — sekitar **5–10 menit**
tergantung kecepatan internet. Tunggu sampai selesai, lalu cek status:

```bash
docker compose ps
```

Semua service harus `healthy` / `running`:

| Service | Peran | Port (host) |
|---|---|---|
| `pantau-db-1` | Postgres 16 (data di volume `pgdata`) | — (internal) |
| `pantau-backend-1` | FastAPI :8100 + migrasi otomatis + seed admin | — (internal) |
| `pantau-frontend-1` | Next.js :3100 | — (internal) |
| `pantau-nginx-1` | nginx, satu-satunya pintu masuk | **80** (`$HTTP_PORT`) |

Hanya nginx yang terekspos ke internet. Database dan backend tidak bisa
diakses langsung dari luar — sesuai desain keamanan produksi.

---

## 6. Verifikasi

```bash
# Backend sehat + nama aplikasi benar
curl http://localhost/health
# -> {"status":"ok","app":"Pantau"}

# Branding yang aktif
curl http://localhost/api/branding
# -> {"app_name":"Pantau","company_name":"Pantau","tagline":"Monitoring OLT & GPON","logo_url":""}

# Halaman login bisa dibuka
curl -s -o /dev/null -w "%{http_code}\n" http://localhost/login
# -> 200
```

Lalu buka di browser: `http://<IP-server>/` (atau domainnya).
Judul tab harus **"Pantau — OLT Monitoring"**.

Kalau ada service yang tidak `healthy`, lihat log-nya:

```bash
docker compose logs -f backend     # Ctrl+C untuk keluar
docker compose logs -f frontend
docker compose logs -f db
```

---

## 7. Setelah login pertama

1. **Login** dengan `SEED_ADMIN_USERNAME` / `SEED_ADMIN_PASSWORD` dari `.env`.
2. **Ganti password admin** — Settings > Ganti Password. (Jangan pakai
   password seed untuk pemakaian sehari-hari.)
3. **(Opsional) Tambah akun NOC** — Settings > Pengguna > Tambah Pengguna.
   Peran Viewer hanya bisa melihat, tidak bisa mengubah.
4. **(Opsional) Telegram** — Settings > Telegram: isi token bot + chat id,
   lalu tekan "Kirim Pesan Uji". Alarm OLT akan masuk ke grup Telegram ini.
5. **Tambah OLT pertama** — Settings > Tambah OLT: isi nama, IP, vendor,
   dan kredensial SSH/Telnet/Web OLT. Setelah tersimpan, polling berjalan
   otomatis (interval 60 detik) dan OLT muncul di dashboard.
6. **Wallboard TV** — buka `/view` di browser TV/monitor NOC untuk mode
   layar penuh (status OLT, alarm aktif, banner saat ada ONU putus).

---

## 8. Operasional sehari-hari

```bash
# Lihat log (semua service / satu service)
docker compose logs -f
docker compose logs -f backend

# Restart satu / semua service
docker compose restart backend
docker compose restart

# Stop (data TETAP ada di volume pgdata)
docker compose stop
docker compose start

# Update ke versi terbaru (migrasi DB jalan otomatis saat backend start)
git pull
docker compose up -d --build

# Cek pemakaian disk volume
docker volume ls | grep pantau
```

### Backup database

```bash
# Backup (ganti `pantau` dengan POSTGRES_USER/DB kalau diubah)
docker compose exec -T db pg_dump -U pantau pantau > backup-$(date +%F).sql

# Restore (hati-hati: menimpa data yang ada)
cat backup-2026-11-30.sql | docker compose exec -T db psql -U pantau pantau
```

### Ganti merek (white-label) belakangan

Merek adalah konfigurasi, bukan kode — lihat `docs/white-label.md`.
Singkatnya: ubah `BRAND_*` di `.env`, lalu rebuild frontend +
restart backend:

```bash
nano .env            # ubah BRAND_APP_NAME, BRAND_COMPANY_NAME, BRAND_LOGO_URL
docker compose up -d --build frontend
docker compose restart backend
```

(Judul tab statis dibakar saat build frontend, jadi rebuild frontend
wajib; isi halaman dikoreksi otomatis via `/api/branding`.)

---

## 9. HTTPS (opsional, disarankan untuk produksi)

Compose ini hanya melayani HTTP di port 80 — sengaja, supaya instalasi
awal sesederhana mungkin. Untuk HTTPS, pilih salah satu:

- **Cloudflare Tunnel / proxy** — paling mudah: arahkan domain ke server
  lewat Cloudflare, aktifkan proxy (awan oranye). Tidak perlu ubah apa pun
  di server.
- **Certbot di host** — install nginx + certbot di host, jadikan reverse
  proxy ke `http://127.0.0.1:80` dengan sertifikat Let's Encrypt.
- **Ubah `HTTP_PORT`** — kalau port 80 dipakai reverse proxy lain di host
  yang sama, set `HTTP_PORT=8080` di `.env` lalu proxy dari host ke
  `127.0.0.1:8080`.

> **Penting — cookie login:** kalau instalasi ini sudah diakses lewat
> HTTPS, ubah `COOKIE_SECURE=true` di `.env` lalu `docker compose restart backend`.
> Cookie sesi (`jm_token`) harus Secure di HTTPS. Sebaliknya, instalasi HTTP
> harus `COOKIE_SECURE=false` (default di `.env.example`) — kalau true di
> HTTP, browser menolak cookie dan login gagal diam-diam (dashboard kembali
> ke halaman login tanpa pesan error).

---

## 10. Troubleshooting

| Gejala | Penyebab umum & perbaikan |
|---|---|
| `docker compose up` gagal: `POSTGRES_PASSWORD belum diset` | `.env` belum dibuat / masih ada nilai kosong. `cp .env.example .env` lalu isi. |
| Backend restart terus / `SECRET_KEY belum diset` | `SECRET_KEY` masih nilai default / kosong. Generate baru (lihat Bagian 4) lalu `docker compose up -d backend`. |
| Backend log: `Postgres tidak menjawab` | Service `db` belum sehat. `docker compose ps`, `docker compose logs db`. Pastikan `POSTGRES_PASSWORD` di `.env` sama dengan yang di `DATABASE_URL` dan tidak mengandung karakter spesial. |
| `port 80 already allocated` | Port 80 dipakai aplikasi lain. Set `HTTP_PORT=8080` di `.env`, lalu `docker compose up -d`. |
| Build frontend gagal (npm / font) | Butuh internet saat build (npm registry + Google Fonts). Pastikan server bisa keluar ke internet. Ulangi `docker compose up -d --build`. |
| Halaman tampil tapi merek masih JOGO-MON | `BRAND_*` diubah setelah build. Rebuild: `docker compose up -d --build frontend` + `docker compose restart backend`. |
| Lupa password admin | Tidak ada reset lewat CLI — buat admin baru lewat database TIDAK disarankan. Jaga baik-baik password seed; ganti berkala via Settings. |
| `docker compose down` lalu data hilang | `down` biasa TIDAK menghapus volume. Yang menghapus data adalah `down -v`. Jangan pakai `-v` kecuali memang mau reset total. |

Kalau mentok, sertakan output ini saat minta bantuan:
`docker compose ps` + `docker compose logs --tail=50 backend frontend db`.

---

## 11. Yang TIDAK termasuk

- **Redis** — `config.py` punya default `REDIS_URL`, tapi tidak ada kode
  yang memakai Redis saat ini. Tidak perlu install Redis.
- **HTTPS otomatis** — lihat Bagian 9.
- **Multi-server / HA** — instalasi ini single-server (cukup untuk
  5–30 OLT). Untuk skala lebih besar, hubungi penyedia.

---

*Terakhir diperbarui: 30 Nov 2026 — Fase 1 (installer Docker).*
