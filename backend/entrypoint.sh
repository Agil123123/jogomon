#!/bin/sh
# Entrypoint backend JOGO-MON / Pantau.
# 1. Tunggu Postgres siap (DB adalah service terpisah di compose).
# 2. Jalankan migrasi Alembic (membuat/meng-upgrade skema).
#    - DB kosong: migrasi membuat semua tabel.
#    - DB lama: migrasi meng-upgrade ke head.
#    - Setelah migrasi, create_all() di lifespan backend jadi no-op.
# 3. Jalankan uvicorn (1 worker: scheduler polling di lifespan hanya
#    boleh jalan sekali; tambah worker hanya kalau scheduler dimatikan
#    atau dipindah ke service terpisah).
set -e

echo "[entrypoint] menunggu Postgres..."
python3 - <<'PY'
import os, socket, sys, time, urllib.parse

url = os.environ.get("DATABASE_URL", "")
p = urllib.parse.urlparse(url)
host = p.hostname or "db"
port = p.port or 5432
deadline = time.time() + 90
while True:
    try:
        with socket.create_connection((host, port), timeout=2):
            print(f"[entrypoint] Postgres menjawab di {host}:{port}")
            break
    except OSError:
        if time.time() > deadline:
            print(
                f"[entrypoint] ERROR: Postgres tidak menjawab di {host}:{port} "
                "setelah 90 detik. Cek service db dan DATABASE_URL.",
                file=sys.stderr,
            )
            sys.exit(1)
        time.sleep(1)
PY

echo "[entrypoint] menjalankan migrasi Alembic..."
alembic upgrade head

echo "[entrypoint] menjalankan backend..."
exec uvicorn app.main:app --host 0.0.0.0 --port 8100 --workers 1 --log-level info
