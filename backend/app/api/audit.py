"""Audit trail endpoint for OLT SSH/SNMP polling."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models import OLT, AutoNamingAudit, PollingLog
from app.schemas import AutoNamingAuditOut, PollingLogOut
from app.services.auth import CurrentUser
from app.services.tenant_scope import scope as tenant_scope

router = APIRouter(prefix="/audit", tags=["audit"])
DB = Annotated[AsyncSession, Depends(get_db)]


@router.get("/polling", response_model=list[PollingLogOut])
async def polling_audit(
    db: DB,
    _: CurrentUser,
    olt_id: uuid.UUID | None = Query(default=None),
    protocol: str | None = Query(default=None),
    status: str | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=1000),
) -> list[PollingLogOut]:
    stmt = tenant_scope(
        select(PollingLog, OLT.name, OLT.ip_address)
        .join(OLT, PollingLog.olt_id == OLT.id)
        .order_by(PollingLog.created_at.desc())
        .limit(limit),
        PollingLog, OLT,
    )
    if olt_id:
        stmt = stmt.where(PollingLog.olt_id == olt_id)
    if protocol:
        stmt = stmt.where(PollingLog.protocol == protocol)
    if status:
        stmt = stmt.where(PollingLog.status == status)
    rows = (await db.execute(stmt)).all()
    return [
        PollingLogOut(
            id=log.id,
            olt_id=log.olt_id,
            olt_name=name,
            ip_address=ip,
            protocol=log.protocol.value,
            status=log.status.value,
            error_msg=log.error_msg,
            duration=log.duration,
            onu_count=log.onu_count,
            created_at=log.created_at,
        )
        for log, name, ip in rows
    ]


@router.get("/auto-naming", response_model=list[AutoNamingAuditOut])
async def auto_naming_audit(
    db: DB,
    _: CurrentUser,
    olt_id: uuid.UUID | None = Query(default=None),
    source: str | None = Query(default=None),
    status: str | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=1000),
) -> list[AutoNamingAuditOut]:
    """Audit trail of ONU auto-naming renames (old name -> new name).

    Rows are written best-effort by the poller after each OLT save; the
    OLT name/IP are denormalized on the row so it stays readable even if
    the OLT is later deleted.
    """
    stmt = tenant_scope(
        select(AutoNamingAudit)
        .order_by(AutoNamingAudit.created_at.desc())
        .limit(limit),
        AutoNamingAudit,
    )
    if olt_id:
        stmt = stmt.where(AutoNamingAudit.olt_id == olt_id)
    if source:
        stmt = stmt.where(AutoNamingAudit.source == source)
    if status:
        stmt = stmt.where(AutoNamingAudit.status == status)
    rows = (await db.execute(stmt)).scalars().all()
    return [AutoNamingAuditOut.model_validate(r) for r in rows]
