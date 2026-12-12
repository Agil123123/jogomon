"""SLA/QoS dari tabel `alarms` — uptime, waktu mati, rata-rata perbaikan,
jumlah kejadian putus.

Cara hitung (lengkap di ~/workspace/sla-report/DESIGN.md; ringkasnya juga
ditampilkan di UI, pakai bahasa yang mudah dibaca):
- Waktu mati per ONU = gabungan interval LOS miliknya sendiri + LOS
  level-PON untuk PON-nya + `olt_unreachable` untuk OLT-nya, dibatasi ke
  periode yang dipilih. Interval yang waktunya bersamaan digabung supaya
  tidak dihitung dua kali.
- Uptime % = (periode - waktu mati) / periode. Dihitung dari periode penuh
  untuk semua ONU di fleet saat ini (`onus.created_at` tidak bisa dipakai
  — collector membuat ulang baris, jadi tidak bisa tahu kapan ONU
  benar-benar ditambah).
- Rata-rata perbaikan = mean DAN median (closed_at - created_at) atas alarm
  LOS yang TUTUP dalam periode (waktu sampai pulih, bukan sampai ada yang
  menanggapi). Alarm yang masih aktif tidak masuk.
- Kejadian = baris alarm (satu baris = satu kejadian). PON mati = 1
  kejadian, OLT mati = 1 kejadian. `occurrence_count` tidak dikali.
- high_attenuation = "sinyal lemah", BUKAN waktu mati (ONU tetap online).
  Dilaporkan terpisah.
- Koreksi alarm aktif: kalau alarm LOS masih aktif dan `onus.last_seen`
  ada + lebih tua dari `created_at`, pakai `last_seen` sebagai awal waktu
  mati (alarm sempat dibuat ulang massal 25 Nov 2026 saat evaluator
  di-restart).

Tidak ada tabel DB baru — agregasi live dari `alarms` (84 ribu baris).
Fungsi-fungsi di sini murni (tidak menyentuh DB) kecuali `compute_sla`,
supaya gampang diuji dan direkonsiliasi.
"""
from __future__ import annotations

import calendar
import statistics
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import OLT, ONU, PON, Alarm
from app.services.tenant_scope import scope as tenant_scope

WIB = ZoneInfo("Asia/Jakarta")

# Alasan LOS yang tidak tercatat (alarm dari sebelum wiring
# disconnect_reason, 25 Nov 2026, atau collector tidak tahu alasannya).
REASON_UNKNOWN = "(tanpa alasan tercatat)"
REASON_PON_DOWN = "PON mati (pon_down)"
REASON_OLT_DOWN = "OLT tidak terjangkau (olt_unreachable)"

# Label yang mudah dibaca untuk kode alasan putus (disconnect_reason).
# Format: "arti dalam bahasa sehari-hari (kode asli)" — kodenya tetap
# ditampilkan supaya yang teknis tetap bisa mencocokkan ke alarm.
REASON_LABELS = {
    "dying_gasp": "Listrik mati (dying gasp)",
    "laser_out": "Fiber putus / LOS (laser out)",
    "timeout": "Timeout — ONU tidak merespons",
    "onu_dereg": "ONU lepas registrasi (onu_dereg)",
    "manual_reboot": "Reboot manual (manual_reboot)",
    "pon_down": REASON_PON_DOWN,
    "olt_unreachable": REASON_OLT_DOWN,
}


def reason_label(raw: str | None) -> str:
    """Ubah kode alasan putus menjadi label yang mudah dibaca."""
    if not raw:
        return REASON_UNKNOWN
    return REASON_LABELS.get(raw, raw)


# Tanggal reset SLA (disetujui user 2 Des 2026): perhitungan SLA dimulai
# dari tanggal ini. Alarm sebelum tanggal ini TIDAK dihitung, tapi tetap
# tersimpan di tabel alarms (riwayat alarm tidak dihapus — halaman alarm
# tetap menampilkan riwayat lama). Untuk mengubah / mencabut baseline,
# ubah tanggal ini (atau set ke None untuk menghitung dari seluruh
# riwayat). Nilai ini awal hari dalam WIB.
SLA_BASELINE = datetime(2026, 12, 2, 0, 0, tzinfo=WIB)
SLA_BASELINE_LABEL = "2 Des 2026"

# ONU dengan downtime di atas ambang ini dicurigai idle/nonaktif,
# bukan pelanggan yang sedang komplain.
LIKELY_IDLE_FRACTION = 0.90


