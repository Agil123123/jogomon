"""DB-backed config for the scheduled auto-apply toggles (singleton row).

Satu-satunya sumber kebenaran sesudah seeding pertama — mengikuti pola
`app/services/auto_naming_config.py` (singleton row, seed dari env var
saat pertama dibaca, toggle di Settings memperbarui baris tanpa restart).

Dua saklar yang diatur di sini:
- `name_recon_auto_apply`: loop rekonsiliasi nama (6 jam) boleh UPDATE
  nama di DB (bukan dry-run). Tidak mengubah perangkat.
- `pruning_auto_apply`: loop pruning (1 jam) boleh DELETE baris ONU
  stale dari DB (bukan dry-run).

Env var HANYA seed awal (sekali, saat baris belum ada):
- ONU_NAME_RECON_AUTO_APPLY -> name_recon_auto_apply
- ONU_PRUNE_AUTO_APPLY -> pruning_auto_apply
Bila env var tidak disetel, default kode = False (dry-run saja).
Menghapus env var sesudah seeding TIDAK mengubah nilai DB.

Loop terjadwal (scheduler) membaca baris ini TIAP SIKLUS dan menerjemahkan
nilainya menjadi flag `--apply` untuk subprocess — subprocess tidak pernah
membaca env var untuk keputusan apply. Bila DB tidak bisa dibaca, loop
fail-closed ke dry-run (False), tidak pernah apply.
"""

from __future__ import annotations

import logging
import os

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import async_session
from app.models import AutoApplyConfig
from app.database import get_tenant_context
from app.models import DEFAULT_TENANT_ID

logger = logging.getLogger(__name__)

# Kunci yang dipakai scheduler (bukan nama kolom, supaya pemanggil tidak
# perlu tahu skema tabel).
KEY_NAME_RECON = "name_recon"
KEY_PRUNING = "pruning"

_ENV_BY_KEY = {
    KEY_NAME_RECON: "ONU_NAME_RECON_AUTO_APPLY",
    KEY_PRUNING: "ONU_PRUNE_AUTO_APPLY",
}

_COLUMN_BY_KEY = {
    KEY_NAME_RECON: "name_recon_auto_apply",
    KEY_PRUNING: "pruning_auto_apply",
}


def env_flag(name: str, default: bool = False) -> bool:
    """Parse env var boolean ("1"/"true"/"yes"/"on", case-insensitive).

    Fungsi murni (tanpa DB) supaya bisa di-unit-test langsung.
    """
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")



def _tenant_id(tenant_id=None):
    """Request: context user; background: tenant bawaan (langkah 4)."""
    return tenant_id or get_tenant_context() or DEFAULT_TENANT_ID

async def get_or_create_config(db: AsyncSession, tenant_id=None) -> AutoApplyConfig:
    """Singleton row; dibuat dengan nilai awal dari env var (seed sekali)."""
    tid = _tenant_id(tenant_id)
    row = (
        await db.execute(
            select(AutoApplyConfig).where(AutoApplyConfig.tenant_id == tid).limit(1)
        )
    ).scalar_one_or_none()
    if row is None:
        row = AutoApplyConfig(
            tenant_id=tid,
            name_recon_auto_apply=env_flag(
                _ENV_BY_KEY[KEY_NAME_RECON], False
            ),
            pruning_auto_apply=env_flag(_ENV_BY_KEY[KEY_PRUNING], False),
        )
        db.add(row)
        await db.commit()
        await db.refresh(row)
        logger.info(
            "Baris konfigurasi auto-apply default dibuat "
            "(name_recon=%s, pruning=%s)",
            row.name_recon_auto_apply,
            row.pruning_auto_apply,
        )
    return row


async def get_effective_config(db: AsyncSession, tenant_id=None) -> dict:
    """Nilai efektif kedua toggle (baris DB; seed dari env saat pertama dibaca)."""
    row = await get_or_create_config(db, tenant_id)
    return {
        KEY_NAME_RECON: bool(row.name_recon_auto_apply),
        KEY_PRUNING: bool(row.pruning_auto_apply),
        "updated_at": row.updated_at,
    }


async def get_effective_auto_apply(db: AsyncSession, key: str, tenant_id=None) -> bool:
    """Satu toggle saja. Fail-closed: bila DB tidak bisa dibaca -> False.

    Dipakai scheduler tiap siklus. Key yang tidak dikenal -> False
    (jangan pernah apply atas kunci yang salah ketik).
    """
    if key not in _COLUMN_BY_KEY:
        logger.warning("Auto-apply: kunci tidak dikenal %r -> False", key)
        return False
    try:
        row = await get_or_create_config(db, tenant_id)
        return bool(getattr(row, _COLUMN_BY_KEY[key]))
    except Exception:  # noqa: BLE001 — DB belum siap / tabel belum ada
        logger.warning(
            "Auto-apply: gagal membaca DB untuk %r -> dry-run (False)",
            key,
            exc_info=True,
        )
        return False


async def resolve_auto_apply(key: str, fallback: bool = False, tenant_id=None) -> bool:
    """Baca satu toggle dengan session sendiri (untuk CLI `main()`).

    Fail-closed ke `fallback` (default False) bila DB tidak bisa dibaca.
    """
    if key not in _COLUMN_BY_KEY:
        return False
    try:
        async with async_session() as db:
            return await get_effective_auto_apply(db, key, tenant_id)
    except Exception:  # noqa: BLE001 — fail-closed
        logger.warning(
            "Auto-apply: gagal membuka session DB untuk %r -> fallback %s",
            key,
            fallback,
            exc_info=True,
        )
        return fallback
