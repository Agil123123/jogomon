"""Seed tenancy SaaS Tahap B langkah 1: plans + tenant bawaan.

Idempoten — aman dipanggil tiap startup (fresh install maupun DB lama).
UUID tetap supaya migrasi Alembic dan seed runtime selalu menunjuk baris
yang sama. Harga/batas sesuai keputusan user 12 Des 2026 (penetration):
Starter Rp249rb (5 OLT/500 ONU, retensi optik 30 hari), Growth Rp999rb
(20/3.000, 90 hari), Scale Rp1,99jt (tanpa batas, 90 hari).

Tenant bawaan slug "default" adalah tenant instalasi self-hosted ini;
namanya dari env BRAND_COMPANY_NAME kalau disetel, selain itu "Default".
Plan tenant bawaan Scale supaya batas paket tidak pernah mengunci
instalasi yang sudah jalan (enforcement batas baru langkah 7).
"""

from __future__ import annotations

import os
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import async_session, bypass_rls_context
from app.models import DEFAULT_TENANT_ID, Plan, Tenant, TenantStatus

# UUID tetap plans (selaras migrasi 20261212_a1b2c3d4e5f6).
PLAN_STARTER_ID = uuid.UUID("00000000-0000-4000-8000-000000000011")
PLAN_GROWTH_ID = uuid.UUID("00000000-0000-4000-8000-000000000012")
PLAN_SCALE_ID = uuid.UUID("00000000-0000-4000-8000-000000000013")

PLANS_SEED = [
    # (id, name, max_olt, max_onu, price_monthly_idr, optical_retention_days)
    (PLAN_STARTER_ID, "Starter", 5, 500, 249_000, 30),
    (PLAN_GROWTH_ID, "Growth", 20, 3000, 999_000, 90),
    (PLAN_SCALE_ID, "Scale", None, None, 1_990_000, 90),
]


async def seed_tenancy(db: AsyncSession) -> None:
    """Pastikan 3 plans + tenant bawaan ada. Tidak menimpa baris yang ada."""
    existing_plans = set(
        (await db.execute(select(Plan.id))).scalars().all()
    )
    for plan_id, name, max_olt, max_onu, price, retention in PLANS_SEED:
        if plan_id not in existing_plans:
            db.add(
                Plan(
                    id=plan_id,
                    name=name,
                    max_olt=max_olt,
                    max_onu=max_onu,
                    price_monthly_idr=price,
                    optical_retention_days=retention,
                )
            )

    tenant = await db.get(Tenant, DEFAULT_TENANT_ID)
    if tenant is None:
        db.add(
            Tenant(
                id=DEFAULT_TENANT_ID,
                slug="default",
                name=os.environ.get("BRAND_COMPANY_NAME") or "Default",
                status=TenantStatus.ACTIVE,
                plan_id=PLAN_SCALE_ID,
            )
        )
    await db.commit()


# Status tenant yang OLT-nya tetap dipolling/job. read_only = polling
# berhenti (desain §5), suspended/cancelled = mati. Enforcement billing
# penuh langkah 7; di sini job hanya menghormati status yang ada.
JOB_ACTIVE_STATUSES = (
    TenantStatus.TRIAL,
    TenantStatus.ACTIVE,
    TenantStatus.PAST_DUE,
)


async def list_job_tenant_ids() -> list[uuid.UUID]:
    """ID tenant yang job background-nya jalan, urut dibuat.

    Jalur internal tepercaya (scheduler): membaca tabel tenants (tidak
    di-RLS) — bypass dipasang eksplisit supaya jelas ini lintas tenant
    yang disengaja, bukan kebocoran context.
    """
    with bypass_rls_context():
        async with async_session() as db:
            rows = (
                await db.execute(
                    select(Tenant.id)
                    .where(Tenant.status.in_(JOB_ACTIVE_STATUSES))
                    .order_by(Tenant.created_at, Tenant.slug)
                )
            ).scalars().all()
    return list(rows)
