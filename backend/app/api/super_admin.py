"""Panel super-admin SaaS (Tahap B langkah 6).

Hanya role super_admin (operator platform). Semua mutasi + login-as
dicatat ke super_admin_audit; password tidak pernah masuk log/audit.
Query lintas tenant memakai bypass internal eksplisit — jalur ini
memang platform-level dan sudah digerbang require_super_admin.
"""

from __future__ import annotations

import logging
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import apply_tenant_context, bypass_rls_context, get_db
from app.models import (
    OLT,
    ONU,
    AutoApplyConfig,
    AutoNamingConfig,
    Plan,
    PollingInterval,
    SuperAdminAudit,
    TelegramConfig,
    Tenant,
    TenantStatus,
    Threshold,
    User,
    UserRole,
)
from app.schemas import UserOut
from app.services.auth import (
    AUTH_COOKIE_NAME,
    SuperAdminUser,
    create_impersonation_token,
    hash_password,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/super-admin", tags=["super-admin"])
DB = Annotated[AsyncSession, Depends(get_db)]

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}[a-z0-9]$")


class TenantCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    slug: str = Field(min_length=3, max_length=64)
    plan: str = Field(default="Starter", max_length=64)
    admin_email: str = Field(min_length=3, max_length=255)
    admin_username: str = Field(default="admin", min_length=1, max_length=64)
    admin_password: str = Field(min_length=8, max_length=200)
    trial_days: int = Field(default=14, ge=0, le=365)


class TenantPatch(BaseModel):
    status: TenantStatus | None = None
    plan: str | None = Field(default=None, max_length=64)
    name: str | None = Field(default=None, min_length=1, max_length=255)


class ResetPassword(BaseModel):
    password: str = Field(min_length=8, max_length=200)
    user_id: uuid.UUID | None = None


def _audit(
    db: AsyncSession,
    actor: User,
    action: str,
    tenant_id: uuid.UUID | None,
    detail: dict[str, Any] | None = None,
) -> None:
    db.add(
        SuperAdminAudit(
            actor_user_id=actor.id,
            actor_email=actor.email or actor.username,
            tenant_id=tenant_id,
            action=action,
            detail=detail or {},
        )
    )


async def _tenant_out(db: AsyncSession, tenant: Tenant) -> dict[str, Any]:
    plan = await db.get(Plan, tenant.plan_id) if tenant.plan_id else None
    counts = {}
    for label, model in (("olt_count", OLT), ("onu_count", ONU), ("user_count", User)):
        counts[label] = (
            await db.scalar(
                select(func.count()).select_from(model).where(model.tenant_id == tenant.id)
            )
        ) or 0
    return {
        "id": str(tenant.id),
        "slug": tenant.slug,
        "name": tenant.name,
        "status": tenant.status.value,
        "plan": plan.name if plan else None,
        "plan_id": str(tenant.plan_id) if tenant.plan_id else None,
        "trial_ends_at": tenant.trial_ends_at.isoformat() if tenant.trial_ends_at else None,
        "created_at": tenant.created_at.isoformat() if tenant.created_at else None,
        **counts,
    }


async def _get_tenant(db: AsyncSession, tenant_id: uuid.UUID) -> Tenant:
    tenant = await db.get(Tenant, tenant_id)
    if tenant is None:
        raise HTTPException(status_code=404, detail="Tenant tidak ditemukan")
    return tenant


async def _get_plan(db: AsyncSession, name: str) -> Plan:
    plan = (
        await db.execute(select(Plan).where(func.lower(Plan.name) == name.strip().lower()))
    ).scalar_one_or_none()
    if plan is None:
        raise HTTPException(status_code=400, detail=f"Plan '{name}' tidak dikenal")
    return plan


@router.get("/plans")
async def list_plans(db: DB, actor: SuperAdminUser) -> list[dict[str, Any]]:
    with bypass_rls_context():
        await apply_tenant_context(db)
        plans = (await db.execute(select(Plan).order_by(Plan.price_monthly_idr))).scalars().all()
    return [
        {
            "id": str(p.id),
            "name": p.name,
            "max_olt": p.max_olt,
            "max_onu": p.max_onu,
            "price_monthly_idr": p.price_monthly_idr,
            "optical_retention_days": p.optical_retention_days,
        }
        for p in plans
    ]


@router.get("/tenants")
async def list_tenants(db: DB, actor: SuperAdminUser) -> list[dict[str, Any]]:
    with bypass_rls_context():
        await apply_tenant_context(db)
        tenants = (
            (await db.execute(select(Tenant).order_by(Tenant.created_at, Tenant.slug)))
            .scalars()
            .all()
        )
        return [await _tenant_out(db, t) for t in tenants]


