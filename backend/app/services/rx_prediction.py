"""Batch job watchlist "Sinyal Melemah" — ONU yang sinyalnya melemah.

Jalankan sebagai:  python -m app.services.rx_prediction [--live|--dry-run]

Tiga fase (semua read-only terhadap OLT — tidak ada rename/save/reboot):
  1. ROLLUP  : isi onu_rx_daily secara inkremental (hanya hari yang belum
               ada, jendela 2 hari terakhir) dari onu_optical_history
               dengan percentile_cont(0.5) per (onu_id, hari). TIDAK PERNAH
               full-scan onu_optical_history (57M baris / 11 GB). Run
               pertama: BACKFILL dari tabel scratch tmp_rx_daily
               (25.461 baris) lewat INSERT ... SELECT, bukan hitung ulang.
  2. TREND   : baca 7 hari terakhir dari onu_rx_daily (tabel kecil), fit
               slope OLS per ONU, terapkan aturan watchlist, upsert
               onu_rx_prediction; hapus baris ONU yang sudah tidak masuk
               watchlist (pulih / offline / kekurangan data).
  3. TELEGRAM: satu pesan per ONU BARU atau yang risikonya naik
               medium -> high (dedupe via notified_at/last_notified_risk).
               Run pertama (tabel prediksi masih kosong): isi tabel TANPA
               notifikasi per-ONU, tandai notified_at, kirim SATU pesan
               ringkasan.

BUKAN prediksi LOS — backtest 2 Des 2026 membuktikan tren Rx TIDAK
memprediksi LOS (Kohort A: precision 0%, recall 0%; Rx 1 hari sebelum LOS
median -22,01 dBm, sehat). LOS di jaringan ini mendadak (listrik mati /
kabel putus / ONU dicabut). Watchlist ini hanya menandai sinyal yang
melemah supaya NOC cek fiber/konektor SEBELUM ONU masuk ambang warning.
Proyeksi tanggal tembus -27 dBm selalu dilabeli "jika tren berlanjut".
JANGAN pernah mengklaim "akan LOS / akan putus" di kode, UI, atau pesan.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import math
import uuid
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import async_session, get_tenant_context, tenant_context
from app.models import DEFAULT_TENANT_ID, OLT, ONU, PON, OnuRxDaily, OnuRxPrediction
from app.services.telegram import notify_prediction, notify_prediction_summary

logger = logging.getLogger(__name__)


def _tid() -> uuid.UUID:
    return get_tenant_context() or DEFAULT_TENANT_ID

# Ambang Rx dari baris Threshold aktif di DB (BUKAN default kode):
# normal_min=-27, warning_min=-29, critical_min=-30, very_critical=-35 dBm.
# high_attenuation menyala saat Rx < -27; target proyeksi = tembus -27 dBm.
THRESHOLD_DB = -27.0
# Aturan watchlist (DESAIN.md — implementasi persis):
WINDOW_DAYS = 7
MIN_DATA_DAYS = 4
SLOPE_FAST = -0.20      # (a) melemah cepat, masih normal
SLOPE_WEAK = -0.10      # (b) melemah DAN lemah
WEAK_RX = -25.0         # (b) Rx < -25
CRITICAL_RX = -29.0     # (c) sudah kritis dan masih turun
HIGH_DAYS = 3.0         # proyeksi tembus <=3 hari -> high
# Rollup hanya menyentuh hari-hari ini (inkremental, bukan full-scan).
ROLLUP_WINDOW_DAYS = 2
# ONU dianggap offline kalau median harian terakhirnya lebih tua dari ini.
STALE_MEDIAN_DAYS = 2


def _ols_slope(xs: list[float], ys: list[float]) -> float:
    """Slope OLS (dB/hari). 0.0 kalau x tidak bervariasi / data < 2 titik."""
    n = len(xs)
    if n < 2:
        return 0.0
    mx = sum(xs) / n
    my = sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx == 0:
        return 0.0
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    return sxy / sxx


def _evaluate(
    days: list[date], rx_meds: list[float], last_day: date
) -> dict[str, Any] | None:
    """Terapkan aturan watchlist ke satu ONU. None kalau tidak masuk.

    days/rx_meds: median harian 7 hari terakhir (terurut naik); last_day =
    hari median terakhir. current_rx = median hari terakhir.
    """
    if len(days) < MIN_DATA_DAYS:
        return None
    current_rx = rx_meds[-1]
    if current_rx is None:
        return None
    xs = [(d - days[0]).days for d in days]
    slope = _ols_slope([float(x) for x in xs], rx_meds)
    in_watchlist = (
        (slope <= SLOPE_FAST and current_rx > THRESHOLD_DB)
        or (slope <= SLOPE_WEAK and current_rx < WEAK_RX)
        or (current_rx < CRITICAL_RX and slope < 0)
    )
    if not in_watchlist:
        return None
    if slope < 0:
        days_to = max(0.0, (current_rx - THRESHOLD_DB) / abs(slope))
        projected = last_day + timedelta(days=int(round(days_to)))
    else:  # tidak mungkin terjadi (semua cabang butuh slope < 0)
        days_to = None
        projected = None
    risk = (
        "high"
        if (
            (days_to is not None and days_to <= HIGH_DAYS)
            or (current_rx < CRITICAL_RX and slope <= SLOPE_WEAK)
        )
        else "medium"
    )
    return {
        "current_rx": current_rx,
        "slope_db_per_day": slope,
        "projected_cross_date": projected,
        "days_to_threshold": days_to,
        "risk_level": risk,
        "data_days": len(days),
    }


async def _table_exists(db: AsyncSession, name: str) -> bool:
    row = await db.execute(
        text("SELECT to_regclass(:name)"), {"name": f"public.{name}"}
    )
    return row.scalar_one_or_none() is not None


async def rollup(db: AsyncSession, today: date, dry_run: bool) -> dict[str, Any]:
    """Fase 1 — isi onu_rx_daily secara inkremental (+ backfill pertama).

    Backfill: kalau onu_rx_daily masih kosong dan tmp_rx_daily ada, salin
    25.461 baris scratch lewat INSERT ... SELECT (bukan hitung ulang).
    Inkremental: hanya hari dalam jendela 2 hari terakhir yang belum ada
    di onu_rx_daily; tiap hari satu INSERT ... SELECT dari
    onu_optical_history dengan filter timestamp (pakai index
    (onu_id, timestamp), ~7,5 dtk/hari). Tidak pernah full-scan.
    """
    result: dict[str, Any] = {"backfilled": 0, "rolled_days": [], "rolled_rows": 0}
    existing = (await db.execute(select(OnuRxDaily.id).where(OnuRxDaily.tenant_id == _tid()).limit(1))).scalar_one_or_none()
    if existing is None and _tid() == DEFAULT_TENANT_ID and await _table_exists(db, "tmp_rx_daily"):
        if dry_run:
            n = (
                await db.execute(text("SELECT count(*) FROM tmp_rx_daily"))
            ).scalar_one()
            logger.info("DRY-RUN: backfill %d baris dari tmp_rx_daily", n)
            result["backfilled"] = int(n)
        else:
            res = await db.execute(
                text(
                    "INSERT INTO onu_rx_daily "
                    "(tenant_id, onu_id, day, rx_med, rx_min, rx_max, n_samples) "
                    "SELECT :tid, onu_id, day, rx_med, rx_min, rx_max, n "
                    "FROM tmp_rx_daily "
                    "ON CONFLICT (onu_id, day) DO NOTHING"
                ),
                {"tid": _tid()},
            )
            result["backfilled"] = res.rowcount
            logger.info("Backfill onu_rx_daily dari tmp_rx_daily: %d baris",
                        res.rowcount)
            await db.commit()
    window_start = today - timedelta(days=ROLLUP_WINDOW_DAYS)
    have_days = set(
        (
            await db.execute(
                select(OnuRxDaily.day).where(OnuRxDaily.day >= window_start, OnuRxDaily.tenant_id == _tid())
            )
        )
        .scalars()
        .all()
    )
    missing = [
        window_start + timedelta(days=i)
        for i in range(ROLLUP_WINDOW_DAYS + 1)
        if (window_start + timedelta(days=i)) not in have_days
    ]
    for day in missing:
        start = datetime.combine(day, time.min, tzinfo=timezone.utc)
        end = start + timedelta(days=1)
        if dry_run:
            logger.info("DRY-RUN: rollup hari %s dari onu_optical_history", day)
            result["rolled_days"].append(str(day))
            continue
        res = await db.execute(
            text(
                "INSERT INTO onu_rx_daily "
                "(tenant_id, onu_id, day, rx_med, rx_min, rx_max, n_samples) "
                "SELECT :tid, onu_id, date_trunc('day', timestamp)::date AS day, "
                "percentile_cont(0.5) WITHIN GROUP (ORDER BY rx_power) AS rx_med, "
                "min(rx_power) AS rx_min, max(rx_power) AS rx_max, count(*) AS n "
                "FROM onu_optical_history "
                "WHERE timestamp >= :start AND timestamp < :end "
                "AND tenant_id = :tid "
                "AND rx_power IS NOT NULL "
                "GROUP BY onu_id, date_trunc('day', timestamp)::date "
                "ON CONFLICT (onu_id, day) DO NOTHING"
            ),
            {"start": start, "end": end, "tid": _tid()},
        )
        result["rolled_days"].append(str(day))
        result["rolled_rows"] += res.rowcount
        logger.info("Rollup %s: %d baris baru dari onu_optical_history",
                    day, res.rowcount)
        await db.commit()
    return result


async def trend(db: AsyncSession, today: date) -> tuple[list[dict[str, Any]], dict]:
    """Fase 2 (hitung saja) — slope OLS 7 hari + aturan watchlist.

    Mengembalikan (watchlist, info_onu). info_onu: onu_id -> nama/OLT/PON/
    status, dipakai fase Telegram + API. ONU offline (median terakhir
    lebih dari STALE_MEDIAN_DAYS hari lalu, atau status bukan online)
    dikecualikan.
    """
    window_start = today - timedelta(days=WINDOW_DAYS - 1)
    rows = (
        await db.execute(
            select(OnuRxDaily.onu_id, OnuRxDaily.day, OnuRxDaily.rx_med)
            .where(OnuRxDaily.day >= window_start, OnuRxDaily.tenant_id == _tid())
            .order_by(OnuRxDaily.onu_id, OnuRxDaily.day)
        )
    ).all()
    per_onu: dict[Any, tuple[list[date], list[float]]] = {}
    for onu_id, day, rx_med in rows:
        if rx_med is None:
            continue
        per_onu.setdefault(onu_id, ([], []))[0].append(day)
        per_onu.setdefault(onu_id, ([], []))[1].append(rx_med)
    info_rows = (
        await db.execute(
            select(
                ONU.id, ONU.name, ONU.status, OLT.name, OLT.ip_address,
                PON.slot, PON.port,
            )
            .join(PON, ONU.pon_id == PON.id)
            .join(OLT, PON.olt_id == OLT.id)
            .where(ONU.tenant_id == _tid(), PON.tenant_id == _tid(), OLT.tenant_id == _tid())
        )
    ).all()
    info: dict[Any, dict[str, Any]] = {
        onu_id: {
            "onu_name": name,
            "status": str(status.value) if hasattr(status, "value") else str(status),
            "olt_name": olt_name,
            "olt_ip": olt_ip,
            "pon_label": f"{slot}/{port}",
        }
        for onu_id, name, status, olt_name, olt_ip, slot, port in info_rows
    }
    watchlist: list[dict[str, Any]] = []
    stale_cutoff = today - timedelta(days=STALE_MEDIAN_DAYS)
    for onu_id, (days, rx_meds) in per_onu.items():
        meta = info.get(onu_id)
        if meta is None:
            continue  # ONU sudah dihapus (CASCADE belum jalan)
        if meta["status"] != "online":
            continue  # offline — tidak ada Rx sekarang
        if days[-1] < stale_cutoff:
            continue  # median terakhir terlalu lama — offline/stale
        ev = _evaluate(days, rx_meds, days[-1])
        if ev is None:
            continue
        ev["onu_id"] = onu_id
        ev.update(meta)
        watchlist.append(ev)
    watchlist.sort(
        key=lambda r: (0 if r["risk_level"] == "high" else 1,
                       r["days_to_threshold"] if r["days_to_threshold"] is not None
                       else math.inf)
    )
    return watchlist, info


async def run_cycle(
    dry_run: bool, tenant_id: uuid.UUID = DEFAULT_TENANT_ID
) -> dict[str, Any]:
    with tenant_context(tenant_id):
        return await _run_cycle_tenant(dry_run)


async def _run_cycle_tenant(dry_run: bool) -> dict[str, Any]:
    """Satu siklus penuh: rollup -> trend -> upsert -> Telegram."""
    today = datetime.now(timezone.utc).date()
    now = datetime.now(timezone.utc)
    summary: dict[str, Any] = {"dry_run": dry_run, "date": str(today)}
    async with async_session() as db:
        roll = await rollup(db, today, dry_run)
        summary["rollup"] = roll
        watchlist, _info = await trend(db, today)
        summary["watchlist_total"] = len(watchlist)
        summary["watchlist_high"] = sum(
            1 for r in watchlist if r["risk_level"] == "high"
        )
        logger.info(
            "Watchlist Sinyal Melemah: %d ONU (%d high)",
            len(watchlist), summary["watchlist_high"],
        )
        for r in watchlist[:10]:
            logger.info(
                "  %s | %s PON %s | Rx %.2f dBm | slope %+.2f dB/hari | "
                "tembus -27: %s (%.1f hari) | %s | %d hari data",
                r["onu_name"] or r["onu_id"], r["olt_name"], r["pon_label"],
                r["current_rx"], r["slope_db_per_day"],
                r["projected_cross_date"], r["days_to_threshold"],
                r["risk_level"], r["data_days"],
            )
        if dry_run:
            summary["would_notify"] = [
                {
                    "onu_name": r["onu_name"], "olt_name": r["olt_name"],
                    "pon_label": r["pon_label"], "risk_level": r["risk_level"],
                }
                for r in watchlist
            ]
            logger.info("DRY-RUN: tidak ada tulis DB / Telegram")
            return summary
        # --- Upsert: bandingkan dengan isi tabel sebelumnya ---
        prev_rows = (await db.execute(select(OnuRxPrediction).where(OnuRxPrediction.tenant_id == _tid()))).scalars().all()
        prev = {r.onu_id: r for r in prev_rows}
        first_run = len(prev) == 0
        summary["first_run"] = first_run
        new_ids = set()
        to_notify: list[dict[str, Any]] = []
        for r in watchlist:
            new_ids.add(r["onu_id"])
            row = prev.get(r["onu_id"])
            if row is None:
                row = OnuRxPrediction(tenant_id=_tid(), onu_id=r["onu_id"])
                db.add(row)
                is_new = True
                prev_risk = None
            else:
                is_new = False
                prev_risk = row.risk_level
            row.current_rx = r["current_rx"]
            row.slope_db_per_day = r["slope_db_per_day"]
            row.projected_cross_date = r["projected_cross_date"]
            row.days_to_threshold = r["days_to_threshold"]
            row.risk_level = r["risk_level"]
            row.data_days = r["data_days"]
            row.computed_at = now
            if is_new or (prev_risk == "medium" and r["risk_level"] == "high"):
                to_notify.append(r)
        removed = 0
        if new_ids:
            res = await db.execute(
                delete(OnuRxPrediction).where(
                    OnuRxPrediction.onu_id.not_in(new_ids),
                    OnuRxPrediction.tenant_id == _tid(),
                )
            )
            removed = res.rowcount or 0
        else:
            res = await db.execute(delete(OnuRxPrediction).where(OnuRxPrediction.tenant_id == _tid()))
            removed = res.rowcount or 0
        await db.commit()
        summary["removed"] = removed
        # --- Telegram ---
        notified = 0
        if first_run:
            # Run pertama: isi tabel TANPA notifikasi per-ONU; tandai
            # semua notified_at + kirim SATU pesan ringkasan.
            if watchlist:
                await db.execute(
                    text(
                        "UPDATE onu_rx_prediction SET notified_at = :now, "
                        "last_notified_risk = risk_level WHERE tenant_id = :tid"
                    ),
                    {"now": now, "tid": _tid()},
                )
                await db.commit()
            ok = await notify_prediction_summary(
                db, total=len(watchlist), high_count=summary["watchlist_high"]
            )
            summary["summary_sent"] = ok
            logger.info("Run pertama: ringkasan Telegram terkirim=%s", ok)
        else:
            for r in to_notify:
                ok = await notify_prediction(
                    db,
                    onu_name=r["onu_name"],
                    olt_name=r["olt_name"],
                    pon_label=r["pon_label"],
                    current_rx=r["current_rx"],
                    slope_db_per_day=r["slope_db_per_day"],
                    projected_cross_date=r["projected_cross_date"],
                    days_to_threshold=r["days_to_threshold"],
                    risk_level=r["risk_level"],
                )
                if ok:
                    notified += 1
                    await db.execute(
                        text(
                            "UPDATE onu_rx_prediction SET notified_at = :now, "
                            "last_notified_risk = :risk WHERE onu_id = :onu_id"
                        ),
                        {"now": now, "risk": r["risk_level"],
                         "onu_id": r["onu_id"], "tid": _tid()},
                    )
                    await db.commit()
                else:
                    logger.warning(
                        "Telegram gagal untuk %s (%s) — dicoba lagi siklus depan",
                        r["onu_name"], r["olt_name"],
                    )
            summary["notified"] = notified
            logger.info("Telegram per-ONU terkirim: %d/%d", notified, len(to_notify))
    return summary


async def main() -> int:
    """CLI: python -m app.services.rx_prediction [--live] [--dry-run]."""
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    ap = argparse.ArgumentParser(
        description="JOGO-MON watchlist Sinyal Melemah (bukan prediksi LOS)"
    )
    ap.add_argument("--live", action="store_true",
                    help="tulis DB + kirim Telegram (default: dry-run)")
    ap.add_argument("--dry-run", action="store_true",
                    help="hitung saja, tanpa tulis DB / Telegram")
    ap.add_argument("--tenant-id", default=str(DEFAULT_TENANT_ID))
    args = ap.parse_args()
    dry_run = not args.live
    summary = await run_cycle(dry_run=dry_run, tenant_id=uuid.UUID(args.tenant_id))
    print("=" * 70)
    print("SINYAL MELEMAH %s  %s" % (
        "LIVE" if args.live else "DRY-RUN", summary.get("date", "")))
    print("rollup: %s" % summary.get("rollup"))
    print("watchlist: %d ONU (%d high), removed=%s, first_run=%s" % (
        summary.get("watchlist_total"), summary.get("watchlist_high"),
        summary.get("removed"), summary.get("first_run")))
    if args.live:
        print("summary_sent=%s notified=%s" % (
            summary.get("summary_sent"), summary.get("notified")))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
