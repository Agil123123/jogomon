"""Pruning ONU otomatis — API admin-only (baris stale di tabel `onus`).

Sekali jalan (4 Des 2026): kandidat dibaca dari DB via kolom
`onus.last_seen_live` (ditulis poller tiap siklus) — TIDAK ADA fetch live
ke OLT di jalur mana pun (dry-run, apply, loop terjadwal).

- `GET /dry-run` — jalankan satu siklus dry-run (baca DB saja, TANPA hapus)
  dan kembalikan kandidat per OLT. Cepat (tidak fetch OLT).
- `POST /run` — trigger manual; body `dry_run` (default true). Apply
  (DELETE sungguhan) HANYA bila `dry_run=false` eksplisit.
- `GET /runs` — riwayat run (terbaru dulu).
- `GET /runs/{run_id}` — detail run + ONU yang dihapus pada run itu.

Semua endpoint admin-only. Loop terjadwal (tiap 1 jam, subprocess) default
dry-run saja (ONU_PRUNE_AUTO_APPLY=false); DELETE terjadwal hanya aktif
setelah user menyalakannya.
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models import OLT, OnuPruningAudit, OnuPruningRun
from app.schemas import (
    PruningAuditOut,
    PruningCandidateOut,
    PruningOltResultOut,
    PruningPonCandidateOut,
    PruningRunIn,
    PruningRunListOut,
    PruningRunOut,
)
from app.services.auth import AdminUser
from app.models import DEFAULT_TENANT_ID
from app.services.tenant_scope import require_tenant_id, scoped_get
from app.services.tenant_scope import scope as tenant_scope
from app.services.onu_pruning import (
    LAST_SEEN_THRESHOLD_HOURS,
    MAX_PER_OLT,
    PruningAlreadyRunning,
    run_pruning_cycle,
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


router = APIRouter(prefix="/pruning", tags=["pruning"])


def _conflict_response(exc: PruningAlreadyRunning) -> HTTPException:
    """#4 — run lain sedang berjalan: tolak dengan 409 (bukan 500).

    Bukan kegagalan — penolakan yang benar. Sertakan run_id yang sedang
    berjalan bila diketahui, supaya operator tahu run mana yang menahan.
    """
    detail = "Run pruning lain sedang berjalan"
    if exc.running_run_id is not None:
        detail += f" (run_id={exc.running_run_id})"
    detail += " — tunggu sampai selesai lalu coba lagi."
    return HTTPException(status.HTTP_409_CONFLICT, detail)


def _to_run_out(result: dict) -> PruningRunOut:
    return PruningRunOut(
        run_id=result["run_id"],
        started_at=result["started_at"],
        finished_at=result.get("finished_at"),
        dry_run=result["dry_run"],
        mode=result["mode"],
        total_olts_checked=result["total_olts_checked"],
        total_olts_skipped=result["total_olts_skipped"],
        total_candidates=result["total_candidates"],
        total_deleted=result["total_deleted"],
        # PON hantu (bug #2) — .get() defensif: ringkasan run lama
        # (sebelum 4 Des 2026) tidak punya kunci ini.
        total_pon_candidates=result.get("total_pon_candidates", 0),
        total_pon_deleted=result.get("total_pon_deleted", 0),
        error=result.get("error"),
        per_olt=[
            PruningOltResultOut(
                olt_id=r["olt_id"],
                olt_name=r["olt_name"],
                status=r["status"],
                candidates=r["candidates"],
                candidate_detail=[
                    PruningCandidateOut(**c) for c in r.get("candidate_detail", [])
                ],
                deleted=r["deleted"],
                pon_candidates=r.get("pon_candidates", 0),
                pon_candidate_detail=[
                    PruningPonCandidateOut(**c)
                    for c in r.get("pon_candidate_detail", [])
                ],
                pon_deleted=r.get("pon_deleted", 0),
                skipped_reason=r.get("skipped_reason"),
                error=r.get("error"),
                live_onu_count=r.get("live_onu_count"),
                db_onu_count=r.get("db_onu_count"),
                duration_seconds=r.get("duration_seconds", 0.0),
            )
            for r in result.get("per_olt", [])
        ],
    )


@router.get("/dry-run", response_model=PruningRunOut)
async def dry_run_pruning(
    _: AdminUser,
    olt_ids: list[uuid.UUID] | None = Query(default=None),
) -> PruningRunOut:
    _require_default_tenant()
    """Satu siklus dry-run (baca DB via last_seen_live, TANPA hapus)."""
    try:
        result = await run_pruning_cycle(
            dry_run=True, mode="api", olt_ids=olt_ids
        )
    except PruningAlreadyRunning as exc:
        raise _conflict_response(exc) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            f"dry-run pruning gagal: {type(exc).__name__}: {exc}",
        ) from exc
    return _to_run_out(result)


@router.post("/run", response_model=PruningRunOut)
async def run_pruning(
    _: AdminUser,
    body: PruningRunIn,
) -> PruningRunOut:
    _require_default_tenant()
    """Trigger manual. dry_run=true (default) = tanpa hapus. dry_run=false =
    DELETE sungguhan (backup + audit)."""
    try:
        result = await run_pruning_cycle(
            dry_run=body.dry_run,
            mode="api",
            olt_ids=body.olt_ids,
            threshold_hours=body.threshold_hours or LAST_SEEN_THRESHOLD_HOURS,
            max_per_olt=body.max_per_olt or MAX_PER_OLT,
        )
    except PruningAlreadyRunning as exc:
        raise _conflict_response(exc) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            f"pruning gagal: {type(exc).__name__}: {exc}",
        ) from exc
    return _to_run_out(result)


@router.get("/runs", response_model=list[PruningRunListOut])
async def list_runs(
    _: AdminUser,
    db: AsyncSession = Depends(get_db),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> list[PruningRunListOut]:
    rows = (
        await db.execute(
            tenant_scope(select(OnuPruningRun), OnuPruningRun)
            .order_by(desc(OnuPruningRun.started_at))
            .limit(limit)
            .offset(offset)
        )
    ).scalars().all()
    return [PruningRunListOut.model_validate(r) for r in rows]


@router.get("/runs/{run_id}", response_model=dict)
async def get_run_detail(
    _: AdminUser,
    run_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> dict:
    run = await scoped_get(db, OnuPruningRun, run_id)
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "run tidak ditemukan")
    audits = (
        await db.execute(
            tenant_scope(select(OnuPruningAudit, OLT.name)
            .outerjoin(OLT, (OnuPruningAudit.olt_id == OLT.id) & (OLT.tenant_id == OnuPruningAudit.tenant_id)), OnuPruningAudit)
            .where(OnuPruningAudit.run_id == run_id)
            .order_by(OnuPruningAudit.deleted_at)
        )
    ).all()
    out = PruningRunListOut.model_validate(run).model_dump()
    out["summary"] = run.summary
    out["deleted_onus"] = [
        PruningAuditOut(
            id=a.id,
            run_id=a.run_id,
            olt_id=a.olt_id,
            olt_name=olt_name,
            pon_label=a.pon_label,
            onu_number=a.onu_number,
            onu_name=a.onu_name,
            onu_status=a.onu_status,
            last_seen=a.last_seen,
            deleted_at=a.deleted_at,
            backup_table=a.backup_table,
        ).model_dump()
        for a, olt_name in audits
    ]
    return out