@router.post("/tenants", status_code=status.HTTP_201_CREATED)
async def create_tenant(payload: TenantCreate, db: DB, actor: SuperAdminUser) -> dict[str, Any]:
    slug = payload.slug.strip().lower()
    if not SLUG_RE.match(slug):
        raise HTTPException(
            status_code=400,
            detail="Slug harus huruf kecil/angka/strip, 3-64 karakter",
        )
    email = payload.admin_email.strip().lower()
    if "@" not in email:
        raise HTTPException(status_code=400, detail="Email admin tidak valid")
    with bypass_rls_context():
        await apply_tenant_context(db)
        if (await db.execute(select(Tenant.id).where(Tenant.slug == slug))).first():
            raise HTTPException(status_code=400, detail="Slug sudah dipakai")
        if (await db.execute(select(User.id).where(User.email == email))).first():
            raise HTTPException(status_code=400, detail="Email sudah dipakai")
        plan = await _get_plan(db, payload.plan)
        tenant = Tenant(
            slug=slug,
            name=payload.name.strip(),
            status=TenantStatus.TRIAL,
            plan_id=plan.id,
            trial_ends_at=datetime.now(timezone.utc) + timedelta(days=payload.trial_days),
        )
        db.add(tenant)
        await db.flush()
        admin = User(
            tenant_id=tenant.id,
            username=payload.admin_username.strip(),
            email=email,
            password_hash=hash_password(payload.admin_password),
            role=UserRole.ADMIN,
        )
        db.add(admin)
        # Config per tenant default: tenant baru langsung bisa login dan
        # dashboard/settings tidak 500 karena baris singleton kosong.
        for model in (
            Threshold,
            PollingInterval,
            TelegramConfig,
            AutoNamingConfig,
            AutoApplyConfig,
        ):
            db.add(model(tenant_id=tenant.id))
        _audit(
            db,
            actor,
            "tenant.create",
            tenant.id,
            {"slug": slug, "plan": plan.name, "admin_email": email,
             "trial_days": payload.trial_days},
        )
        await db.commit()
        await db.refresh(tenant)
        out = await _tenant_out(db, tenant)
    logger.info("Tenant SaaS dibuat: %s oleh %s", slug, actor.username)
    return out


@router.patch("/tenants/{tenant_id}")
async def patch_tenant(
    tenant_id: uuid.UUID, payload: TenantPatch, db: DB, actor: SuperAdminUser
) -> dict[str, Any]:
    with bypass_rls_context():
        await apply_tenant_context(db)
        tenant = await _get_tenant(db, tenant_id)
        changes: dict[str, Any] = {}
        if payload.status is not None and payload.status is not tenant.status:
            changes["status"] = {"from": tenant.status.value, "to": payload.status.value}
            tenant.status = payload.status
        if payload.plan is not None:
            plan = await _get_plan(db, payload.plan)
            if plan.id != tenant.plan_id:
                changes["plan"] = {"to": plan.name}
                tenant.plan_id = plan.id
        if payload.name is not None and payload.name.strip() != tenant.name:
            changes["name"] = {"from": tenant.name, "to": payload.name.strip()}
            tenant.name = payload.name.strip()
        if changes:
            _audit(db, actor, "tenant.update", tenant.id, changes)
            await db.commit()
            await db.refresh(tenant)
        return await _tenant_out(db, tenant)


@router.post("/tenants/{tenant_id}/reset-admin-password")
async def reset_admin_password(
    tenant_id: uuid.UUID, payload: ResetPassword, db: DB, actor: SuperAdminUser
) -> dict[str, Any]:
    with bypass_rls_context():
        await apply_tenant_context(db)
        tenant = await _get_tenant(db, tenant_id)
        stmt = select(User).where(
            User.tenant_id == tenant.id, User.role == UserRole.ADMIN
        )
        if payload.user_id is not None:
            stmt = stmt.where(User.id == payload.user_id)
        target = (await db.execute(stmt.order_by(User.created_at))).scalars().first()
        if target is None:
            raise HTTPException(status_code=404, detail="Admin tenant tidak ditemukan")
        target.password_hash = hash_password(payload.password)
        _audit(
            db, actor, "tenant.reset_admin_password", tenant.id,
            {"user_id": str(target.id), "username": target.username},
        )
        await db.commit()
    logger.info("Password admin tenant %s direset oleh %s", tenant.slug, actor.username)
    return {"success": True, "message": f"Password admin {tenant.slug} direset"}


@router.post("/tenants/{tenant_id}/impersonate")
async def impersonate(
    tenant_id: uuid.UUID, db: DB, actor: SuperAdminUser, response: Response
) -> dict[str, Any]:
    """Login-as admin tenant target (support), token maks 15 menit.

    Cookie sesi diganti token impersonasi; super-admin login ulang
    sesudah selesai. Pembuatan token diaudit.
    """
    with bypass_rls_context():
        await apply_tenant_context(db)
        tenant = await _get_tenant(db, tenant_id)
        target = (
            await db.execute(
                select(User)
                .where(
                    User.tenant_id == tenant.id,
                    User.role == UserRole.ADMIN,
                    User.is_active.is_(True),
                )
                .order_by(User.created_at)
            )
        ).scalars().first()
        if target is None:
            raise HTTPException(status_code=404, detail="Admin tenant tidak ditemukan")
        _audit(
            db, actor, "tenant.impersonate", tenant.id,
            {"user_id": str(target.id), "username": target.username,
             "expires_minutes": 15},
        )
        await db.commit()
    token = create_impersonation_token(target, actor)
    response.set_cookie(
        key=AUTH_COOKIE_NAME,
        value=token,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        max_age=15 * 60,
        path="/",
    )
    out = UserOut.model_validate(target)
    out.impersonated_by = actor.email or actor.username
    logger.info("Impersonasi tenant %s oleh %s", tenant.slug, actor.username)
    return {
        "success": True,
        "tenant_slug": tenant.slug,
        "expires_minutes": 15,
        "user": out.model_dump(mode="json"),
    }


@router.get("/audit")
async def list_audit(
    db: DB, actor: SuperAdminUser, limit: int = 100
) -> list[dict[str, Any]]:
    limit = max(1, min(limit, 500))
    with bypass_rls_context():
        await apply_tenant_context(db)
        rows = (
            (
                await db.execute(
                    select(SuperAdminAudit)
                    .order_by(SuperAdminAudit.created_at.desc())
                    .limit(limit)
                )
            )
            .scalars()
            .all()
        )
    return [
        {
            "id": str(r.id),
            "actor_email": r.actor_email,
            "tenant_id": str(r.tenant_id) if r.tenant_id else None,
            "action": r.action,
            "detail": r.detail or {},
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]
