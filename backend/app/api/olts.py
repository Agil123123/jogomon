"""CRUD OLT + traversal hierarki (PON → ONU → history).

Read endpoint terbuka untuk semua user ter-autentikasi; tulis (provision /
update / hapus) khusus admin. Kredensial dikirim client sebagai plain-text di
body HTTPS, disimpan terenkripsi Fernet (`services.crypto.encrypt`), dan tidak
pernah dikirim balik dalam bentuk apapun.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models import (
    Alarm,
    AlarmStatus,
    AlarmType,
    ONU,
    OLT,
    ONUOpticalHistory,
    PON,
    TrafficHistory,
    UplinkPort,
)
from app.services.onu_pruning import LAST_SEEN_THRESHOLD_HOURS
from app.schemas import (
    ActionResult,
    OltTestConnectionRequest,
    OltTestConnectionResult,
    ONUDetailOut,
    ONUHistoryOut,
    OLTCreate,
    OLTDetailOut,
    OLTSummaryOut,
    OLTUpdate,
    PONDetailOut,
    TrafficHistoryPointOut,
)
from app.services.auth import AdminUser, CurrentUser
from app.services.crypto import encrypt
from app.services.olt_probe import run_probe
from app.services.tenant_scope import scope as tenant_scope
from app.services.tenant_scope import scoped_get, stamp

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/olts", tags=["olts"])

DB = Annotated[AsyncSession, Depends(get_db)]


async def _get_olt(db: AsyncSession, olt_id: uuid.UUID) -> OLT:
    olt = await scoped_get(db, OLT, olt_id)
    if olt is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "OLT tidak ditemukan")
    return olt


async def _summary_for(db: AsyncSession, olts: list[OLT]) -> list[OLTSummaryOut]:
    """Lengkapi ringkasan OLT dengan agregat PON/ONU/alarm dalam 2 query total."""
    if not olts:
        return []
    ids = [o.id for o in olts]

    pon_stats: dict[uuid.UUID, tuple] = {}
    for row in (
        await db.execute(
            tenant_scope(select(
                PON.olt_id,
                func.count(),
                func.coalesce(func.sum(PON.total_onu), 0),
                func.coalesce(func.sum(PON.online_onu), 0),
                func.coalesce(func.sum(PON.offline_onu), 0),
                func.coalesce(func.sum(PON.low_rx_onu), 0),
            )
            .where(PON.olt_id.in_(ids))
            .group_by(PON.olt_id), PON)
        )
    ).all():
        pon_stats[row[0]] = row

    alarm_stats: dict[uuid.UUID, int] = {
        row[0]: row[1]
        for row in (
            await db.execute(
                tenant_scope(select(Alarm.olt_id, func.count())
                .where(
                    Alarm.olt_id.in_(ids),
                    Alarm.status != AlarmStatus.CLOSED,
                )
                .group_by(Alarm.olt_id), Alarm)
            )
        ).all()
    }

    out: list[OLTSummaryOut] = []
    for o in olts:
        s = pon_stats.get(o.id)
        out.append(
            OLTSummaryOut(
                id=o.id,
                name=o.name,
                vendor=o.vendor,
                group=o.group,
                ip_address=o.ip_address,
                status=o.status.value,
                cpu_usage=o.cpu_usage,
                memory_usage=o.memory_usage,
                temperature=o.temperature,
                uptime=o.uptime,
                last_poll=o.last_poll,
                traffic_in_mbps=o.traffic_in_mbps,
                traffic_out_mbps=o.traffic_out_mbps,
                pon_count=s[1] if s else 0,
                total_onu=s[2] if s else 0,
                online_onu=s[3] if s else 0,
                offline_onu=s[4] if s else 0,
                low_rx_onu=s[5] if s else 0,
                active_alarms=alarm_stats.get(o.id, 0),
            )
        )
    return out


def _pon_out(pon: PON, traffic_available: bool = False) -> PONDetailOut:
    return PONDetailOut(
        id=pon.id,
        olt_id=pon.olt_id,
        slot=pon.slot,
        port=pon.port,
        status=pon.status.value,
        total_onu=pon.total_onu,
        online_onu=pon.online_onu,
        offline_onu=pon.offline_onu,
        low_rx_onu=pon.low_rx_onu,
        last_poll=pon.last_poll,
        traffic_in_mbps=pon.traffic_in_mbps,
        traffic_out_mbps=pon.traffic_out_mbps,
        traffic_available=traffic_available,
    )


@router.get("", response_model=list[OLTSummaryOut])
async def list_olts(
    db: DB,
    group: str | None = Query(default=None, description="Filter site cluster"),
    _: CurrentUser = None,
) -> list[OLTSummaryOut]:
    stmt = tenant_scope(select(OLT).order_by(OLT.name), OLT)
    if group:
        stmt = stmt.where(OLT.group == group)
    olts = list((await db.execute(stmt)).scalars().all())
    return await _summary_for(db, olts)


@router.post("", response_model=OLTSummaryOut, status_code=status.HTTP_201_CREATED)
async def create_olt(payload: OLTCreate, db: DB, _: AdminUser) -> OLTSummaryOut:
    dup = (
        await db.execute(
            tenant_scope(select(OLT.id).where(
                (OLT.name == payload.name) | (OLT.ip_address == payload.ip_address)
            ), OLT)
        )
    ).first()
    if dup is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Nama atau IP OLT sudah terdaftar")

    olt = stamp(OLT(
        **payload.model_dump(exclude={"ssh_password", "snmp_community", "web_password"}),
        ssh_password=encrypt(payload.ssh_password),
        snmp_community=encrypt(payload.snmp_community),
        web_password=encrypt(payload.web_password),
    ))
    db.add(olt)
    await db.commit()
    await db.refresh(olt)
    logger.info("OLT provisioned: %s (%s)", olt.name, olt.ip_address)
    return (await _summary_for(db, [olt]))[0]


@router.post("/test-connection", response_model=OltTestConnectionResult)
async def test_connection(payload: OltTestConnectionRequest, _: AdminUser) -> OltTestConnectionResult:
    """Probe identifikasi read-only (wizard "Tambah OLT").

    Hanya menyambung + membaca identifikasi (banner / `show version` /
    sysDescr). Tidak mengubah konfigurasi perangkat dan tidak menyimpan
    apa pun ke database. Kredensial tidak di-log dan tidak dikembalikan.
    Batas waktu keras 15 detik (lihat `services.olt_probe`).
    """
    logger.info("Test koneksi OLT %s via %s (admin)", payload.ip_address, payload.protocol)
    result = await run_probe(
        payload.protocol,
        payload.ip_address,
        payload.port,
        payload.username or "",
        payload.password or "",
    )
    result.pop("_debug_text", None)
    return OltTestConnectionResult(**result)


@router.get("/{olt_id}", response_model=OLTDetailOut)
async def get_olt(olt_id: uuid.UUID, db: DB, _: CurrentUser) -> OLTDetailOut:
    olt = await _get_olt(db, olt_id)
    pons = (
        (
            await db.execute(
                tenant_scope(select(PON).where(PON.olt_id == olt_id).order_by(PON.slot, PON.port), PON)
            )
        )
        .scalars()
        .all()
    )
    # Blocker 1: PON mana yang punya data trafik per-ONU (ada ONU dengan
    # traffic_in/out tidak NULL). Satu query agregat untuk semua PON OLT
    # ini — data-driven, bukan dari vendor. PON tanpa data tampil "—" di UI.
    traffic_pon_ids: set[uuid.UUID] = set()
    if pons:
        traffic_pon_ids = set(
            (
                await db.execute(
                    tenant_scope(select(ONU.pon_id)
                    .where(
                        ONU.pon_id.in_([p.id for p in pons]),
                        (ONU.traffic_in_mbps.isnot(None))
                        | (ONU.traffic_out_mbps.isnot(None)),
                    )
                    .distinct(), ONU)
                )
            )
            .scalars()
            .all()
        )
    uplinks = (
        (
            await db.execute(
                tenant_scope(select(UplinkPort)
                .where(UplinkPort.olt_id == olt_id)
                .order_by(UplinkPort.name), UplinkPort)
            )
        )
        .scalars()
        .all()
    )
    [summary] = await _summary_for(db, [olt])
    return OLTDetailOut(
        **summary.model_dump(),
        ssh_enabled=olt.ssh_enabled,
        snmp_enabled=olt.snmp_enabled,
        ssh_port=olt.ssh_port,
        snmp_port=olt.snmp_port,
        firmware=olt.firmware,
        description=olt.description,
        last_error=olt.last_error,
        # A3 (Remote OLT): info akses perangkat (web/SSH/telnet).
        web_enabled=olt.web_enabled,
        web_port=olt.web_port,
        telnet_enabled=olt.telnet_enabled,
        telnet_port=olt.telnet_port,
        ssh_username=olt.ssh_username,
        uplinks=[
            {
                "id": u.id,
                "name": u.name,
                "type": u.type,
                "status": u.status.value,
                "speed_gbps": u.speed_gbps,
                "traffic_in_mbps": u.traffic_in_mbps,
                "traffic_out_mbps": u.traffic_out_mbps,
                "utilization_percent": u.utilization_percent,
            }
            for u in uplinks
        ],
        traffic_history=[
            TrafficHistoryPointOut(
                time=row.timestamp.strftime("%H:%M"),
                traffic_in_gbps=round(float(row.traffic_in_mbps) / 1000, 3),
                traffic_out_gbps=round(float(row.traffic_out_mbps) / 1000, 3),
                total_gbps=round(float(row.traffic_in_mbps + row.traffic_out_mbps) / 1000, 3),
            )
            for row in (
                await db.execute(
                    tenant_scope(select(TrafficHistory)
                    .where(
                        TrafficHistory.olt_id == olt_id,
                        # Guard yang sama seperti dashboard: buang baris
                        # glitch (> 10 Gbps per arah — mustahil di fleet ini,
                        # semua uplink 1 Gbps). Akar masalah di kolektor
                        # sudah diperbaiki 2 Des 2026 (_counter_rate di
                        # adapters/hsgq/snmp.py) dan 93 baris historis
                        # sudah dibersihkan; guard ini pertahanan berlapis.
                        TrafficHistory.traffic_in_mbps < 10000,
                        TrafficHistory.traffic_out_mbps < 10000,
                    )
                    .order_by(TrafficHistory.timestamp.desc())
                    .limit(60), TrafficHistory)
                )
            )
            .scalars()
            .all()[::-1]
        ],
        pons=[_pon_out(p, traffic_available=p.id in traffic_pon_ids) for p in pons],
    )


@router.put("/{olt_id}", response_model=OLTSummaryOut)
async def update_olt(
    olt_id: uuid.UUID, payload: OLTUpdate, db: DB, _: AdminUser
) -> OLTSummaryOut:
    """Merge partial — field yang tidak dikirim tidak diubah."""
    olt = await _get_olt(db, olt_id)
    data = payload.model_dump(exclude_unset=True)
    data.pop("tenant_id", None)  # tenant tidak pernah dari client
    for field in ("ssh_password", "snmp_community", "web_password"):
        if field in data:
            value = data.pop(field)
            if value:  # string kosong = jangan ubah, bukan hapus kredensial
                setattr(olt, field, encrypt(value))
    for field, value in data.items():
        setattr(olt, field, value)
    await db.commit()
    await db.refresh(olt)
    return (await _summary_for(db, [olt]))[0]


@router.delete("/{olt_id}", response_model=ActionResult)
async def delete_olt(olt_id: uuid.UUID, db: DB, _: AdminUser) -> ActionResult:
    olt = await _get_olt(db, olt_id)
    name = olt.name
    await db.delete(olt)
    await db.commit()
    logger.info("OLT dihapus: %s", name)
    return ActionResult(message=f"OLT {name} dihapus")


@router.get("/{olt_id}/pons/{pon_id}", response_model=list[ONUDetailOut])
async def list_pon_onus(
    olt_id: uuid.UUID, pon_id: uuid.UUID, db: DB, _: CurrentUser
) -> list[ONUDetailOut]:
    await _get_olt(db, olt_id)
    pon = await scoped_get(db, PON, pon_id)
    if pon is None or pon.olt_id != olt_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "PON tidak ditemukan")
    onus = (
        (await db.execute(tenant_scope(select(ONU).where(ONU.pon_id == pon_id).order_by(ONU.onu_id), ONU)))
        .scalars()
        .all()
    )
    # Alasan disconnect: utamakan kolom ONU (ditulis poller tiap siklus
    # dari deregister_reason snapshot); fallback ke alarm LOS yang masih
    # open kalau kolomnya kosong.
    reasons: dict[uuid.UUID, str] = {}
    if onus:
        rows = (
            await db.execute(
                tenant_scope(select(Alarm.onu_id, Alarm.disconnect_reason).where(
                    Alarm.pon_id == pon_id,
                    Alarm.type == AlarmType.LOS,
                    Alarm.status != AlarmStatus.CLOSED,
                    Alarm.disconnect_reason.is_not(None),
                ), Alarm)
            )
        ).all()
        reasons = {onu_id: reason for onu_id, reason in rows if onu_id is not None}
    # Sinyal stale (bug #3): `is_stale` = sudah tidak terlihat di snapshot
    # live lebih lama dari ambang pruning (LAST_SEEN_THRESHOLD_HOURS, 1 jam
    # — sama dengan kriteria deleter `find_candidates`). Hitungan live PON
    # (total/online/offline dari tabel `pons`) TIDAK dikembalikan di sini:
    # endpoint ini mengembalikan list murni (kontrak lama); frontend
    # mengambil hitungan live dari `GET /olts/{id}` (OLTDetailOut.pons)
    # yang sudah dipanggil halaman detail OLT, lalu menampilkannya
    # berdampingan dengan jumlah baris daftar + jumlah stale.
    now = datetime.now(timezone.utc)
    return [
        ONUDetailOut(
            id=o.id,
            pon_id=o.pon_id,
            onu_id=str(o.onu_id),
            serial_number=o.serial_number,
            name=o.name,
            status=o.status.value,
            rx_power=o.rx_power,
            tx_power=o.tx_power,
            olt_rx_power=o.olt_rx_power,
            olt_tx_power=o.olt_tx_power,
            distance=o.distance,
            last_seen=o.last_seen,
            traffic_in_mbps=o.traffic_in_mbps,
            traffic_out_mbps=o.traffic_out_mbps,
            disconnect_reason=o.disconnect_reason or reasons.get(o.id),
            last_seen_live=o.last_seen_live,
            is_stale=is_onu_stale(o, now),
            duplicate_of_onu_id=duplicate_of_map(onus, now).get(o.id),
        )
        for o in onus
    ]


def duplicate_of_map(
    onus: list[ONU], now: datetime
) -> dict[uuid.UUID, str]:
    """Peta onu.id → nomor ONU live untuk baris duplikat serial (polish #20).

    Satu serial yang sama bisa muncul 2x di PON yang sama — satu baris live
    (nama asli, last_seen_live segar) + satu baris stale (placeholder,
    last_seen_live tua). Itu terjadi bila ONU terdaftar ulang dengan nomor
    ONU berbeda (mis. Sraten pasca snapshot beku); upsert berkey
    (pon_id, onu_id) tidak bisa menggabungkan keduanya. Baris stale TIDAK
    dihapus di sini (Sraten dikecualikan dari pruning selamanya) — tapi
    ditandai supaya frontend bisa menjelaskan "Duplikat serial ONU <n>
    (masih aktif)". Hanya baris STALE yang serialnya juga dimiliki baris
    segar di PON yang sama yang ditandai; bila semua baris dengan serial
    itu stale (tidak ada yang live), tidak ada yang ditandai.
    """
    stale_flags = {o.id: is_onu_stale(o, now) for o in onus}
    by_serial: dict[str, list[ONU]] = {}
    for o in onus:
        if o.serial_number:
            by_serial.setdefault(o.serial_number, []).append(o)

    def _live_key(o: ONU) -> datetime:
        ref = o.last_seen_live or o.created_at
        if ref is None:
            return datetime.min.replace(tzinfo=timezone.utc)
        return ref if ref.tzinfo is not None else ref.replace(tzinfo=timezone.utc)

    duplicate_of: dict[uuid.UUID, str] = {}
    for group in by_serial.values():
        if len(group) < 2:
            continue
        fresh = [o for o in group if not stale_flags[o.id]]
        if not fresh:
            continue
        live = max(fresh, key=_live_key)
        for o in group:
            if stale_flags[o.id]:
                duplicate_of[o.id] = str(live.onu_id)
    return duplicate_of


def is_onu_stale(
    o: ONU,
    now: datetime,
    threshold_hours: float = LAST_SEEN_THRESHOLD_HOURS,
) -> bool:
    """True bila ONU sudah tidak terlihat di snapshot live melewati ambang
    (bug #3, 4 Des 2026). Murni — dipakai `list_pon_onus` + unit test.

    Definisi SAMA dengan kriteria deleter `find_candidates` di
    app.services.onu_pruning: penanda utama `last_seen_live`, fallback
    ke `created_at` bila NULL. Bedanya dengan deleter: bila KEDUANYA
    NULL (tidak ada penanda waktu sama sekali), deleter MELEWATI baris
    itu (fail-closed, jangan hapus yang tidak bisa dinilai), sementara
    fungsi ini mengembalikan True (fail-visible — tampilkan sebagai
    stale supaya operator melihatnya, bukan menyembunyikannya).
    """
    ref = o.last_seen_live if o.last_seen_live is not None else o.created_at
    if ref is None:
        return True
    ref_utc = ref if ref.tzinfo is not None else ref.replace(tzinfo=timezone.utc)
    now_utc = now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)
    return now_utc - ref_utc >= timedelta(hours=threshold_hours)


@router.get(
    "/{olt_id}/pons/{pon_id}/onus/{onu_id}/history",
    response_model=list[ONUHistoryOut],
)
async def onu_history(
    olt_id: uuid.UUID,
    pon_id: uuid.UUID,
    onu_id: uuid.UUID,
    db: DB,
    _: CurrentUser = None,
    limit: int = Query(default=200, ge=1, le=2000),
) -> list[ONUHistoryOut]:
    """Time-series Rx/Tx satu ONU, urut waktu naik (untuk grafik tren)."""
    await _get_olt(db, olt_id)
    pon = await scoped_get(db, PON, pon_id)
    if pon is None or pon.olt_id != olt_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "PON tidak ditemukan")
    onu = await scoped_get(db, ONU, onu_id)
    if onu is None or onu.pon_id != pon_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "ONU tidak ditemukan")

    rows = (
        (
            await db.execute(
                tenant_scope(select(ONUOpticalHistory)
                .where(ONUOpticalHistory.onu_id == onu_id)
                .order_by(ONUOpticalHistory.timestamp.desc())
                .limit(limit), ONUOpticalHistory)
            )
        )
        .scalars()
        .all()
    )
    return [
        ONUHistoryOut(timestamp=r.timestamp, rx_power=r.rx_power, tx_power=r.tx_power)
        for r in reversed(rows)
    ]

