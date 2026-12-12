"""Trafik per pelanggan (GB) — agregasi dari `onu_traffic_daily`.

Definisi (lengkap di ~/workspace/traffic-per-customer/DESIGN.md):
- download = bytes_out (OLT -> ONU, yang DIUNDUH pelanggan),
  upload = bytes_in (ONU -> OLT, yang DIUNGGAH pelanggan).
- 1 GB = 1.000.000.000 byte (desimal, konvensi ISP).
- GB adalah ESTIMASI dari sampel polling ~140 detik: byte = rate sesaat
  x selang antar sampel (selang 1..600 detik saja). BUKAN angka
  billing-grade — jangan dipakai menagih pelanggan.
- Data mulai 2 Des 2026, HSGQ saja (counter SNMP ifTable per-ONU).
  VSOL / HIOSO / C-Data BELUM menyediakan counter per-ONU, jadi
  pelanggan di OLT itu tidak muncul di laporan ini (bukan 0 GB).
- `customers_with_data` = ONU yang punya minimal satu sampel di periode;
  `total_customers` = semua ONU di cakupan (termasuk yang tanpa data).
"""
from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import OLT, ONU, PON, OnuTrafficDaily
from app.services.tenant_scope import tenant_conditions
from app.services.sla import WIB

GB = 1_000_000_000
DATA_SINCE = date(2026, 12, 2)
DATA_SINCE_LABEL = "2 Des 2026"


def _gb(b: int | None) -> float:
    return round((b or 0) / GB, 3)


def _scope(group: str | None, olt_id: str | None) -> list:
    # Tenant wajib (langkah 3): semua model yang ikut join laporan.
    conds = tenant_conditions(ONU, PON, OLT)
    if group:
        conds.append(OLT.group == group)
    if olt_id:
        conds.append(OLT.id == uuid.UUID(olt_id))
    return conds


def _day_range(start: datetime, end: datetime) -> tuple[date, date]:
    """Periode (datetime UTC) -> rentang tanggal WIB untuk kolom `day`."""
    return start.astimezone(WIB).date(), end.astimezone(WIB).date()


def _joins(stmt):
    return (
        stmt.select_from(OnuTrafficDaily)
        .join(ONU, ONU.id == OnuTrafficDaily.onu_id)
        .join(PON, PON.id == ONU.pon_id)
        .join(OLT, OLT.id == PON.olt_id)
    )


def base_traffic_notes() -> list[str]:
    """Catatan statis laporan trafik (selalu ditampilkan) — polish #24 (sisa).

    Dipisah dari ``compute_traffic`` supaya teksnya bisa diuji murni.
    Isi: 3 Des 2026 DIHAPUS (artefak 119x uplink) — tanggal itu kosong;
    4 Des 2026 dihitung ULANG dari data pasca-perbaikan (tidak kosong).
    """
    return [
        f"Data trafik per pelanggan mulai {DATA_SINCE_LABEL}.",
        "Sumber: counter SNMP per-ONU (OLT HSGQ). VSOL, HIOSO, dan C-Data "
        "belum menyediakan counter per-ONU — pelanggan di OLT itu tidak "
        "muncul di laporan ini (bukan 0 GB).",
        "GB adalah estimasi dari sampel polling sekitar 140 detik "
        "(byte = rate sesaat x selang antar sampel), bukan angka billing.",
        # Polish #24 (sisa, 4 Des 2026): data 3 Des 2026 DIHAPUS karena
        # terbukti kembung (artefak pengukuran: jumlah per-ONU 119x uplink
        # OLT). Data 4 Des 2026 terakumulasi ULANG setelah perbaikan
        # (penjaga rekonsiliasi di scheduler membuang rate yang tidak
        # rekonsiliasi) — 4 Des TIDAK kosong di laporan ini, hanya 3 Des
        # yang kosong.
        "Data 3 Des 2026 dihapus (artefak pengukuran, jumlah per-ONU "
        "119x uplink) — tanggal itu kosong di laporan ini. Data 4 Des 2026 "
        "dihitung ulang dari data yang terakumulasi setelah perbaikan "
        "(tidak kosong).",
    ]