# --------------------------------------------------------------------------
# Periode
# --------------------------------------------------------------------------

def resolve_period(
    period: str | None = None, month: str | None = None
) -> tuple[datetime, datetime, str]:
    """Kembalikan (start, end, label). `end` selalu "sekarang" untuk periode
    relatif; untuk bulan kalender, batasnya dalam WIB (laporan Kominfo
    memakai waktu lokal). Kalau `month` dikasih, dia menang atas `period`.

    Sejak reset 2 Des 2026, awal periode dijepit ke SLA_BASELINE — alarm
    sebelum tanggal itu tidak dihitung. Kalau seluruh periode yang diminta
    ada sebelum baseline, kembalikan jendela kosong (start == end ==
    baseline) dan labelnya menandai itu; compute_sla mengembalikan hasil
    kosong dengan penjelasan di notes.
    """
    now = datetime.now(timezone.utc)
    if month:
        parts = month.split("-")
        if len(parts) != 2 or len(parts[0]) != 4 or len(parts[1]) != 2:
            raise ValueError("month harus format YYYY-MM, mis. 2026-11")
        try:
            year, mon = int(parts[0]), int(parts[1])
        except ValueError:
            raise ValueError("month harus format YYYY-MM, mis. 2026-11") from None
        if not 1 <= mon <= 12 or year < 2000 or year > 2100:
            raise ValueError("month harus format YYYY-MM, mis. 2026-11")
        last_day = calendar.monthrange(year, mon)[1]
        start_wib = datetime(year, mon, 1, tzinfo=WIB)
        end_wib = datetime(year, mon, last_day, 23, 59, 59, 999999, tzinfo=WIB)
        label = f"Bulan {start_wib.strftime('%B %Y')}"
        start = start_wib.astimezone(timezone.utc)
        end = end_wib.astimezone(timezone.utc)
        if end > now:
            end = now
    else:
        days = {"7d": 7, "30d": 30, "90d": 90}.get(period or "30d")
        if days is None:
            raise ValueError("period harus 7d, 30d, atau 90d")
        start = now - timedelta(days=days)
        end = now
        label = f"{days} hari terakhir"
    # Jepit ke baseline reset SLA.
    if SLA_BASELINE is not None:
        baseline_utc = SLA_BASELINE.astimezone(timezone.utc)
        if end <= baseline_utc:
            # Seluruh periode sebelum baseline → jendela kosong.
            return (
                baseline_utc,
                baseline_utc,
                label + " (sebelum reset — tidak ada data)",
            )
        if start < baseline_utc:
            start = baseline_utc
            label += f" (mulai {SLA_BASELINE_LABEL})"
    return start, end, label


# --------------------------------------------------------------------------
# Interval: gabung (union) & kurang (subtract)
# --------------------------------------------------------------------------

Interval = tuple[datetime, datetime]


def merge_intervals(intervals: list[Interval]) -> list[Interval]:
    """Gabung interval yang tumpang tindih / bersentuhan. Urutan naik."""
    if not intervals:
        return []
    ordered = sorted(intervals)
    merged: list[Interval] = [ordered[0]]
    for start, end in ordered[1:]:
        last_start, last_end = merged[-1]
        if start <= last_end:  # tumpang tindih atau bersentuhan
            merged[-1] = (last_start, max(last_end, end))
        else:
            merged.append((start, end))
    return merged


def subtract_intervals(intervals: list[Interval], cover: list[Interval]) -> list[Interval]:
    """Kembalikan bagian `intervals` yang TIDAK tertutup `cover`.
    Kedua list diasumsikan sudah digabung (merge_intervals)."""
    if not intervals:
        return []
    if not cover:
        return list(intervals)
    out: list[Interval] = []
    ci = 0
    for start, end in intervals:
        cur = start
        # Lewati segmen cover yang sudah berakhir sebelum interval ini.
        while ci < len(cover) and cover[ci][1] <= cur:
            ci += 1
        j = ci
        while j < len(cover) and cover[j][0] < end:
            cs, ce = cover[j]
            if cs > cur:
                out.append((cur, min(cs, end)))
            cur = max(cur, ce)
            if cur >= end:
                break
            j += 1
        if cur < end:
            out.append((cur, end))
    return out


def _clip(a: datetime, b: datetime, start: datetime, end: datetime) -> Interval | None:
    s, e = max(a, start), min(b, end)
    return (s, e) if e > s else None


