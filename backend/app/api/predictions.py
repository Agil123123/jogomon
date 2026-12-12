"""Watchlist "Sinyal Melemah" — ONU yang sinyalnya melemah.

BUKAN prediksi LOS — backtest 2 Des 2026 membuktikan tren Rx TIDAK
memprediksi LOS. Endpoint ini hanya menampilkan ONU yang fiber/sinyalnya
memburuk (slope OLS 7 hari + Rx sekarang + proyeksi tembus -27 dBm "jika
tren berlanjut") supaya NOC cek fiber/konektor sebelum ONU masuk ambang
warning. Diisi batch job app/services/rx_prediction.py (loop 6 jam).
"""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import case, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models import OLT, ONU, PON, OnuRxPrediction
from app.schemas import RxPredictionOut
from app.services.auth import CurrentUser
from app.services.tenant_scope import scope as tenant_scope

router = APIRouter(prefix="/predictions", tags=["predictions"])
DB = Annotated[AsyncSession, Depends(get_db)]


@router.get("/", response_model=list[RxPredictionOut])
async def list_predictions(
    db: DB,
    _: CurrentUser,
    risk_level: str | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=1000),
) -> list[RxPredictionOut]:
    """Watchlist sinyal melemah: risiko tinggi dulu, lalu proyeksi
    tembus -27 dBm paling dekat. Filter opsional ?risk_level=high|medium."""
    stmt = tenant_scope(
        select(
            OnuRxPrediction,
            ONU.name,
            OLT.name,
            OLT.ip_address,
            PON.slot,
            PON.port,
        )
        .join(ONU, OnuRxPrediction.onu_id == ONU.id)
        .join(PON, ONU.pon_id == PON.id)
        .join(OLT, PON.olt_id == OLT.id)
        .order_by(
            case(
                (OnuRxPrediction.risk_level == "high", 0),
                else_=1,
            ),
            OnuRxPrediction.days_to_threshold.asc().nulls_last(),
        )
        .limit(limit), OnuRxPrediction, ONU, PON, OLT
    )
    if risk_level:
        stmt = stmt.where(OnuRxPrediction.risk_level == risk_level)
    rows = (await db.execute(stmt)).all()
    return [
        RxPredictionOut(
            onu_id=pred.onu_id,
            onu_name=onu_name,
            olt_name=olt_name,
            olt_ip=olt_ip,
            pon_label=f"{slot}/{port}",
            current_rx=pred.current_rx,
            slope_db_per_day=pred.slope_db_per_day,
            projected_cross_date=pred.projected_cross_date,
            days_to_threshold=pred.days_to_threshold,
            risk_level=pred.risk_level,
            data_days=pred.data_days,
            computed_at=pred.computed_at,
        )
        for pred, onu_name, olt_name, olt_ip, slot, port in rows
    ]