async def compute_traffic(
    db: AsyncSession,
    start: datetime,
    end: datetime,
    group: str | None = None,
    olt_id: str | None = None,
    limit_top: int = 20,
) -> dict:
    """Agregasi trafik per pelanggan untuk satu periode."""
    start_day, end_day = _day_range(start, end)
    scope = _scope(group, olt_id)
    total_customers = (
        await db.execute(
            select(func.count(ONU.id))
            .select_from(ONU)
            .join(PON, PON.id == ONU.pon_id)
            .join(OLT, OLT.id == PON.olt_id)
            .where(*scope)
        )
    ).scalar_one()
    # Jendela kosong: resolve_period mengembalikan start == end == baseline
    # untuk periode yang seluruhnya sebelum data mulai dikumpulkan.
    # day-granularity tidak boleh mengubahnya jadi "satu hari penuh".
    if start >= end:
        return {
            "fleet": {
                "download_gb": 0.0,
                "upload_gb": 0.0,
                "total_gb": 0.0,
                "customers_with_data": 0,
                "total_customers": int(total_customers),
                "avg_gb_per_customer": 0.0,
                "coverage_first": None,
                "coverage_last": None,
                "data_since": DATA_SINCE_LABEL,
            },
            "by_area": [],
            "by_olt": [],
            "top_talkers": [],
            "daily": [],
            "notes": [
                f"Data trafik per pelanggan mulai {DATA_SINCE_LABEL}.",
                "Periode ini seluruhnya sebelum data trafik mulai "
                "dikumpulkan — hasil kosong.",
            ],
        }
    day_cond = [
        OnuTrafficDaily.day >= start_day,
        OnuTrafficDaily.day <= end_day,
        *tenant_conditions(OnuTrafficDaily),
    ]

    # --- Fleet: total GB + cakupan ---
    tot = (
        await db.execute(
            _joins(
                select(
                    func.coalesce(func.sum(OnuTrafficDaily.bytes_in), 0),
                    func.coalesce(func.sum(OnuTrafficDaily.bytes_out), 0),
                    func.count(func.distinct(OnuTrafficDaily.onu_id)),
                    func.min(OnuTrafficDaily.first_sample_at),
                    func.max(OnuTrafficDaily.last_sample_at),
                )
            ).where(*day_cond, *scope)
        )
    ).one()
    bytes_in, bytes_out, with_data, cov_first, cov_last = tot
    total_gb = _gb(bytes_in) + _gb(bytes_out)
    fleet = {
        "download_gb": _gb(bytes_out),
        "upload_gb": _gb(bytes_in),
        "total_gb": round(total_gb, 3),
        "customers_with_data": int(with_data),
        "total_customers": int(total_customers),
        "avg_gb_per_customer": round(total_gb / with_data, 3) if with_data else 0.0,
        "coverage_first": cov_first,
        "coverage_last": cov_last,
        "data_since": DATA_SINCE_LABEL,
    }

    # --- Per area ---
    by_area = []
    for r in (
        await db.execute(
            _joins(
                select(
                    OLT.group,
                    func.coalesce(func.sum(OnuTrafficDaily.bytes_in), 0),
                    func.coalesce(func.sum(OnuTrafficDaily.bytes_out), 0),
                    func.count(func.distinct(OnuTrafficDaily.onu_id)),
                )
            )
            .where(*day_cond, *scope)
            .group_by(OLT.group)
            .order_by(func.sum(OnuTrafficDaily.bytes_in + OnuTrafficDaily.bytes_out).desc())
        )
    ).all():
        by_area.append(
            {
                "area": r[0],
                "download_gb": _gb(r[2]),
                "upload_gb": _gb(r[1]),
                "total_gb": _gb(r[1] + r[2]),
                "customers_with_data": int(r[3]),
                "total_customers": 0,  # diisi dari hitungan ONU di bawah
            }
        )
    for r in (
        await db.execute(
            select(OLT.group, func.count(ONU.id))
            .select_from(ONU)
            .join(PON, PON.id == ONU.pon_id)
            .join(OLT, OLT.id == PON.olt_id)
            .where(*scope)
            .group_by(OLT.group)
        )
    ).all():
        for a in by_area:
            if a["area"] == r[0]:
                a["total_customers"] = int(r[1])

    # --- Per OLT ---
    by_olt = []
    for r in (
        await db.execute(
            _joins(
                select(
                    OLT.id,
                    OLT.name,
                    OLT.ip_address,
                    OLT.group,
                    func.coalesce(func.sum(OnuTrafficDaily.bytes_in), 0),
                    func.coalesce(func.sum(OnuTrafficDaily.bytes_out), 0),
                    func.count(func.distinct(OnuTrafficDaily.onu_id)),
                )
            )
            .where(*day_cond, *scope)
            .group_by(OLT.id, OLT.name, OLT.ip_address, OLT.group)
            .order_by(func.sum(OnuTrafficDaily.bytes_in + OnuTrafficDaily.bytes_out).desc())
        )
    ).all():
        by_olt.append(
            {
                "olt_id": r[0],
                "olt_name": r[1],
                "olt_ip": r[2],
                "group": r[3],
                "download_gb": _gb(r[5]),
                "upload_gb": _gb(r[4]),
                "total_gb": _gb(r[4] + r[5]),
                "customers_with_data": int(r[6]),
                "total_customers": 0,
            }
        )
    for r in (
        await db.execute(
            select(OLT.id, func.count(ONU.id))
            .select_from(ONU)
            .join(PON, PON.id == ONU.pon_id)
            .join(OLT, OLT.id == PON.olt_id)
            .where(*scope)
            .group_by(OLT.id)
        )
    ).all():
        for o in by_olt:
            if o["olt_id"] == r[0]:
                o["total_customers"] = int(r[1])

    # --- Pelanggan terberat ---
    top_talkers = []
    for r in (
        await db.execute(
            _joins(
                select(
                    ONU.id,
                    ONU.onu_id,
                    ONU.name,
                    ONU.status,
                    ONU.traffic_in_mbps,
                    ONU.traffic_out_mbps,
                    PON.slot,
                    PON.port,
                    OLT.id,
                    OLT.name,
                    OLT.ip_address,
                    OLT.group,
                    func.sum(OnuTrafficDaily.bytes_in),
                    func.sum(OnuTrafficDaily.bytes_out),
                )
            )
            .where(*day_cond, *scope)
            .group_by(
                ONU.id, ONU.onu_id, ONU.name, ONU.status,
                ONU.traffic_in_mbps, ONU.traffic_out_mbps,
                PON.slot, PON.port, OLT.id, OLT.name, OLT.ip_address, OLT.group,
            )
            .order_by(
                func.sum(OnuTrafficDaily.bytes_in + OnuTrafficDaily.bytes_out).desc()
            )
            .limit(limit_top)
        )
    ).all():
        top_talkers.append(
            {
                "onu_id": r[0],
                "onu_index": r[1],
                "onu_name": r[2],
                "status": r[3].value if hasattr(r[3], "value") else str(r[3]),
                "olt_id": r[8],
                "olt_name": r[9],
                "olt_ip": r[10],
                "pon_label": f"{r[6]}/{r[7]}",
                "group": r[11],
                "download_gb": _gb(r[13]),
                "upload_gb": _gb(r[12]),
                "total_gb": _gb(r[12] + r[13]),
                "rate_in_mbps": r[4],
                "rate_out_mbps": r[5],
            }
        )

    # --- Per hari (untuk grafik) ---
    daily = []
    for r in (
        await db.execute(
            _joins(
                select(
                    OnuTrafficDaily.day,
                    func.coalesce(func.sum(OnuTrafficDaily.bytes_in), 0),
                    func.coalesce(func.sum(OnuTrafficDaily.bytes_out), 0),
                )
            )
            .where(*day_cond, *scope)
            .group_by(OnuTrafficDaily.day)
            .order_by(OnuTrafficDaily.day)
        )
    ).all():
        daily.append(
            {
                "day": r[0],
                "download_gb": _gb(r[2]),
                "upload_gb": _gb(r[1]),
                "total_gb": _gb(r[1] + r[2]),
            }
        )

    notes = base_traffic_notes()
    if with_data == 0:
        if end_day < DATA_SINCE:
            notes.append(
                "Periode ini seluruhnya sebelum data trafik mulai dikumpulkan "
                f"({DATA_SINCE_LABEL}) — hasil kosong."
            )
        else:
            notes.append(
                "Tidak ada pelanggan dengan data trafik di periode/cakupan ini."
            )
    elif cov_first is not None and cov_last is not None:
        notes.append(
            "Cakupan data: "
            f"{cov_first.astimezone(WIB).strftime('%d %b %Y %H:%M')} s.d. "
            f"{cov_last.astimezone(WIB).strftime('%d %b %Y %H:%M')} WIB."
        )
    if start_day <= DATA_SINCE <= end_day:
        notes.append(
            "Hari pertama pengumpulan (2 Des 2026) bersifat parsial — "
            "data baru mengalir sejak siang hari."
        )

    return {
        "fleet": fleet,
        "by_area": by_area,
        "by_olt": by_olt,
        "top_talkers": top_talkers,
        "daily": daily,
        "notes": notes,
    }


