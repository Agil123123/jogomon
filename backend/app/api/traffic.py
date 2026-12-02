"""Trafik per pelanggan (GB) — laporan dari `onu_traffic_daily`.

- `GET /api/traffic/` — ringkasan fleet + per area + per OLT + pelanggan
  terberat + total harian, untuk satu periode.
- `GET /api/traffic/export` — CSV satu baris per pelanggan.

Periode sama seperti SLA: `period=7d|30d|90d` (default 30d) atau
`month=YYYY-MM` (bulan kalender, batas dalam WIB; `month` menang kalau
dua-duanya dikasih). Filter opsional `group` (area) dan `olt_id`.

Definisi: download = OLT -> ONU, upload = ONU -> OLT; 1 GB =
1.000.000.000 byte; GB adalah estimasi dari sampel polling ~140 detik,
bukan angka billing. Data mulai 2 Des 2026, HSGQ saja.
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
    TrafficByAreaOut,
    TrafficByOltOut,
    TrafficDailyPointOut,
    TrafficFleetOut,
    TrafficPeriodOut,
    TrafficResponse,
    TrafficTopTalkerOut,
)
from app.services.auth import CurrentUser
from app.services.sla import resolve_period
from app.services.traffic import (
    GB,
    compute_traffic,
    compute_traffic_csv_rows,
)

router = APIRouter(prefix="/traffic", tags=["traffic"])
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
    "download_gb",
    "upload_gb",
    "total_gb",
    "jumlah_sampel",
    "sampel_pertama",
    "sampel_terakhir",
]


def _params(
    period: str | None = Query(default="30d", pattern=r"^(7d|30d|90d)$"),
    month: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
    group: str | None = Query(default=None),
    olt_id: uuid.UUID | None = Query(default=None),
) -> tuple[str | None, str | None, str | None, uuid.UUID | None]:
    return period, month, group, olt_id


@router.get("/", response_model=TrafficResponse)
async def get_traffic(
    db: DB,
    _: CurrentUser,
    params: Annotated[tuple, Depends(_params)],
    limit_top: int = Query(default=20, ge=1, le=100),
) -> TrafficResponse:
    """Trafik per pelanggan (GB) untuk satu periode."""
    period, month, group, olt_id = params
    try:
        start, end, label = resolve_period(period, month)
    except ValueError as exc:
        from fastapi import HTTPException

        raise HTTPException(status_code=422, detail=str(exc)) from exc
    result = await compute_traffic(
        db,
        start,
        end,
        group=group,
        olt_id=str(olt_id) if olt_id else None,
        limit_top=limit_top,
    )
    days = (end - start).total_seconds() / 86400
    return TrafficResponse(
        period=TrafficPeriodOut(start=start, end=end, label=label, days=days),
        fleet=TrafficFleetOut(**result["fleet"]),
        by_area=[TrafficByAreaOut(**a) for a in result["by_area"]],
        by_olt=[TrafficByOltOut(**o) for o in result["by_olt"]],
        top_talkers=[TrafficTopTalkerOut(**t) for t in result["top_talkers"]],
        daily=[TrafficDailyPointOut(**d) for d in result["daily"]],
        notes=result["notes"],
    )


@router.get("/export")
async def export_traffic_csv(
    db: DB,
    _: CurrentUser,
    params: Annotated[tuple, Depends(_params)],
) -> StreamingResponse:
    """Unduh CSV trafik per pelanggan — satu baris per pelanggan dalam
    cakupan, urut total GB terbanyak dulu."""
    period, month, group, olt_id = params
    try:
        start, end, label = resolve_period(period, month)
    except ValueError as exc:
        from fastapi import HTTPException

        raise HTTPException(status_code=422, detail=str(exc)) from exc
    rows = await compute_traffic_csv_rows(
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
        total = r["bytes_in"] + r["bytes_out"]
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
                round(r["bytes_out"] / GB, 3),
                round(r["bytes_in"] / GB, 3),
                round(total / GB, 3),
                r["samples"],
                r["first_sample_at"].isoformat() if r["first_sample_at"] else "",
                r["last_sample_at"].isoformat() if r["last_sample_at"] else "",
            ]
        )
    buf.seek(0)
    stamp = (
        month
        if month
        else f"{period}-{datetime.now().strftime('%Y-%m-%d')}"
    )
    filename = f"trafik-pelanggan-{stamp}.csv"
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