# --------------------------------------------------------------------------
# Komputasi utama
# --------------------------------------------------------------------------

async def compute_sla(
    db: AsyncSession,
    start: datetime,
    end: datetime,
    group: str | None = None,
    olt_id: str | None = None,
    limit_worst: int = 20,
) -> dict[str, Any]:
    """Hitung SLA untuk periode [start, end). Kembalikan dict siap
    serialisasi (lihat app/schemas SlaResponse). Kalau periode kosong
    (start >= end — terjadi bila seluruh periode yang diminta ada sebelum
    baseline reset SLA), kembalikan hasil kosong dengan uptime None
    (bukan 0% atau 100%) + penjelasan di notes."""
    period_seconds = (end - start).total_seconds()

    # --- 1. Peta ONU -> PON -> OLT (fleet saat ini) ----------------------
    onu_rows = (
        await db.execute(
            tenant_scope(select(
                ONU.id,
                ONU.onu_id,
                ONU.name,
                ONU.status,
                ONU.last_seen,
                PON.id,
                PON.slot,
                PON.port,
                OLT.id,
                OLT.name,
                OLT.ip_address,
                OLT.group,
            )
            .join(PON, ONU.pon_id == PON.id)
            .join(OLT, PON.olt_id == OLT.id), ONU, PON, OLT)
        )
    ).all()
    # Saring cakupan (group / olt_id) di sini supaya agregasi konsisten.
    onus: dict[str, dict[str, Any]] = {}
    for r in onu_rows:
        if group and r[11] != group:
            continue
        if olt_id and str(r[8]) != str(olt_id):
            continue
        onus[str(r[0])] = {
            "onu_id": r[0],
            "onu_index": r[1],
            "name": r[2],
            "status": r[3].value if hasattr(r[3], "value") else str(r[3]),
            "last_seen": r[4],
            "pon_id": str(r[5]),
            "pon_label": f"{r[6]}/{r[7]}",
            "olt_id": str(r[8]),
            "olt_name": r[9],
            "olt_ip": r[10],
            "group": r[11],
        }
    onu_ids = set(onus)
    pon_to_onus: dict[str, list[str]] = defaultdict(list)
    olt_to_onus: dict[str, list[str]] = defaultdict(list)
    for oid, o in onus.items():
        pon_to_onus[o["pon_id"]].append(oid)
        olt_to_onus[o["olt_id"]].append(oid)

    if period_seconds <= 0:
        # Periode seluruhnya sebelum baseline reset SLA: tidak ada data.
        # uptime None supaya UI menampilkan "—", bukan 0% atau 100%.
        baseline_note = (
            f"Perhitungan SLA dimulai dari {SLA_BASELINE_LABEL} (reset oleh "
            "user). Periode yang dipilih seluruhnya sebelum tanggal itu, jadi "
            "tidak ada data SLA untuk periode ini. Alarm lama tetap tersimpan "
            "di riwayat alarm; laporan November 2026 yang sudah diekspor "
            "tersimpan di file CSV."
            if SLA_BASELINE is not None
            else "Periode tidak valid (akhir <= awal)."
        )
        return {
            "period": {
                "start": start,
                "end": end,
                "label": "",
                "days": 0.0,
            },
            "fleet": {
                "onu_count": len(onu_ids),
                "downtime_seconds": 0.0,
                "downtime_hours": 0.0,
                "uptime_pct": None,
                "uptime_pct_excl_olt_down": None,
                "downtime_hours_excl_olt_down": 0.0,
                "incidents": 0,
                "incidents_los": 0,
                "incidents_olt_unreachable": 0,
                "incidents_high_attenuation": 0,
                "active_los": 0,
                "mttr_los_mean_min": None,
                "mttr_los_median_min": None,
                "mttr_los_closed_count": 0,
                "mttr_olt_unreachable_mean_min": None,
                "mttr_olt_unreachable_median_min": None,
                "mttr_olt_unreachable_closed_count": 0,
                "degraded_hours": 0.0,
                "degraded_seconds": 0.0,
            },
            "by_area": [],
            "by_olt": [],
            "by_pon": [],
            "worst_onu": [],
            "by_reason": [],
            "notes": [baseline_note],
            "_csv_rows": [],
        }

    # --- 2. Alarm yang tumpang dengan periode ---------------------------
    # Ambil hanya kolom yang dipakai (tabel 84 ribu baris; 90 hari hampir
    # semuanya). Overlap: mulai sebelum akhir periode DAN (masih aktif ATAU
    # tutup setelah awal periode).
    alarm_rows = (
        await db.execute(
            tenant_scope(select(
                Alarm.id,
                Alarm.type,
                Alarm.status,
                Alarm.olt_id,
                Alarm.pon_id,
                Alarm.onu_id,
                Alarm.created_at,
                Alarm.closed_at,
                Alarm.disconnect_reason,
            ).where(
                Alarm.type.in_(["los", "olt_unreachable", "high_attenuation"]),
                Alarm.created_at < end,
                or_(Alarm.closed_at.is_(None), Alarm.closed_at > start),
            ), Alarm)
        )
    ).all()

    # --- 3. Interval downtime per ONU ------------------------------------
    # Per ONU: interval LOS miliknya (per alasan), interval LOS level-PON,
    # interval olt_unreachable. Lalu union + atribusi per sumber.
    per_onu_los: dict[str, list[tuple[Interval, str]]] = defaultdict(list)
    per_pon_los: dict[str, list[Interval]] = defaultdict(list)
    per_olt_unreach: dict[str, list[Interval]] = defaultdict(list)
    # Statistik insiden & MTTR (per baris alarm, bukan per ONU).
    los_rows: list[dict[str, Any]] = []
    unreach_rows: list[dict[str, Any]] = []
    ha_rows: list[dict[str, Any]] = []
    # Downtime per alasan (per-ONU LOS saja; PON/OLT dihitung terpisah).
    reason_incidents: dict[str, int] = defaultdict(int)
    reason_intervals: dict[str, list[tuple[str, Interval]]] = defaultdict(list)
    last_seen_corrected = 0

    for row in alarm_rows:
        _id, typ, status, a_olt, a_pon, a_onu, created, closed, reason = row
        typ_v = typ.value if hasattr(typ, "value") else str(typ)
        status_v = status.value if hasattr(status, "value") else str(status)
        effective_end = closed if closed is not None else end
        # Interval di-clip ke periode (untuk downtime). Untuk MTTR dipakai
        # durasi penuh (closed_at - created_at), lihat §5.
        if typ_v == "los":
            los_rows.append(
                {"created": created, "closed": closed, "status": status_v}
            )
            if a_onu is not None and str(a_onu) in onu_ids:
                oid = str(a_onu)
                begin = created
                # Koreksi alarm aktif (re-raise massal 25 Nov): awal outage
                # yang benar adalah last_seen (terakhir online), kalau ada
                # dan lebih tua dari created_at.
                if status_v != "closed" and onus[oid]["last_seen"] is not None:
                    ls = onus[oid]["last_seen"]
                    if ls < created:
                        begin = ls
                        last_seen_corrected += 1
                iv = _clip(begin, effective_end, start, end)
                if iv:
                    key = reason_label(reason)
                    per_onu_los[oid].append((iv, key))
                    reason_incidents[key] += 1
                    reason_intervals[key].append((oid, iv))
            elif a_pon is not None:
                iv = _clip(created, effective_end, start, end)
                if iv:
                    per_pon_los[str(a_pon)].append(iv)
            # LOS tanpa onu_id DAN tanpa pon_id: tidak bisa diatribusikan
            # (di data saat ini tidak ada — 0 baris); diabaikan, dicatat.
        elif typ_v == "olt_unreachable":
            unreach_rows.append(
                {"created": created, "closed": closed, "status": status_v}
            )
            if a_olt is not None:
                iv = _clip(created, effective_end, start, end)
                if iv:
                    per_olt_unreach[str(a_olt)].append(iv)
        elif typ_v == "high_attenuation":
            ha_rows.append(
                {"created": created, "closed": closed, "status": status_v,
                 "onu_id": str(a_onu) if a_onu is not None else None}
            )

    # Gabung interval per ONU + atribusi per sumber (paling spesifik menang).
    per_onu_downtime: dict[str, float] = {}
    per_onu_incidents: dict[str, int] = defaultdict(int)
    per_onu_los_merged: dict[str, list[Interval]] = {}
    pon_contrib: dict[str, float] = defaultdict(float)
    olt_contrib: dict[str, float] = defaultdict(float)
    for oid in onu_ids:
        o = onus[oid]
        own = [iv for iv, _ in per_onu_los.get(oid, [])]
        own_merged = merge_intervals(own)
        per_onu_los_merged[oid] = own_merged
        # Kontribusi PON = bagian interval PON yang belum tertutup LOS sendiri.
        pon_part = subtract_intervals(
            merge_intervals(per_pon_los.get(o["pon_id"], [])), own_merged
        )
        # Kontribusi OLT = bagian interval OLT yang belum tertutup LOS + PON.
        olt_part = subtract_intervals(
            merge_intervals(per_olt_unreach.get(o["olt_id"], [])),
            merge_intervals(own_merged + pon_part),
        )
        total = sum((e - s).total_seconds() for s, e in own_merged)
        total += sum((e - s).total_seconds() for s, e in pon_part)
        total += sum((e - s).total_seconds() for s, e in olt_part)
        per_onu_downtime[oid] = total
        pon_contrib[oid] = sum((e - s).total_seconds() for s, e in pon_part)
        olt_contrib[oid] = sum((e - s).total_seconds() for s, e in olt_part)
        # Jumlah insiden yang dialami ONU ini (miliknya + PON + OLT).
        per_onu_incidents[oid] = (
            len(per_onu_los.get(oid, []))
            + len(per_pon_los.get(o["pon_id"], []))
            + len(per_olt_unreach.get(o["olt_id"], []))
        )

    # --- 4. Agregasi ------------------------------------------------------
    # Downtime tanpa kontribusi OLT-mati (supaya NOC bisa melihat reliabilitas
    # level-ONU terpisah dari outage OLT — mis. Ngawen 45 hari unreachable).
    dt_excl_olt = {
        oid: per_onu_downtime.get(oid, 0.0) - olt_contrib.get(oid, 0.0)
        for oid in onu_ids
    }

    def _agg(oids: list[str], dt_map: dict[str, float] | None = None) -> dict[str, Any]:
        dt_map = per_onu_downtime if dt_map is None else dt_map
        n = len(oids)
        dt = sum(dt_map.get(o, 0.0) for o in oids)
        inc = sum(per_onu_incidents.get(o, 0) for o in oids)
        denom = n * period_seconds if n else 0.0
        uptime = (1.0 - dt / denom) * 100.0 if denom > 0 else 100.0
        return {
            "onu_count": n,
            "downtime_seconds": dt,
            "downtime_hours": dt / 3600.0,
            "uptime_pct": round(uptime, 2),
            "incidents": inc,
        }

    fleet = _agg(list(onu_ids))
    fleet_excl = _agg(list(onu_ids), dt_excl_olt)
    fleet["uptime_pct_excl_olt_down"] = fleet_excl["uptime_pct"]
    fleet["downtime_hours_excl_olt_down"] = round(
        fleet_excl["downtime_seconds"] / 3600.0, 1
    )
    fleet["active_los"] = sum(1 for r in los_rows if r["status"] != "closed")
    fleet["incidents_los"] = len(los_rows)
    fleet["incidents_olt_unreachable"] = len(unreach_rows)
    fleet["incidents_high_attenuation"] = len(ha_rows)

    # MTTR (mean + median) atas alarm yang TUTUP dalam periode.
    def _mttr(rows: list[dict[str, Any]]) -> dict[str, float | None]:
        durs = [
            (r["closed"] - r["created"]).total_seconds() / 60.0
            for r in rows
            if r["status"] == "closed"
            and r["closed"] is not None
            and start <= r["closed"] < end
        ]
        if not durs:
            return {"mean_min": None, "median_min": None, "closed_count": 0}
        return {
            "mean_min": round(statistics.fmean(durs), 1),
            "median_min": round(statistics.median(durs), 1),
            "closed_count": len(durs),
        }

    mttr_los = _mttr(los_rows)
    mttr_unreach = _mttr(unreach_rows)
    fleet["mttr_los_mean_min"] = mttr_los["mean_min"]
    fleet["mttr_los_median_min"] = mttr_los["median_min"]
    fleet["mttr_los_closed_count"] = mttr_los["closed_count"]
    fleet["mttr_olt_unreachable_mean_min"] = mttr_unreach["mean_min"]
    fleet["mttr_olt_unreachable_median_min"] = mttr_unreach["median_min"]
    fleet["mttr_olt_unreachable_closed_count"] = mttr_unreach["closed_count"]

    # Waktu degraded (high_attenuation) — terpisah, bukan downtime.
    degraded_seconds = 0.0
    for r in ha_rows:
        iv = _clip(r["created"], r["closed"] if r["closed"] is not None else end, start, end)
        if iv:
            degraded_seconds += (iv[1] - iv[0]).total_seconds()
    fleet["degraded_hours"] = round(degraded_seconds / 3600.0, 1)
    fleet["degraded_seconds"] = degraded_seconds

    # Per area (group) & per OLT.
    by_area: list[dict[str, Any]] = []
    groups: dict[str, list[str]] = defaultdict(list)
    for oid, o in onus.items():
        groups[o["group"]].append(oid)
    for gname in sorted(groups):
        a = _agg(groups[gname])
        a["area"] = gname
        a["mttr_los_mean_min"] = None  # MTTR dihitung fleet-wide (lihat notes)
        a["uptime_pct_excl_olt_down"] = _agg(groups[gname], dt_excl_olt)["uptime_pct"]
        by_area.append(a)

    by_olt: list[dict[str, Any]] = []
    olt_meta: dict[str, dict[str, str]] = {}
    for oid, o in onus.items():
        olt_meta[o["olt_id"]] = {
            "olt_name": o["olt_name"], "olt_ip": o["olt_ip"], "group": o["group"],
        }
    for oid_olt in sorted(olt_to_onus, key=lambda k: olt_meta[k]["olt_name"]):
        a = _agg(olt_to_onus[oid_olt])
        a.update(olt_meta[oid_olt])
        a["olt_id"] = oid_olt
        a["uptime_pct_excl_olt_down"] = _agg(olt_to_onus[oid_olt], dt_excl_olt)[
            "uptime_pct"
        ]
        by_olt.append(a)
    by_olt.sort(key=lambda x: x["downtime_seconds"], reverse=True)

    # Per PON: semua PON dari OLT yang dipilih; kalau tidak ada filter OLT,
    # top 20 PON berdasarkan downtime se-fleet.
    pon_rows: list[dict[str, Any]] = []
    pon_meta: dict[str, dict[str, str]] = {}
    for oid, o in onus.items():
        pon_meta[o["pon_id"]] = {
            "pon_label": o["pon_label"], "olt_name": o["olt_name"],
            "olt_ip": o["olt_ip"], "group": o["group"],
        }
    pon_ids = list(pon_to_onus)
    if not olt_id:
        pon_ids.sort(
            key=lambda p: sum(per_onu_downtime.get(o, 0.0) for o in pon_to_onus[p]),
            reverse=True,
        )
        pon_ids = pon_ids[:20]
    for pid in sorted(pon_ids, key=lambda p: pon_meta[p]["olt_name"]):
        a = _agg(pon_to_onus[pid])
        a.update(pon_meta[pid])
        a["pon_id"] = pid
        pon_rows.append(a)
    if not olt_id:
        pon_rows.sort(key=lambda x: x["downtime_seconds"], reverse=True)

    # ONU terburuk (uptime terendah = downtime terbanyak, dinormalisasi).
    def _top_reason(oid: str) -> str | None:
        reasons = defaultdict(float)
        for iv, key in per_onu_los.get(oid, []):
            reasons[key] += (iv[1] - iv[0]).total_seconds()
        top = max(reasons, key=reasons.get) if reasons else None
        if pon_contrib.get(oid, 0.0) > 0 and (
            top is None or pon_contrib[oid] > reasons.get(top, 0.0)
        ):
            top = REASON_PON_DOWN
        if olt_contrib.get(oid, 0.0) > 0 and (
            top is None or olt_contrib[oid] > reasons.get(top, 0.0)
        ):
            top = REASON_OLT_DOWN
        return top

    worst: list[dict[str, Any]] = []
    for oid in sorted(
        onu_ids, key=lambda o: per_onu_downtime.get(o, 0.0), reverse=True
    )[:limit_worst]:
        o = onus[oid]
        dt = per_onu_downtime.get(oid, 0.0)
        if dt <= 0:
            break  # sisa list tidak ada downtime — berhenti di sini
        uptime = (1.0 - dt / period_seconds) * 100.0 if period_seconds > 0 else 100.0
        worst.append(
            {
                "onu_id": oid,
                "onu_index": o["onu_index"],
                "onu_name": o["name"],
                "status": o["status"],
                "olt_id": o["olt_id"],
                "olt_name": o["olt_name"],
                "olt_ip": o["olt_ip"],
                "pon_label": o["pon_label"],
                "group": o["group"],
                "uptime_pct": round(uptime, 2),
                "downtime_seconds": dt,
                "downtime_hours": round(dt / 3600.0, 2),
                "incidents": per_onu_incidents.get(oid, 0),
                "top_reason": _top_reason(oid),
                "likely_idle": dt / period_seconds >= LIKELY_IDLE_FRACTION
                if period_seconds > 0
                else False,
            }
        )

    # Breakdown penyebab (per-ONU LOS + kontribusi PON + OLT).
    # Atribusi: downtime LOS per-ONU diatribusikan ke alasan DOMINAN ONU itu
    # dalam periode (alasan dengan waktu terbanyak). Ini membuat jumlah
    # breakdown = total downtime fleet secara persis — kalau diatribusikan
    # per interval, dua alarm beda alasan yang tumpang tindih (mis. re-raise
    # 25 Nov) akan menghitung waktu yang sama dua kali (~475 jam / 0,4%).
    reason_dt: dict[str, float] = defaultdict(float)
    for oid in onu_ids:
        own_dt = sum(
            (e - s).total_seconds() for s, e in per_onu_los_merged.get(oid, [])
        )
        if own_dt <= 0:
            continue
        per_reason: dict[str, float] = defaultdict(float)
        for iv, key in per_onu_los.get(oid, []):
            per_reason[key] += (iv[1] - iv[0]).total_seconds()
        dominant = max(per_reason, key=per_reason.get) if per_reason else REASON_UNKNOWN
        reason_dt[dominant] += own_dt
    by_reason: list[dict[str, Any]] = []
    for key in sorted(reason_dt, key=lambda k: reason_incidents[k], reverse=True):
        by_reason.append(
            {
                "reason": key,
                "incidents": reason_incidents[key],
                "downtime_seconds": reason_dt[key],
                "downtime_hours": round(reason_dt[key] / 3600.0, 1),
            }
        )
    pon_dt = sum(pon_contrib.values())
    olt_dt = sum(olt_contrib.values())
    pon_inc = sum(len(v) for v in per_pon_los.values())
    olt_inc = sum(len(v) for v in per_olt_unreach.values())
    if pon_dt > 0 or pon_inc > 0:
        by_reason.append(
            {
                "reason": REASON_PON_DOWN,
                "incidents": pon_inc,
                "downtime_seconds": pon_dt,
                "downtime_hours": round(pon_dt / 3600.0, 1),
            }
        )
    if olt_dt > 0 or olt_inc > 0:
        by_reason.append(
            {
                "reason": REASON_OLT_DOWN,
                "incidents": olt_inc,
                "downtime_seconds": olt_dt,
                "downtime_hours": round(olt_dt / 3600.0, 1),
            }
        )
    by_reason.sort(key=lambda x: x["downtime_seconds"], reverse=True)

    notes = [
        "Perhitungan SLA dimulai dari 2 Des 2026 (reset oleh user). Alarm "
        "sebelum tanggal itu tidak dihitung, tapi tetap tersimpan di riwayat "
        "alarm.",
        "Waktu mati dihitung dari saat pelanggan putus sampai pulih. Termasuk "
        "saat satu PON mati atau satu OLT mati. Kalau ada dua alarm yang "
        "waktunya bersamaan, dihitung sekali saja. Hanya waktu di dalam "
        "periode yang dipilih yang dihitung.",
        "Rata-rata waktu perbaikan dihitung dari waktu putus sampai pulih "
        "(bukan sampai ada yang menanggapi). Ditampilkan rata-rata dan nilai "
        "tengah, karena kebanyakan kejadian cuma putus sebentar (~2 menit), "
        "tapi ada juga yang berhari-hari.",
        "Sinyal lemah (Rx jelek) dilaporkan terpisah sebagai 'waktu sinyal "
        "lemah' — pelanggannya masih online, jadi bukan waktu mati.",
        "Uptime dihitung dari periode penuh untuk semua ONU yang ada sekarang. "
        "ONU yang baru ditambah di tengah periode akan terlihat sedikit lebih "
        "bagus (karena dihitung seolah-olah sudah ada sejak awal periode). "
        "ONU yang sudah dihapus tidak ikut dihitung lagi.",
        "Jumlah kejadian per-ONU tidak bisa dijumlahkan menjadi total fleet: "
        "satu kali PON atau OLT mati dihitung satu kejadian, tapi mengenai "
        "banyak ONU sekaligus.",
        "Saat OLT tidak bisa dihubungi, semua ONU di OLT itu dihitung mati — "
        "karena JOGO-MON tidak bisa melihat mereka. (Contoh: Ngawen 7 Okt–21 "
        "Nov, poller mencoba 257.636 kali dan tidak ada yang berhasil.) Angka "
        "'Uptime tanpa OLT mati' menunjukkan seberapa andal fiber dan ONU-nya "
        "saja, tanpa pengaruh OLT yang tidak bisa dihubungi.",
        "Angka sebelum 25 Nov 2026 dihitung dari pantauan yang lebih sedikit "
        "(~320 ONU/hari, sekarang ~3.000/hari), jadi waktu mati dan jumlah "
        "kejadian sebelum tanggal itu kemungkinan kurang lengkap. Angka 7 hari "
        "terakhir adalah gambaran paling akurat kondisi saat ini.",
        "Waktu mati per penyebab dihitung dari penyebab yang paling lama "
        "dialami tiap ONU, supaya jumlahnya sama persis dengan total waktu "
        "mati fleet.",
    ]
    if last_seen_corrected:
        notes.append(
            f"Untuk {last_seen_corrected} alarm LOS yang masih aktif, awal waktu "
            "matinya diambil dari terakhir kali ONU terlihat online (karena alarm "
            "sempat dibuat ulang massal pada 25 Nov 2026)."
        )
    if group:
        notes.append(f"Cakupan: area {group} saja.")
    if olt_id:
        notes.append("Cakupan: satu OLT saja.")

    return {
        "period": {
            "start": start,
            "end": end,
            "label": "",
            "days": period_seconds / 86400.0,
        },
        "fleet": fleet,
        "by_area": by_area,
        "by_olt": by_olt,
        "by_pon": pon_rows,
        "worst_onu": worst,
        "by_reason": by_reason,
        "notes": notes,
        # Data mentah untuk export CSV (tidak masuk skema respons JSON utama).
        "_csv_rows": [
            {
                "onu_id": oid,
                "onu_index": o["onu_index"],
                "onu_name": o["name"],
                "status": o["status"],
                "olt_name": o["olt_name"],
                "olt_ip": o["olt_ip"],
                "pon_label": o["pon_label"],
                "group": o["group"],
                "downtime_seconds": per_onu_downtime.get(oid, 0.0),
                "incidents": per_onu_incidents.get(oid, 0),
                "top_reason": _top_reason(oid),
                "likely_idle": per_onu_downtime.get(oid, 0.0) / period_seconds
                >= LIKELY_IDLE_FRACTION
                if period_seconds > 0
                else False,
            }
            for oid, o in onus.items()
        ],
    }