async def compute_traffic_csv_rows(
    db: AsyncSession,
    start: datetime,
    end: datetime,
    group: str | None = None,
    olt_id: str | None = None,
) -> list[dict]:
    """Satu baris per pelanggan dalam cakupan, urut total GB terbanyak."""
    if start >= end:
        return []
    start_day, end_day = _day_range(start, end)
    scope = _scope(group, olt_id)
    rows = []
    for r in (
        await db.execute(
            _joins(
                select(
                    ONU.id,
                    ONU.onu_id,
                    ONU.name,
                    ONU.status,
                    PON.slot,
                    PON.port,
                    OLT.name,
                    OLT.ip_address,
                    OLT.group,
                    func.sum(OnuTrafficDaily.bytes_in),
                    func.sum(OnuTrafficDaily.bytes_out),
                    func.sum(OnuTrafficDaily.samples),
                    func.min(OnuTrafficDaily.first_sample_at),
                    func.max(OnuTrafficDaily.last_sample_at),
                )
            )
            .where(
                OnuTrafficDaily.day >= start_day,
                OnuTrafficDaily.day <= end_day,
                *tenant_conditions(OnuTrafficDaily),
                *scope,
            )
            .group_by(
                ONU.id, ONU.onu_id, ONU.name, ONU.status,
                PON.slot, PON.port, OLT.name, OLT.ip_address, OLT.group,
            )
            .order_by(
                func.sum(OnuTrafficDaily.bytes_in + OnuTrafficDaily.bytes_out).desc()
            )
        )
    ).all():
        rows.append(
            {
                "onu_id": r[0],
                "onu_index": r[1],
                "onu_name": r[2],
                "status": r[3].value if hasattr(r[3], "value") else str(r[3]),
                "pon_label": f"{r[4]}/{r[5]}",
                "olt_name": r[6],
                "olt_ip": r[7],
                "group": r[8],
                "bytes_in": int(r[9] or 0),
                "bytes_out": int(r[10] or 0),
                "samples": int(r[11] or 0),
                "first_sample_at": r[12],
                "last_sample_at": r[13],
            }
        )
    return rows
