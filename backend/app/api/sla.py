"""SLA/QoS — uptime, downtime, MTTR, insiden dari tabel `alarms`.

Definisi metrik (lengkap di ~/workspace/sla-report/DESIGN.md):
- Downtime per ONU = union interval LOS miliknya + LOS level-PON + OLT
  mati, di-clip ke periode. Uptime % = (periode - downtime) / periode.
- MTTR = mean DAN median waktu sampai CLOSE (pulih), bukan sampai ACK.
- Insiden = baris alarm (satu baris = satu insiden). PON/OLT down = 1.
- high_attenuation = "degraded", BUKAN downtime (ONU tetap online).
- Area = `olts.group` (Klaten / Kebumen). Tidak ada kolom `region`.

Tidak ada tabel DB baru — agregasi live dari `alarms` (84 ribu baris).
"""
from __future__ import annotations

import csv
import io
import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.schemas import (
    SlaByAreaOut,
    SlaByOltOut,
    SlaByPonOut,
    SlaByReasonOut,
    SlaFleetOut,
    SlaPeriodOut,
    SlaResponse,
    SlaWorstOnuOut,
)
from app.services.auth import CurrentUser
from app.services.sla import compute_sla, compute_sla_csv_rows, resolve_period

router = APIRouter(prefix="/sla", tags=["sla"])
DB = Annotated[AsyncSession, Depends(get_db)]

CSV_HEADER = [
    "periode",
    "area",
    "olt",
    "olt_ip",
    "pon",
    "onu_id",
    "nama_pelanggan",
    "status_saat_ini",
    "jumlah_insiden_los",
    "downtime_menit",
    "downtime_jam",
    "uptime_persen",
    "mttr_menit",
    "penyebab_terbanyak",
    "keterangan",
]


def _params(
    period: str | None = Query(default="30d", pattern=r"^(7d|30d|90d)$"),
    month: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
    group: str | None = Query(default=None),
    olt_id: uuid.UUID | None = Query(default=None),
) -> tuple[str | None, str | None, str | None, uuid.UUID | None]:
    return period, month, group, olt_id


@router.get("/", response_model=SlaResponse)
async def get_sla(
    db: DB,
    _: CurrentUser,
    params: Annotated[tuple, Depends(_params)],
    limit_worst: int = Query(default=20, ge=1, le=100),
) -> SlaResponse:
    """SLA/QoS untuk satu periode. `period=7d|30d|90d` (default 30d) atau
    `month=YYYY-MM` (bulan kalender, batas dalam WIB; kalau dua-duanya
    dikasih, `month` yang dipakai). Filter opsional `group` (area) dan
    `olt_id`."""
    period, month, group, olt_id = params
    try:
        start, end, label = resolve_period(period, month)
    except ValueError as exc:
        from fastapi import HTTPException

        raise HTTPException(status_code=422, detail=str(exc)) from exc
    result = await compute_sla(
        db,
        start,
        end,
        group=group,
        olt_id=str(olt_id) if olt_id else None,
        limit_worst=limit_worst,
    )
    result["period"]["label"] = label
    fleet = result["fleet"]
    return SlaResponse(
        period=SlaPeriodOut(**result["period"]),
        fleet=SlaFleetOut(**fleet),
        by_area=[SlaByAreaOut(**a) for a in result["by_area"]],
        by_olt=[SlaByOltOut(**o) for o in result["by_olt"]],
        by_pon=[SlaByPonOut(**p) for p in result["by_pon"]],
        worst_onu=[SlaWorstOnuOut(**w) for w in result["worst_onu"]],
        by_reason=[SlaByReasonOut(**r) for r in result["by_reason"]],
        notes=result["notes"],
    )


@router.get("/export")
async def export_sla_csv(
    db: DB,
    _: CurrentUser,
    params: Annotated[tuple, Depends(_params)],
) -> StreamingResponse:
    """Unduh CSV SLA — satu baris per ONU dalam cakupan, urut downtime
    terbanyak dulu. Kolom ramah-Kominfo (periode, area, OLT, PON,
    pelanggan, insiden, downtime, uptime %, MTTR, penyebab)."""
    period, month, group, olt_id = params
    try:
        start, end, label = resolve_period(period, month)
    except ValueError as exc:
        from fastapi import HTTPException

        raise HTTPException(status_code=422, detail=str(exc)) from exc
    rows, _result = await compute_sla_csv_rows(
        db,
        start,
        end,
        group=group,
        olt_id=str(olt_id) if olt_id else None,
    )
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(CSV_HEADER)
    for r in rows:
        writer.writerow(
            [
                label,
                r["group"],
                r["olt_name"],
                r["olt_ip"],
                r["pon_label"],
                r["onu_index"],
                r["onu_name"] or "",
                r["status"],
                r["incidents"],
                r["downtime_minutes"],
                r["downtime_hours"],
                r["uptime_pct"],
                "" if r["mttr_min"] is None else r["mttr_min"],
                r["top_reason"] or "",
                "kemungkinan idle/nonaktif - cek"
                if r["likely_idle"]
                else "",
            ]
        )
    buf.seek(0)
    stamp = (
        month
        if month
        else f"{period}-{datetime.now().strftime('%Y-%m-%d')}"
    )
    filename = f"sla-{stamp}.csv"
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
