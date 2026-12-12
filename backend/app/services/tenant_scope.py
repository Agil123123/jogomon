"""Scoping tenant eksplisit untuk jalur request (SaaS Tahap B langkah 3).

Satu pola untuk semua endpoint/service yang dipanggil endpoint:

- ``scope(stmt, Model, ...)`` menambah ``Model.tenant_id == <context>``
  untuk tiap model tenant yang disebut. Context HANYA diisi dari user
  terautentikasi (lihat ``app.services.auth.get_current_user``), tidak
  pernah dari header/body client.
- ``scoped_get(db, Model, id)`` pengganti ``db.get`` di jalur request:
  baris milik tenant lain terbaca sebagai tidak ada (endpoint membalas
  404, bukan 403 — keberadaan data tenant lain tidak dibocorkan).
- ``stamp(obj)`` memasang tenant_id context ke baris baru; tenant_id
  kiriman client tidak pernah dipakai (schema create tidak menerimanya,
  dan stamp menimpa apa pun yang terlanjur terpasang).
- ``require_tenant_id()`` fail-closed: jalur request tanpa context
  adalah bug pemrograman, bukan alasan membaca lintas tenant.

Job background (poller/pruning/recon/auto-naming) BELUM memakai helper
ini — itu langkah 4. Service bersama yang juga dipanggil background
(config singleton, telegram, optical) menerima ``tenant_id`` opsional
dan jatuh ke context lalu tenant bawaan, supaya perilaku background
tidak berubah di langkah ini.
"""

from __future__ import annotations

import uuid
from typing import Any, TypeVar

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_tenant_context

T = TypeVar("T")


def require_tenant_id() -> uuid.UUID:
    """Tenant aktif request; raise bila tidak ada (fail-closed)."""
    tenant_id = get_tenant_context()
    if tenant_id is None:
        raise RuntimeError(
            "Context tenant kosong di jalur request — endpoint harus "
            "bergantung pada get_current_user sebelum query tenant."
        )
    return tenant_id


def scope(stmt: Select, *models: Any) -> Select:
    """Filter ``tenant_id`` context untuk tiap model yang disebut.

    Sebut SEMUA model tenant yang ikut FROM/JOIN query supaya join tidak
    bisa menarik baris tenant lain walau tabel utamanya sudah terfilter.
    """
    tenant_id = require_tenant_id()
    for model in models:
        stmt = stmt.where(model.tenant_id == tenant_id)
    return stmt


def tenant_conditions(*models: Any) -> list:
    """Kondisi tenant sebagai list, untuk query yang dibangun dari
    daftar kondisi (mis. ``where(*conds)`` di service SLA/traffic)."""
    tenant_id = require_tenant_id()
    return [model.tenant_id == tenant_id for model in models]


async def scoped_get(db: AsyncSession, model: type[T], row_id: uuid.UUID) -> T | None:
    """Ambil satu baris by PK HANYA bila milik tenant context."""
    stmt = scope(select(model).where(model.id == row_id), model)  # type: ignore[attr-defined]
    return (await db.execute(stmt)).scalar_one_or_none()


def stamp(obj: T) -> T:
    """Pasang tenant_id context ke objek baru (timpa kiriman client)."""
    obj.tenant_id = require_tenant_id()  # type: ignore[attr-defined]
    return obj
