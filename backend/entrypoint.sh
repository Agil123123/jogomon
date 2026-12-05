#!/bin/sh
# Entrypoint backend JOGO-MON / Pantau.
# 1. Tunggu Postgres siap (DB adalah service terpisah di compose).
# 2. Siapkan skema database:
#    - DB baru/kosong: tabel dibuat dari model via init_db() (create_all),
#      lalu `alembic stamp head` supaya migrasi berikutnya jalan
#      incremental. Migrasi baseline 5053f5a394ee KOSONG (tidak membuat
#      tabel apa pun), jadi `alembic upgrade head` di DB kosong PASTI
#      gagal di migrasi add_column pertama (relation "onus" does not
#      exist) — jangan pakai upgrade head untuk DB baru.
#    - DB lama: `alembic upgrade head` (upgrade incremental seperti biasa).
#    - Setelah langkah ini, create_all() di lifespan backend jadi no-op.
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

echo "[entrypoint] menyiapkan skema database..."
python3 - <<'PY'
import asyncio
import subprocess
import sys

sys.path.insert(0, "/app")

import sqlalchemy as sa

from app.database import engine, init_db


async def main() -> None:
    # Apakah DB ini sudah punya schema? Dicek SEBELUM init_db(),
    # karena init_db() sendiri yang membuat tabel kalau belum ada.
    async with engine.begin() as conn:
        result = await conn.execute(
            sa.text(
                "SELECT EXISTS ("
                "  SELECT FROM information_schema.tables "
                "  WHERE table_name = 'users'"
                ")"
            )
        )
        had_users = bool(result.scalar())

    await init_db()

    if had_users:
        print("[entrypoint] DB sudah ada — upgrade incremental (alembic upgrade head)")
        subprocess.run(["alembic", "upgrade", "head"], check=True)
    else:
        print("[entrypoint] DB baru — schema dari create_all, tandai head (alembic stamp head)")
        subprocess.run(["alembic", "stamp", "head"], check=True)


asyncio.run(main())
PY

echo "[entrypoint] menjalankan backend..."
exec uvicorn app.main:app --host 0.0.0.0 --port 8100 --workers 1 --log-level info