async def compute_sla_csv_rows(
    db: AsyncSession,
    start: datetime,
    end: datetime,
    group: str | None = None,
    olt_id: str | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Kembalikan (baris CSV per ONU, ringkasan periode) untuk export.
    MTTR per ONU dihitung dari alarm LOS tutup miliknya (mean, menit)."""
    result = await compute_sla(db, start, end, group=group, olt_id=olt_id,
                               limit_worst=100000)
    period_seconds = (end - start).total_seconds()
    rows = result["_csv_rows"]
    # MTTR per ONU (mean atas LOS tutup miliknya dalam periode).
    mttr_rows = (
        await db.execute(
            tenant_scope(select(
                Alarm.onu_id,
                Alarm.created_at,
                Alarm.closed_at,
            ).where(
                Alarm.type == "los",
                Alarm.status == "closed",
                Alarm.closed_at.is_not(None),
                Alarm.closed_at >= start,
                Alarm.closed_at < end,
                Alarm.onu_id.is_not(None),
            ), Alarm)
        )
    ).all()
    per_onu_durs: dict[str, list[float]] = defaultdict(list)
    for a_onu, created, closed in mttr_rows:
        if a_onu is None or closed is None:
            continue
        per_onu_durs[str(a_onu)].append(
            (closed - created).total_seconds() / 60.0
        )
    for r in rows:
        durs = per_onu_durs.get(r["onu_id"])
        r["mttr_min"] = round(statistics.fmean(durs), 1) if durs else None
        r["uptime_pct"] = (
            round((1.0 - r["downtime_seconds"] / period_seconds) * 100.0, 2)
            if period_seconds > 0
            else 100.0
        )
        r["downtime_minutes"] = round(r["downtime_seconds"] / 60.0, 1)
        r["downtime_hours"] = round(r["downtime_seconds"] / 3600.0, 2)
    rows.sort(key=lambda x: x["downtime_seconds"], reverse=True)
    return rows, result
