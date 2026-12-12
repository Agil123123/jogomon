"""Endpoint dashboard — agregat KPI, optik, trafik, ringkasan per grup site.

Semua endpoint menerima query param `group` opsional. Absennya param =
fleet-wide (semua site). Frontend mengirim sentinel "semua grup" dengan tidak
menyertakan param sama sekali (lihat `scopeQuery` di `frontend/lib/api.ts`).

Agregasi dilakukan di SQL (bukan tarik semua baris lalu hitung di Python) supaya
tetap enteng saat armada membesar.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query
from sqlalchemy import Select, and_, case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models import (
    ONU,
    OLT,
    PON,
    Alarm,
    AlarmSeverity,
    AlarmStatus,
    DeviceStatus,
    TrafficHistory,
)
from app.schemas import (
    KPIOut,
    OLTGroupSummaryOut,
    OLTSummaryOut,
    OpticalSummaryOut,
    RxDistributionOut,
    TrafficHistoryPointOut,
    WorstONUOut,
)
from app.services.auth import CurrentUser
from app.services.tenant_scope import scope as tenant_scope
from app.services.optical import (
    RX_BUCKETS,
    Thresholds,
    classify_rx_power,
    get_thresholds,
)

router = APIRouter(prefix="/dashboard", tags=["dashboard"])

# Label jam grafik dalam WIB (DB menyimpan timestamptz UTC).
WIB = ZoneInfo("Asia/Jakarta")

DB = Annotated[AsyncSession, Depends(get_db)]
GroupScope = Annotated[str | None, Query(description="Filter site cluster; kosong = seluruh armada")]

# Pisah "belum dikelompokkan" dari filter sungguhan tetap ditangani lewat nilai
# grup eksplisit "Ungrouped" di kolom OLT.group.


def _scope(stmt: Select, group: str | None, *models) -> Select:
    """Filter tenant (wajib) + grup opsional. Sebut semua model tenant
    yang ikut FROM/JOIN supaya join tidak menarik baris tenant lain."""
    stmt = tenant_scope(stmt, *models)
    return stmt.where(OLT.group == group) if group else stmt


def _rx_class_case(t: Thresholds):
    """CASE SQL untuk klasifikasi Rx memakai ambang batas aktif."""
    rx = ONU.rx_power
    return case(
        (rx >= t.normal_min, "normal"),
        (rx >= t.warning_min, "warning"),
        (rx >= t.critical_min, "critical"),
        else_="very_critical",
    )


async def _optical_counts(db: AsyncSession, group: str | None) -> dict[str, int]:
    """Hitung ONU per kelas optik (hanya yang Rx-nya terukur)."""
    t = await get_thresholds(db)
    cls = _rx_class_case(t)
    stmt = (
        select(cls.label("cls"), func.count())
        .select_from(ONU)
        .join(PON, ONU.pon_id == PON.id)
        .join(OLT, PON.olt_id == OLT.id)
        .where(ONU.rx_power.isnot(None))
        .group_by(cls)
    )
    counts = {"normal": 0, "warning": 0, "critical": 0, "very_critical": 0}
    for cls_name, n in (await db.execute(_scope(stmt, group, ONU, PON, OLT))).all():
        counts[cls_name] = n
    return counts


async def _pon_counts(db: AsyncSession, group: str | None) -> tuple[int, int, int]:
    """Jumlah ONU dari COUNTER PON (snapshot polling terakhir).

    Satu-satunya sumber hitungan ONU di semua endpoint dashboard. Counter PON
    cocok dengan yang dilaporkan OLT langsung (terverifikasi Gumulan:
    offline 7 + initial 2), sedangkan tabel ONU menumpuk baris basi dari PON
    yang hilang dari snapshot. unknown = total - online - offline (status
    init/ranging/auth/standby/O1-O4).
    """
    stmt = (
        select(
            func.coalesce(func.sum(PON.total_onu), 0),
            func.coalesce(func.sum(PON.online_onu), 0),
            func.coalesce(func.sum(PON.offline_onu), 0),
        )
        .select_from(PON)
        .join(OLT, PON.olt_id == OLT.id)
    )
    total, online, offline = (await db.execute(_scope(stmt, group, PON, OLT))).one()
    return int(total), int(online), int(offline)


async def build_olt_summaries(
    db: AsyncSession, group: str | None = None
) -> list[OLTSummaryOut]:
    """Rangkum tiap OLT + statistik ONU/PON/alarm-nya (dipakai olt-list & /olts)."""
    olt_stmt = _scope(select(OLT), group, OLT).order_by(OLT.name)
    olts = (await db.execute(olt_stmt)).scalars().all()
    if not olts:
        return []
    ids = [o.id for o in olts]

    pon_stmt = (
        select(
            PON.olt_id,
            func.count().label("pon_count"),
            func.coalesce(func.sum(PON.total_onu), 0),
            func.coalesce(func.sum(PON.online_onu), 0),
            func.coalesce(func.sum(PON.offline_onu), 0),
            func.coalesce(func.sum(PON.low_rx_onu), 0),
        )
        .where(PON.olt_id.in_(ids))
        .group_by(PON.olt_id)
    )
    pon_stats = {row[0]: row for row in (await db.execute(tenant_scope(pon_stmt, PON))).all()}

    alarm_stmt = (
        select(Alarm.olt_id, func.count())
        .where(Alarm.olt_id.in_(ids), Alarm.status != AlarmStatus.CLOSED)
        .group_by(Alarm.olt_id)
    )
    alarm_stats = {row[0]: row[1] for row in (await db.execute(tenant_scope(alarm_stmt, Alarm))).all()}

    summaries: list[OLTSummaryOut] = []
    for o in olts:
        ps = pon_stats.get(o.id)
        summaries.append(
            OLTSummaryOut(
                id=o.id,
                name=o.name,
                vendor=o.vendor,
                group=o.group,
                ip_address=o.ip_address,
                status=o.status.value,
                total_onu=ps[2] if ps else 0,
                online_onu=ps[3] if ps else 0,
                offline_onu=ps[4] if ps else 0,
                unknown_onu=max(0, ps[2] - ps[3] - ps[4]) if ps else 0,
                low_rx_onu=ps[5] if ps else 0,
                cpu_usage=o.cpu_usage,
                memory_usage=o.memory_usage,
                temperature=o.temperature,
                uptime=o.uptime,
                last_poll=o.last_poll,
                pon_count=ps[1] if ps else 0,
                active_alarms=alarm_stats.get(o.id, 0),
                traffic_in_mbps=o.traffic_in_mbps,
                traffic_out_mbps=o.traffic_out_mbps,
            )
        )
    return summaries


@router.get("/kpi", response_model=KPIOut)
async def kpi(db: DB, _: CurrentUser, group: GroupScope = None) -> KPIOut:
    # --- OLT status ---
    olt_stmt = _scope(select(OLT.status, func.count()).group_by(OLT.status), group, OLT)
    olt_counts = {s: n for s, n in (await db.execute(olt_stmt)).all()}
    total_olt = sum(olt_counts.values())

    # --- ONU: dari COUNTER PON (satu sumber dengan /olt-list & /group-summary).
    # Dulu dihitung dari tabel ONU — tabel itu menumpuk baris basi dari PON
    # yang hilang dari snapshot, jadi totalnya tidak pernah cocok.
    total_onu, online_onu, offline_onu = await _pon_counts(db, group)
    unknown_onu = max(0, total_onu - online_onu - offline_onu)

    # --- Alarm aktif & kritis ---
    alarm_stmt = (
        select(Alarm.severity, func.count())
        .select_from(Alarm)
        .join(OLT, Alarm.olt_id == OLT.id)
        .where(Alarm.status != AlarmStatus.CLOSED)
        .group_by(Alarm.severity)
    )
    alarm_counts = {s: n for s, n in (await db.execute(_scope(alarm_stmt, group, Alarm, OLT))).all()}
    active_alarms = sum(alarm_counts.values())
    critical_alarms = alarm_counts.get(AlarmSeverity.CRITICAL, 0)

    # --- Trafik agregat ---
    traffic_stmt = _scope(
        select(
            func.coalesce(func.sum(OLT.traffic_in_mbps), 0.0),
            func.coalesce(func.sum(OLT.traffic_out_mbps), 0.0),
        ),
        group,
        OLT,
    )
    traffic_in, traffic_out = (await db.execute(traffic_stmt)).one()

    # --- Kesehatan optik = persen ONU terukur yang normal ---
    optical = await _optical_counts(db, group)
    measured = sum(optical.values())
    health = round(optical["normal"] / measured * 100, 1) if measured else 100.0

    return KPIOut(
        total_olt=total_olt,
        online_olt=olt_counts.get(DeviceStatus.ONLINE, 0),
        offline_olt=olt_counts.get(DeviceStatus.OFFLINE, 0),
        total_onu=total_onu,
        online_onu=online_onu,
        offline_onu=offline_onu,
        unknown_onu=unknown_onu,
        active_alarms=active_alarms,
        critical_alarms=critical_alarms,
        optical_health_percent=health,
        total_traffic_in_mbps=round(float(traffic_in), 2),
        total_traffic_out_mbps=round(float(traffic_out), 2),
        total_traffic_mbps=round(float(traffic_in) + float(traffic_out), 2),
    )


@router.get("/optical-summary", response_model=OpticalSummaryOut)
async def optical_summary(db: DB, _: CurrentUser, group: GroupScope = None) -> OpticalSummaryOut:
    counts = await _optical_counts(db, group)
    return OpticalSummaryOut(**counts)


@router.get("/rx-distribution", response_model=list[RxDistributionOut])
async def rx_distribution(db: DB, _: CurrentUser, group: GroupScope = None) -> list[RxDistributionOut]:
    t = await get_thresholds(db)
    bucket = case(
        *[
            (and_(ONU.rx_power >= low, ONU.rx_power < high), label)
            for (label, low, high) in RX_BUCKETS
        ],
        else_=None,
    )
    stmt = (
        select(bucket.label("bucket"), func.count())
        .select_from(ONU)
        .join(PON, ONU.pon_id == PON.id)
        .join(OLT, PON.olt_id == OLT.id)
        .where(ONU.rx_power.isnot(None))
        .group_by(bucket)
    )
    raw = {b: n for b, n in (await db.execute(_scope(stmt, group, ONU, PON, OLT))).all() if b}

    # Kembalikan dalam urutan bucket tetap; kelasifikasi lewat titik tengah bucket.
    out: list[RxDistributionOut] = []
    for label, low, high in RX_BUCKETS:
        mid = (max(low, high - 20.0) + high) / 2
        out.append(
            RxDistributionOut(
                range=label,
                count=raw.get(label, 0),
                classification=classify_rx_power(mid, t),
            )
        )
    return out


@router.get("/worst-onu", response_model=list[WorstONUOut])
async def worst_onu(
    db: DB,
    _: CurrentUser,
    group: GroupScope = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 10,
) -> list[WorstONUOut]:
    stmt = (
        select(ONU, OLT.name, PON.slot, PON.port)
        .select_from(ONU)
        .join(PON, ONU.pon_id == PON.id)
        .join(OLT, PON.olt_id == OLT.id)
        .where(ONU.rx_power.isnot(None))
        .order_by(ONU.rx_power.asc())
        .limit(limit)
    )
    rows = (await db.execute(_scope(stmt, group, ONU, PON, OLT))).all()
    return [
        WorstONUOut(
            id=onu.id,
            serial_number=onu.serial_number or f"ONU {onu.onu_id}",
            name=onu.name,
            rx_power=onu.rx_power,
            olt_name=olt_name,
            pon_label=f"{slot}/{port}",
            status=onu.status.value,
            tx_power=onu.tx_power,
        )
        for onu, olt_name, slot, port in rows
    ]


@router.get("/olt-list", response_model=list[OLTSummaryOut])
async def olt_list(db: DB, _: CurrentUser, group: GroupScope = None) -> list[OLTSummaryOut]:
    return await build_olt_summaries(db, group)


@router.get("/traffic-history", response_model=list[TrafficHistoryPointOut])
async def traffic_history(db: DB, _: CurrentUser, group: GroupScope = None) -> list[TrafficHistoryPointOut]:
    # Bucket per menit (fleet/grup total) untuk 24 jam terakhir, lalu
    # rata-ratakan ke bucket per jam. Dulu: .limit(60) tanpa filter waktu —
    # grafik "24 jam terakhir" hanya menampilkan ~60 menit terakhir, dan
    # label jamnya UTC (timestamptz diformat apa adanya, 7 jam di belakang
    # WIB). Sekarang: jendela 24 jam penuh, label WIB.
    # Rata-rata (bukan SUM) karena tiap baris adalah snapshot laju sesaat,
    # bukan counter kumulatif — SUM per jam akan mengali ~60x.
    since = datetime.now(timezone.utc) - timedelta(hours=24)
    bucket = func.date_trunc("minute", TrafficHistory.timestamp)
    # Glitch guard: 5 baris dalam 24 jam terakhir mencatat SATU arah
    # bernilai triliunan Mbps (Pemuda 02:35, Sraten 19:37/19:40/09:21,
    # Pemuda 17:06 — arah lainnya normal), gejala klasik glitch delta
    # counter SNMP (wrap/reset) di kolektor. Tanpa guard ini, rata-rata
    # jam 02:00/19:00 ikut meledak dan grafik 24 jam jadi datar.
    # Batas 10 Gbps per arah per OLT jauh di atas laju nyata tertinggi
    # (~0,5 Gbps) tapi membunuh nilai mustahil; arah yang di-glitch
    # diabaikan (NULL, tidak ikut SUM) sementara arah normalnya tetap
    # terhitung. Akar masalah di kolektor SUDAH diperbaiki 2 Des 2026
    # (_counter_rate di adapters/hsgq/snmp.py: counter reset -> 0.0,
    # cap kecepatan interface) dan 93 baris historis sudah dibersihkan
    # (backup traffic_history_glitch_backup_20261202) — guard ini tetap
    # dipertahankan sebagai pertahanan berlapis.
    sane_in = case(
        (and_(TrafficHistory.traffic_in_mbps >= 0, TrafficHistory.traffic_in_mbps < 10000),
         TrafficHistory.traffic_in_mbps),
        else_=None,
    )
    sane_out = case(
        (and_(TrafficHistory.traffic_out_mbps >= 0, TrafficHistory.traffic_out_mbps < 10000),
         TrafficHistory.traffic_out_mbps),
        else_=None,
    )
    stmt = (
        select(
            bucket.label("t"),
            func.coalesce(func.sum(sane_in), 0.0),
            func.coalesce(func.sum(sane_out), 0.0),
        )
        .select_from(TrafficHistory)
        .join(OLT, TrafficHistory.olt_id == OLT.id)
        .where(TrafficHistory.timestamp >= since)
        .group_by(bucket)
        .order_by(bucket.asc())
    )
    rows = (await db.execute(_scope(stmt, group, TrafficHistory, OLT))).all()
    hours: dict[datetime, list[tuple[float, float]]] = {}
    for ts, tin, tout in rows:
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        hour = ts.astimezone(WIB).replace(minute=0, second=0, microsecond=0)
        hours.setdefault(hour, []).append((float(tin), float(tout)))
    points: list[TrafficHistoryPointOut] = []
    for hour in sorted(hours):
        samples = hours[hour]
        gin = round(sum(s[0] for s in samples) / len(samples) / 1000, 3)
        gout = round(sum(s[1] for s in samples) / len(samples) / 1000, 3)
        points.append(
            TrafficHistoryPointOut(
                time=hour.strftime("%H:%M"),
                traffic_in_gbps=gin,
                traffic_out_gbps=gout,
                total_gbps=round(gin + gout, 3),
            )
        )
    return points


@router.get("/groups", response_model=list[str])
async def groups(db: DB, _: CurrentUser) -> list[str]:
    stmt = tenant_scope(select(OLT.group).distinct().order_by(OLT.group), OLT)
    return [g for (g,) in (await db.execute(stmt)).all()]


@router.get("/group-summary", response_model=list[OLTGroupSummaryOut])
async def group_summary(db: DB, _: CurrentUser) -> list[OLTGroupSummaryOut]:
    # OLT counts + traffic per grup.
    olt_stmt = (
        select(
            OLT.group,
            func.count(),
            func.coalesce(func.sum(case((OLT.status == DeviceStatus.ONLINE, 1), else_=0)), 0),
            func.coalesce(func.sum(case((OLT.status == DeviceStatus.OFFLINE, 1), else_=0)), 0),
            func.coalesce(func.sum(OLT.traffic_in_mbps), 0.0),
            func.coalesce(func.sum(OLT.traffic_out_mbps), 0.0),
        )
        .group_by(OLT.group)
        .order_by(OLT.group)
    )
    olt_rows = (await db.execute(tenant_scope(olt_stmt, OLT))).all()

    # ONU counts per grup.
    onu_stmt = (
        select(
            OLT.group,
            func.coalesce(func.sum(PON.total_onu), 0),
            func.coalesce(func.sum(PON.online_onu), 0),
            func.coalesce(func.sum(PON.offline_onu), 0),
            func.coalesce(func.sum(PON.low_rx_onu), 0),
        )
        .select_from(PON)
        .join(OLT, PON.olt_id == OLT.id)
        .group_by(OLT.group)
    )
    onu_stats = {row[0]: row for row in (await db.execute(tenant_scope(onu_stmt, PON, OLT))).all()}

    # Alarm aktif per grup.
    alarm_stmt = (
        select(OLT.group, func.count())
        .select_from(Alarm)
        .join(OLT, Alarm.olt_id == OLT.id)
        .where(Alarm.status != AlarmStatus.CLOSED)
        .group_by(OLT.group)
    )
    alarm_stats = {g: n for g, n in (await db.execute(tenant_scope(alarm_stmt, Alarm, OLT))).all()}

    out: list[OLTGroupSummaryOut] = []
    for grp, total_olt, online_olt, offline_olt, tin, tout in olt_rows:
        onu = onu_stats.get(grp)
        out.append(
            OLTGroupSummaryOut(
                group=grp,
                total_olt=total_olt,
                online_olt=online_olt,
                offline_olt=offline_olt,
                total_onu=onu[1] if onu else 0,
                online_onu=onu[2] if onu else 0,
                offline_onu=onu[3] if onu else 0,
                unknown_onu=max(0, onu[1] - onu[2] - onu[3]) if onu else 0,
                low_rx_onu=onu[4] if onu else 0,
                active_alarms=alarm_stats.get(grp, 0),
                traffic_in_mbps=round(float(tin), 2),
                traffic_out_mbps=round(float(tout), 2),
            )
        )
    return out
