"""Rekonsiliasi nama ONU dari web perangkat — API admin-only.

Nama lengkap ONU dibaca per-ONU dari web perangkat (`/onumgmt?form=
base-info`) lalu ditulis ke DB bila nama DB adalah prefix dari nama web
dan nama web lebih panjang. HANYA tulis ke DB — tidak ada write ke
perangkat. Sraten + Ngawen dikecualikan selamanya.

- `GET /dry-run` — jalankan satu siklus dry-run (tanpa UPDATE) dan
  kembalikan kandidat per OLT. Lambat (~2-3 menit untuk fleet, fetch web
  per ONU 0,05 dtk).
- `POST /run` — trigger manual; body `dry_run` (default true). Apply
  (UPDATE sungguhan) HANYA bila `dry_run=false` eksplisit.
- `GET /runs` — riwayat run (terbaru dulu).
- `GET /runs/{run_id}` — detail run + ONU yang namanya di-update pada
  run itu.

Semua endpoint admin-only. Loop terjadwal (tiap 6 jam, subprocess)
default dry-run saja (ONU_NAME_RECON_AUTO_APPLY=false); UPDATE terjadwal
hanya aktif setelah user menyalakannya.
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models import OLT, OnuNameReconAudit, OnuNameReconRun
from app.schemas import (
    NameReconAuditOut,
    NameReconCandidateOut,
    NameReconOltResultOut,
    NameReconRunIn,
    NameReconRunListOut,
    NameReconRunOut,
)
from app.services.auth import AdminUser
from app.models import DEFAULT_TENANT_ID
from app.services.tenant_scope import require_tenant_id, scoped_get
from app.services.tenant_scope import scope as tenant_scope
from app.services.onu_name_reconciliation import (
    MAX_PER_OLT,
    ReconAlreadyRunning,
    run_name_recon_cycle,
)

def _require_default_tenant() -> None:
    """Siklus pruning/recon belum tenant-aware (langkah 4): hanya tenant
    bawaan yang boleh memicu, supaya admin tenant lain tidak bisa
    menjalankan job atas data semua tenant."""
    if require_tenant_id() != DEFAULT_TENANT_ID:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Fitur ini belum tersedia untuk tenant SaaS (menyusul).",
        )


router = APIRouter(prefix="/name-reconciliation", tags=["name-reconciliation"])


def _conflict_response(exc: ReconAlreadyRunning) -> HTTPException:
    """Run lain sedang berjalan: tolak dengan 409 (bukan 500).

    Bukan kegagalan — penolakan yang benar. Sertakan run_id yang sedang
    berjalan bila diketahui, supaya operator tahu run mana yang menahan.
    """
    detail = "Run rekonsiliasi nama lain sedang berjalan"
    if exc.running_run_id is not None:
        detail += f" (run_id={exc.running_run_id})"
    detail += " — tunggu sampai selesai lalu coba lagi."
    return HTTPException(status.HTTP_409_CONFLICT, detail)


def _to_run_out(result: dict) -> NameReconRunOut:
    return NameReconRunOut(
        run_id=result["run_id"],
        started_at=result["started_at"],
        finished_at=result.get("finished_at"),
        dry_run=result["dry_run"],
        mode=result["mode"],
        total_olts_checked=result["total_olts_checked"],
        total_olts_skipped=result["total_olts_skipped"],
        total_candidates=result["total_candidates"],
        total_updated=result["total_updated"],
        error=result.get("error"),
        per_olt=[
            NameReconOltResultOut(
                olt_id=r["olt_id"],
                olt_name=r["olt_name"],
                status=r["status"],
                candidates=r["candidates"],
                candidate_detail=[
                    NameReconCandidateOut(**c) for c in r.get("candidate_detail", [])
                ],
                updated=r.get("updated", 0),
                skipped_reason=r.get("skipped_reason"),
                error=r.get("error"),
                web_onu_count=r.get("web_onu_count"),
                db_onu_count=r.get("db_onu_count"),
                web_agree=r.get("web_agree"),
                web_compared=r.get("web_compared"),
                fetch_errors=r.get("fetch_errors", 0),
                duration_seconds=r.get("duration_seconds", 0.0),
            )
            for r in result.get("per_olt", [])
        ],
    )


@router.get("/dry-run", response_model=NameReconRunOut)
async def dry_run_name_recon(
    _: AdminUser,
    olt_ids: list[uuid.UUID] | None = Query(default=None),
) -> NameReconRunOut:
    _require_default_tenant()
    """Satu siklus dry-run (fetch web + hitung kandidat, TANPA update)."""
    try:
        result = await run_name_recon_cycle(
            dry_run=True, mode="api", olt_ids=olt_ids
        )
    except ReconAlreadyRunning as exc:
        raise _conflict_response(exc) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            f"dry-run rekonsiliasi nama gagal: {type(exc).__name__}: {exc}",
        ) from exc
    return _to_run_out(result)


@router.post("/run", response_model=NameReconRunOut)
async def run_name_recon(
    _: AdminUser,
    body: NameReconRunIn,
) -> NameReconRunOut:
    _require_default_tenant()
    """Trigger manual. dry_run=true (default) = tanpa update. dry_run=false =
    UPDATE sungguhan (backup + audit)."""
    try:
        result = await run_name_recon_cycle(
            dry_run=body.dry_run,
            mode="api",
            olt_ids=body.olt_ids,
            max_per_olt=body.max_per_olt or MAX_PER_OLT,
        )
    except ReconAlreadyRunning as exc:
        raise _conflict_response(exc) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            f"rekonsiliasi nama gagal: {type(exc).__name__}: {exc}",
        ) from exc
    return _to_run_out(result)


@router.get("/runs", response_model=list[NameReconRunListOut])
async def list_runs(
    _: AdminUser,
    db: AsyncSession = Depends(get_db),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> list[NameReconRunListOut]:
    rows = (
        await db.execute(
            tenant_scope(select(OnuNameReconRun), OnuNameReconRun)
            .order_by(desc(OnuNameReconRun.started_at))
            .limit(limit)
            .offset(offset)
        )
    ).scalars().all()
    return [NameReconRunListOut.model_validate(r) for r in rows]


@router.get("/runs/{run_id}", response_model=dict)
async def get_run_detail(
    _: AdminUser,
    run_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> dict:
    run = await scoped_get(db, OnuNameReconRun, run_id)
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "run tidak ditemukan")
    audits = (
        await db.execute(
            tenant_scope(select(OnuNameReconAudit, OLT.name)
            .outerjoin(OLT, (OnuNameReconAudit.olt_id == OLT.id) & (OLT.tenant_id == OnuNameReconAudit.tenant_id)), OnuNameReconAudit)
            .where(OnuNameReconAudit.run_id == run_id)
            .order_by(OnuNameReconAudit.updated_at)
        )
    ).all()
    out = NameReconRunListOut.model_validate(run).model_dump()
    out["summary"] = run.summary
    out["updated_onus"] = [
        NameReconAuditOut(
            id=a.id,
            run_id=a.run_id,
            olt_id=a.olt_id,
            olt_name=olt_name,
            pon_label=a.pon_label,
            onu_number=a.onu_number,
            old_name=a.old_name,
            new_name=a.new_name,
            onu_status=a.onu_status,
            updated_at=a.updated_at,
            backup_table=a.backup_table,
        ).model_dump()
        for a, olt_name in audits
    ]
    return out
