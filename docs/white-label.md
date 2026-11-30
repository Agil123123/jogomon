# White-Label — Mengganti Merek JOGO-MON untuk Instalasi Baru

JOGO-MON adalah **white-label**: nama aplikasi, nama perusahaan, tagline,
dan logo **dibaca dari konfigurasi**, bukan hardcode. Satu repo, satu kode —
tiap instalasi hanya berbeda di konfigurasi.

Instalasi produksi Joglonet **tetap memakai merek JOGO-MON / Joglonet**
(default). Merek lain hanya berlaku di instalasi yang secara eksplisit
mengeset variabel di bawah ini.

## Variabel yang mengatur merek

| Variabel | Default | Keterangan |
|---|---|---|
| `BRAND_APP_NAME` | `JOGO-MON` | Nama aplikasi (Sidebar, judul tab, halaman login, preview Telegram) |
| `BRAND_COMPANY_NAME` | `Joglonet` | Nama perusahaan (subtitle dashboard, footer login, badge LIVE) |
| `BRAND_TAGLINE` | *(kosong)* | Tagline kustom (opsional; saat ini diekspos via API untuk pemakaian mendatang — UI memakai teks generik dari i18n kalau kosong) |
| `BRAND_LOGO_URL` | *(kosong)* | URL logo kustom (PNG/JPG/SVG, harus bisa diakses publik). Kosong = memakai `/logo.png` bawaan |

Cara kerja: backend membaca variabel ini saat start (`backend/app/config.py`
→ `Settings`), lalu mengeksposnya lewat endpoint publik
`GET /api/branding` (tanpa login). Frontend (`frontend/lib/branding.ts`)
mengambilnya sekali saat aplikasi dimuat dan mengganti semua teks bermerek
di UI. Kalau fetch gagal, UI memakai merek default JOGO-MON/Joglonet.

## Contoh: instalasi baru bermerek "Pantau"

Set di environment backend (systemd `Environment=` atau file `.env` di root
repo), lalu restart backend:

```ini
BRAND_APP_NAME=Pantau
BRAND_COMPANY_NAME=Pantau
BRAND_TAGLINE=Monitoring OLT & GPON
BRAND_LOGO_URL=https://contoh-domain-anda/logo.png
```

Kemudian build ulang frontend (judul tab browser diambil saat build) dan
restart frontend:

```bash
cd /opt/jogomon/frontend && npm run build
sudo systemctl restart jogomon-frontend
```

Periksa hasilnya:

```bash
curl http://127.0.0.1:8100/api/branding
# {"app_name":"Pantau","company_name":"Pantau","tagline":"Monitoring OLT & GPON","logo_url":"https://contoh-domain-anda/logo.png"}
```

Buka halaman login — judul, logo, dan footer harus menampilkan "Pantau".
Judul tab browser juga ikut berubah (saat build mengambil dari backend;
kalau build sempat memakai fallback, tab tetap diperbaiki saat runtime oleh
`lib/branding.ts`).

## Catatan

- **Logo kustom** dirender sebagai `<img>` biasa (bukan `next/image`),
  jadi tidak butuh `remotePatterns` di `next.config`. Pastikan URL-nya
  bisa diakses dari browser pelanggan (HTTPS, CORS tidak menghalangi
  `<img>`). Ukuran yang disarankan: persegi, 64×64 px ke atas.
- **Judul tab (metadata):** `frontend/app/layout.tsx` mengambil merek dari
  backend saat build (`http://127.0.0.1:8100/api/branding`, timeout 1,5
  detik, fallback JOGO-MON). Kalau backend ada di host lain, set
  `BRANDING_API_URL=http://<host-backend>:8100` saat build. Urutan yang
  benar: set env brand → start/restart backend → build frontend →
  restart frontend.
- **Produksi Joglonet jangan diubah:** `BRAND_APP_NAME` / `BRAND_COMPANY_NAME`
  di `jogomon-backend.service` sengaja diset eksplisit ke JOGO-MON /
  Joglonet (belt and suspenders — default kode pun sudah sama). Jangan
  pernah mengeset `Pantau` (atau merek lain) di service produksi.
- **Pesan Telegram:** pesan uji koneksi memakai nama aplikasi dari
  konfigurasi (`backend/app/services/telegram.py`), jadi ikut berganti
  merek secara otomatis.
- Nama repo, path API (`/api/...`), nama class CSS, dan identifier kode
  **tidak** ikut berganti — hanya teks yang terlihat pengguna.
