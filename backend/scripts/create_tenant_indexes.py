"""Buat index tenant_id 4 tabel besar secara CONCURRENTLY (idempoten).

Bagian SaaS Tahap B langkah 1 (migrasi 20261212_a1b2c3d4e5f6): index
tabel kecil-menengah dibuat di migrasi; 4 tabel besar dibuat di sini,
di luar transaksi migrasi, supaya tidak memblokir polling:

- onu_optical_history: komposit (tenant_id, onu_id, timestamp)
- polling_logs / traffic_history / alarms: (tenant_id)

Jalankan sesudah `alembic upgrade head`:
    python scripts/create_tenant_indexes.py
Aman diulang (IF NOT EXISTS). CREATE INDEX CONCURRENTLY tidak memblokir
tulis, tapi di tabel 72 jt baris bisa berjalan beberapa menit.
"""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import create_async_engine

from app.config import settings

INDEXES = [
    (
        "ix_onu_optical_history_tenant_onu_ts",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS"
        " ix_onu_optical_history_tenant_onu_ts"
        " ON onu_optical_history (tenant_id, onu_id, timestamp)",
    ),
    (
        "ix_polling_logs_tenant_id",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_polling_logs_tenant_id"
        " ON polling_logs (tenant_id)",
    ),
    (
        "ix_traffic_history_tenant_id",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_traffic_history_tenant_id"
        " ON traffic_history (tenant_id)",
    ),
    (
        "ix_alarms_tenant_id",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_alarms_tenant_id"
        " ON alarms (tenant_id)",
    ),
]


async def main() -> None:
    # AUTOCOMMIT wajib untuk CREATE INDEX CONCURRENTLY. statement_timeout
    # dimatikan: index tabel raksasa sah berjalan >60 detik (timeout
    # default engine aplikasi tidak dipakai di sini).
    engine = create_async_engine(
        settings.database_url,
        isolation_level="AUTOCOMMIT",
        connect_args={"server_settings": {"statement_timeout": "0"}},
    )
    async with engine.connect() as conn:
        for name, ddl in INDEXES:
            started = time.monotonic()
            await conn.execute(sa.text(ddl))
            print(f"{name}: ok ({time.monotonic() - started:.1f} dtk)", flush=True)
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
