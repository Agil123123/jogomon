"""Pruning ONU otomatis — background job (baris stale di tabel `onus`).

Latar belakang
--------------
Poller hanya upsert (tambah/update) dan TIDAK PERNAH menghapus baris ONU.
Prune otomatis di dalam polling dicabut 24 Nov 2026 (DELETE men-cascade ke
`onu_optical_history` 48 jt baris / 9,1 GB, sekali jalan 9+ menit, macetin
polling) dan 26 Nov 2026 (snapshot degenerat Gumulan 1 ONU dari normal 145
memicu DELETE 29+ menit; snapshot degenerat Ngawen menghapus PERMANEN 34 ONU
PON 3 + riwayat + alarm). Aturan sejak itu: "Siklus polling TIDAK BOLEH
menghapus data lagi." Akibatnya baris stale menumpuk (Bulus Ayam Putih 3 Des
2026: 16 baris; Ngawen 2 Des: 18; Ongkleh ~55; Gantiwarno ~12). Job ini adalah
"background job" yang direncanakan sejak saat itu — baru dibangun sekarang.

Desain (disetujui user 3 Des 2026; SEKALI JALAN 4 Des 2026)
----------------------------------------------------------
- Sumber kebenaran = kolom `onus.last_seen_live` — terakhir ONU muncul di
  snapshot live OLT (status APA PUN: online, offline, UNKNOWN). Poller
  menulis kolom ini untuk SETIAP ONU yang ada di snapshot, lewat satu kolom
  tambahan di upsert yang sudah ada (scheduler `_upsert_onu`). ONU yang
  cuma offline tapi masih terdaftar (muncul di snapshot sebagai offline)
  TIDAK dihapus — hanya yang benar-benar HILANG dari snapshot (last_seen_live
  menua melewati ambang) yang dihapus.
- Ambang last_seen_live = 1 JAM (configurable, env ONU_PRUNE_LAST_SEEN_HOURS).
  Poll ~2-3 menit/siklus, jadi 1 jam = ~25 poll berturut-turut hilang; satu
  snapshot rusak (1-2 poll) tidak bisa menghapus apa-apa.
- JANGAN PERNAH DELETE di dalam siklus polling. Poller hanya MENGIDENTIFIKASI
  (menulis last_seen_live — read-only terhadap penghapusan). DELETE tetap di
  job terpisah (loop scheduler + subprocess, tiap 1 jam, configurable)
  supaya DELETE lama tidak membekukan polling. Loop terjadwal default
  DRY-RUN saja (ONU_PRUNE_AUTO_APPLY=false); DELETE sungguhan hanya lewat
  API eksplisit `dry_run=false` atau setelah flag dinyalakan user.
- Guard snapshot degenerat (DB-based, tanpa fetch live): hitung ONU yang
  terlihat di poll terakhir (`last_seen_live` >= last_poll - 5 mnt) vs
  total DB OLT itu. Bila < 50% -> SKIP OLT itu pada run tersebut (poller
  sedang mengembalikan snapshot parsial — bukan ONU yang benar-benar hilang).
- Hanya OLT yang poll terakhirnya SUKSES dan fresh (last_poll < 1 jam, status
  online). OLT yang poll-nya gagal / snapshot kosong = SKIP.
- Sraten DIKECUALIKAN selamanya (IP + nama, pola `is_sraten` provisioning).
- Dry-run dulu + backup baris sebelum hapus (tabel
  `onus_prune_backup_YYYYMMDD` + `alarms_prune_backup_YYYYMMDD`, pola Ngawen).
  Hapus bertahap (max 20 baris per OLT per run). JANGAN backup
  `onu_optical_history` (11 GB / 57 jt baris) — riwayat optik baris yang
  dihapus ikut ter-cascade-delete TANPA backup (by design, seperti Ngawen).

PON hantu (bug #2, 4 Des 2026 — dihapus dalam siklus yang sama)
---------------------------------------------------------------
32 PON dengan slot != 0 (31 slot 26 + 1 slot 77) ditemukan di tabel
`pons` 3 Des 2026: tab PON kosong di UI (total 0, tanpa ONU). Akar:
parser generik HSGQ (`parse_pon_state` / `parse_onu_info`) menangkap
pola `N/M` non-PON dari output perangkat — tanggal "26/11/2026"
(slot 26, port 11) dan rasio "77/4" — lalu `assemble_pons`
mengubahnya jadi baris PON. Parser sudah diperbaiki (menolak slot
!= 0; kolektor produksi tidak lagi menghasilkan hantu — dibuktikan
collect live Banjurpasar + Kaibon New 4 Des), tapi 32 baris lama
tetap ada karena scheduler tidak pernah menghapus PON. Siklus ini
menghapusnya dengan kriteria konklusif: slot != 0 DAN total_onu == 0
DAN tanpa baris `onus` yang merujuk. TIDAK ADA PON legit slot != 0
di fleet ini (semua kolektor mematok slot 0), dan PON legit yang
kosong (slot 0 — Pepe 0/4, Danguran 0/4, Sekaranom 0/4, TegalYoso
0/2) TIDAK PERNAH disentuh. Backup ke `pons_prune_backup_YYYYMMDD`;
alarm yang menempel pada PON hantu (38 alarm, semua closed; FK
alarms.pon_id ON DELETE CASCADE) di-backup dulu ke tabel alarm yang
sama. Audit ditulis ke `onu_pruning_audit` yang sama dengan penanda
onu_status="pon_ghost" (tanpa migrasi). Guard OLT dan advisory lock
yang sama dengan pruning ONU berlaku — PON hantu pada OLT yang sedang
down TIDAK dihapus pada run itu. PON tidak butuh kolom `last_seen_live`
sendiri: kriteria slot != 0 sudah konklusif (poller tidak pernah
menghasilkan slot != 0, jadi PON hantu definisinya absen dari semua
snapshot live).

SEJARAH — kenapa dulu fetch live (3 Des 2026) dan kenapa sekarang tidak lagi
--------------------------------------------------------------------------
Brief awal meminta job ini membandingkan DB vs "snapshot terakhir yang sudah
ada" (TANPA fetch ulang ke OLT). Setelah diperiksa, ternyata TIDAK ADA
snapshot per-ONU yang tersimpan di DB:
- `onus.updated_at` BEKU — upsert Core tidak memicu ORM `onupdate`, dan
  `updated_at` tidak ada di `set_` upsert. Jadi `updated_at` BUKAN penanda
  "terakhir di-poll".
- `onus.last_seen` hanya diperbarui saat ONU ONLINE — tidak bisa membedakan
  "offline tapi masih ada di perangkat" dari "sudah tidak ada di perangkat".
- `onu_optical_history` (11 GB) hanya mencatat ONU yang punya Rx/Tx, dan
  query ke tabel itu berisiko (full scan > 5 menit — pelajaran Ngawen).
Jadi SATU-SATUNYA sumber akurat saat itu adalah fetch live via collector
yang sama dengan poller — job 3 Des fetch live (read-only), sekali per OLT
per run tiap 6 jam. Kolom `last_seen_live` (migrasi 20261204_1f824f7665b8)
MENYELESAIKAN masalah ini: poller kini menyimpan "terakhir terlihat live"
untuk tiap ONU, sehingga deleter tidak perlu fetch lagi. SATU login + SATU
fetch per OLT (oleh poller); deleter hanya baca DB. Interval deleter kini
1 jam (dulu 6 jam — tidak masuk akal lagi karena deleter sudah murah).

Jalankan sebagai:  python -m app.services.onu_pruning [--live] [--apply]
    [--dry-run] [--olt-id UUID ...] [--max-per-olt N] [--threshold-hours H]
--live = siklus nyata (default dry-run; --apply = DELETE sungguhan).
Tanpa --live = cetak konfigurasi + keluar (dipakai smoke test impor).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import bindparam, delete, func, select, text, update  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: E402

from app.config import settings  # noqa: E402
from app.database import async_session, get_tenant_context, tenant_context  # noqa: E402
from app.models import (  # noqa: E402
    DEFAULT_TENANT_ID,
    OLT,
    ONU,
    PON,
    DeviceStatus,
    OnuPruningAudit,
    OnuPruningRun,
)
from app.services.provisioning import is_sraten  # noqa: E402

logger = logging.getLogger(__name__)

# --- Konfigurasi (env / settings; getattr defensif supaya impor tidak gagal
# kalau config.py belum diperbarui) -----------------------------------------
LAST_SEEN_THRESHOLD_HOURS = float(
    os.environ.get(
        "ONU_PRUNE_LAST_SEEN_HOURS",
        getattr(settings, "onu_prune_last_seen_hours", 1.0),
    )
)
SNAPSHOT_FRESH_HOURS = float(
    os.environ.get(
        "ONU_PRUNE_SNAPSHOT_FRESH_HOURS",
        getattr(settings, "onu_prune_snapshot_fresh_hours", 1.0),
    )
)
MAX_PER_OLT = int(
    os.environ.get(
        "ONU_PRUNE_MAX_PER_OLT", getattr(settings, "onu_prune_max_per_olt", 20)
    )
)
INTERVAL_HOURS = float(
    os.environ.get(
        "ONU_PRUNE_INTERVAL_HOURS",
        getattr(settings, "onu_prune_interval_hours", 6.0),
    )
)
AUTO_APPLY = os.environ.get(
    "ONU_PRUNE_AUTO_APPLY", str(getattr(settings, "onu_prune_auto_apply", False))
).lower() in ("1", "true", "yes", "on")
# Jeda antar OLT saat fetch (detik) — jangan membanjiri perangkat.
PACE_SECONDS = 0.5

# Kunci advisory lock pruning (PostgreSQL, session-level, satu kunci tetap
# untuk seluruh job). Mencegah dua run bersamaan (API vs loop terjadwal vs
# CLI) — lihat try_acquire_prune_lock. Dipilih 2026120301 (tanggal job
# dibangun + 01); grep pg_try_advisory di codebase = kosong, jadi tidak ada
# advisory lock lain yang bisa bertabrakan.
PRUNE_ADVISORY_LOCK_KEY = 2026120301


class PruningAlreadyRunning(Exception):
    """Dilempar bila advisory lock pruning sudah dipegang run lain.

    Bukan kegagalan — run kedua DITOLAK dengan jelas (API: HTTP 409;
    CLI/loop: dilewati, bukan error). `running_run_id` adalah run yang
    sedang berjalan (bila ketemu di tabel run), supaya operator tahu
    run mana yang menahan lock.
    """

    def __init__(self, running_run_id: uuid.UUID | None = None):
        self.running_run_id = running_run_id
        msg = "run pruning lain sedang berjalan"
        if running_run_id is not None:
            msg += f" (run_id={running_run_id})"
        super().__init__(msg)


def _lock_key(tenant_id: uuid.UUID) -> int:
    if tenant_id == DEFAULT_TENANT_ID:
        return PRUNE_ADVISORY_LOCK_KEY
    return PRUNE_ADVISORY_LOCK_KEY + (tenant_id.int % 100000)


async def try_acquire_prune_lock(db: AsyncSession, tenant_id: uuid.UUID = DEFAULT_TENANT_ID) -> bool:
    """Pegang advisory lock pruning pada koneksi session ini.

    Session-level (bukan transaction-level): bertahan melewati commit
    per OLT, dan hanya lepas saat `release_prune_lock` eksplisit atau
    koneksi ditutup/dikembalikan ke pool. AsyncSession memegang koneksinya
    selama session hidup, jadi lock yang dipegang di sini tetap berlaku
    untuk seluruh `run_cycle` yang memakai session yang sama.
    """
    result = await db.execute(
        text("SELECT pg_try_advisory_lock(:key)"), {"key": _lock_key(tenant_id)}
    )
    return bool(result.scalar())


async def release_prune_lock(db: AsyncSession, tenant_id: uuid.UUID = DEFAULT_TENANT_ID) -> None:
    """Lepas advisory lock (best-effort; koneksi yang tertutup juga
    melepas lock saat dikembalikan ke pool).

    PENTING: hasil SELECT HARUS dibaca (.scalar()) — tanpa itu, di
    SQLAlchemy async, statement bisa tidak dieksekusi penuh di server
    sebelum session ditutup, dan unlock tidak terjadi.
    """
    result = await db.execute(
        text("SELECT pg_advisory_unlock(:key)"), {"key": _lock_key(tenant_id)}
    )
    result.scalar()


async def _find_running_run_id(db: AsyncSession) -> uuid.UUID | None:
    """ID run pruning yang sedang berstatus 'running' (untuk pesan 409)."""
    row = (
        await db.execute(
            select(OnuPruningRun.id)
            .where(OnuPruningRun.status == "running", OnuPruningRun.tenant_id == (get_tenant_context() or DEFAULT_TENANT_ID))
            .order_by(OnuPruningRun.started_at.desc())
            .limit(1)
        )
    ).first()
    return row[0] if row else None

# Jumlah ONU per statement DELETE (lihat CATATAN 2 di backup_and_delete).
# Satu statement 20 ONU terbukti timeout 600 dtk di Gumulan (run 07315dae).
DELETE_ONU_CHUNK = 5
# Jendela "terlihat di poll terakhir" untuk guard degenerat DB-based
# (check_snapshot_health): last_seen_live dianggap dari poll terakhir bila
# tidak lebih tua dari last_poll - jendela ini. Poll satu OLT selesai dalam
# hitungan detik; 5 menit memberi margin untuk upsert yang lambat / jam
# yang sedikit miring.
LAST_POLL_SLACK_MINUTES = 5.0
# Ambang guard degenerat: bila ONU yang terlihat di poll terakhir < 50%
# dari total DB OLT itu, poller dianggap mengembalikan snapshot parsial.
DEGENERATE_RATIO = 0.5


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _backup_suffix(now: datetime | None = None, tenant_id: uuid.UUID | None = None) -> str:
    base = (_now() if now is None else now).strftime("%Y%m%d")
    tid = tenant_id or get_tenant_context() or DEFAULT_TENANT_ID
    # Tenant bawaan: nama tabel backup lama persis. Tenant lain: suffix
    # id supaya backup antar tenant tidak tercampur dalam satu tabel.
    return base if tid == DEFAULT_TENANT_ID else f"{base}_{str(tid)[:8]}"


# ---------------------------------------------------------------------------
# Struktur hasil (murni, gampang di-test)
# ---------------------------------------------------------------------------
@dataclass(slots=True)
class PruneCandidate:
    """Satu baris ONU DB yang tidak ada di snapshot live + sudah lama hilang."""

    onu_uuid: uuid.UUID
    olt_id: uuid.UUID
    olt_name: str
    pon_label: str
    onu_number: int
    onu_name: str | None
    onu_status: str
    last_seen: datetime | None
    created_at: datetime | None
    reason: str


@dataclass(slots=True)
class PonGhostCandidate:
    """Satu baris PON hantu di tabel `pons` (bug #2, 4 Des 2026).

    PON hantu = slot != 0 (tidak ada PON legit dengan slot != 0 di fleet
    ini — semua kolektor mematok slot 0; slot 26/77 adalah tanggal/rasio
    yang salah parse), total_onu == 0, dan tidak ada baris `onus` yang
    merujuk. PON legit yang kosong (slot 0, total 0 — mis. Pepe 0/4,
    Danguran 0/4, Sekaranom 0/4, TegalYoso 0/2) BUKAN kandidat dan
    TIDAK PERNAH dihapus.
    """

    pon_id: uuid.UUID
    olt_id: uuid.UUID
    olt_name: str
    slot: int
    port: int
    total_onu: int
    last_poll: datetime | None
    created_at: datetime | None
    reason: str

    @property
    def pon_label(self) -> str:
        return f"{self.slot}/{self.port}"


@dataclass(slots=True)
class OltPruneResult:
    olt_id: uuid.UUID
    olt_name: str
    status: str  # checked | skipped | error
    candidates: list[PruneCandidate] = field(default_factory=list)
    deleted: int = 0
    deleted_ids: list[str] = field(default_factory=list)
    # PON hantu (bug #2) — dihapus dalam siklus yang sama, di bawah lock
    # dan guard yang sama dengan ONU.
    pon_candidates: list[PonGhostCandidate] = field(default_factory=list)
    pon_deleted: int = 0
    pon_deleted_ids: list[str] = field(default_factory=list)
    skipped_reason: str | None = None
    error: str | None = None
    live_onu_count: int | None = None
    db_onu_count: int | None = None
    duration_seconds: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "olt_id": str(self.olt_id),
            "olt_name": self.olt_name,
            "status": self.status,
            "candidates": len(self.candidates),
            "candidate_detail": [
                {
                    "onu_uuid": str(c.onu_uuid),
                    "pon": c.pon_label,
                    "onu_number": c.onu_number,
                    "name": c.onu_name,
                    "status": c.onu_status,
                    "last_seen": c.last_seen.isoformat() if c.last_seen else None,
                    "reason": c.reason,
                }
                for c in self.candidates
            ],
            "deleted": self.deleted,
            "pon_candidates": len(self.pon_candidates),
            "pon_candidate_detail": [
                {
                    "pon_id": str(c.pon_id),
                    "pon": c.pon_label,
                    "slot": c.slot,
                    "port": c.port,
                    "total_onu": c.total_onu,
                    "last_poll": c.last_poll.isoformat() if c.last_poll else None,
                    "reason": c.reason,
                }
                for c in self.pon_candidates
            ],
            "pon_deleted": self.pon_deleted,
            "skipped_reason": self.skipped_reason,
            "error": self.error,
            "live_onu_count": self.live_onu_count,
            "db_onu_count": self.db_onu_count,
            "duration_seconds": round(self.duration_seconds, 1),
        }


@dataclass(slots=True)
class PruneRunSummary:
    run_id: uuid.UUID
    started_at: datetime
    finished_at: datetime | None = None
    dry_run: bool = True
    mode: str = "manual"
    per_olt: list[OltPruneResult] = field(default_factory=list)
    error: str | None = None

    @property
    def total_candidates(self) -> int:
        return sum(len(r.candidates) for r in self.per_olt)

    @property
    def total_deleted(self) -> int:
        return sum(r.deleted for r in self.per_olt)

    @property
    def total_pon_candidates(self) -> int:
        return sum(len(r.pon_candidates) for r in self.per_olt)

    @property
    def total_pon_deleted(self) -> int:
        return sum(r.pon_deleted for r in self.per_olt)

    @property
    def total_checked(self) -> int:
        return sum(1 for r in self.per_olt if r.status == "checked")

    @property
    def total_skipped(self) -> int:
        return sum(1 for r in self.per_olt if r.status == "skipped")

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": str(self.run_id),
            "started_at": self.started_at.isoformat(),
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
            "dry_run": self.dry_run,
            "mode": self.mode,
            "total_olts_checked": self.total_checked,
            "total_olts_skipped": self.total_skipped,
            "total_candidates": self.total_candidates,
            "total_deleted": self.total_deleted,
            "total_pon_candidates": self.total_pon_candidates,
            "total_pon_deleted": self.total_pon_deleted,
            "error": self.error,
            "per_olt": [r.to_dict() for r in self.per_olt],
        }


# ---------------------------------------------------------------------------
# Eligibility + live snapshot (read-only)
# ---------------------------------------------------------------------------
def check_eligible(
    olt: OLT, now: datetime, snapshot_fresh_hours: float = SNAPSHOT_FRESH_HOURS
) -> str | None:
    """None kalau OLT layak di-prune; kalau tidak, kembalikan alasan skip.

    Murni (gampang di-test): tidak ada I/O.
    """
    # Eksklusi Sraten/Ngawen adalah kekhasan fleet Joglonet: hanya
    # tenant bawaan. OLT tenant lain dengan IP/nama sama tidak ikut.
    if (get_tenant_context() or DEFAULT_TENANT_ID) == DEFAULT_TENANT_ID and is_sraten(olt):
        return "sraten dikecualikan selamanya"
    if olt.status is not DeviceStatus.ONLINE:
        return f"status OLT {olt.status.value if olt.status else '?'} (bukan online)"
    if olt.last_poll is None:
        return "belum pernah poll sukses (last_poll NULL)"
    last = olt.last_poll
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    if (now - last).total_seconds() > snapshot_fresh_hours * 3600:
        return (
            f"last_poll sudah {(now - last).total_seconds() / 60:.0f} menit lalu "
            f"(batas {snapshot_fresh_hours} jam)"
        )
    return None


def find_candidates(
    db_rows: list[dict[str, Any]],
    *,
    olt_id: uuid.UUID,
    olt_name: str,
    threshold_hours: float,
    now: datetime,
) -> list[PruneCandidate]:
    """Cari kandidat dari DB — TANPA fetch live (sekali jalan, 4 Des 2026).

    db_rows: tiap baris punya kunci id, slot, port, onu_id, name, status,
    last_seen, last_seen_live, created_at. Baris yang `last_seen_live`-nya
    lebih tua dari `threshold_hours` (atau NULL dengan created_at yang
    sudah tua) adalah calon hapus — artinya ONU itu sudah tidak muncul di
    snapshot live selama lebih dari ambang (~25 poll berturut-turut).
    ONU yang masih muncul di snapshot (online ATAU offline) punya
    last_seen_live fresh dan BUKAN kandidat.

    Murni — tidak ada I/O/DB.
    """
    threshold = timedelta(hours=threshold_hours)
    out: list[PruneCandidate] = []
    for r in db_rows:
        last_seen_live = r.get("last_seen_live")
        last_seen = r.get("last_seen")
        created_at = r.get("created_at")
        # Penanda utama: terakhir terlihat di snapshot live. Fallback ke
        # created_at bila last_seen_live NULL (baris lama sebelum migrasi
        # yang lolos backfill, atau insert dari jalur yang tidak menandai).
        ref = last_seen_live if last_seen_live is not None else created_at
        if ref is None:
            continue  # Tidak ada penanda waktu sama sekali — jangan tebak.
        ref_utc = ref if ref.tzinfo is not None else ref.replace(tzinfo=timezone.utc)
        if now - ref_utc < threshold:
            continue  # Masih terlihat baru-baru ini — bukan kandidat.
        if last_seen_live is not None:
            reason = (
                f"tidak terlihat di snapshot live sejak "
                f"{last_seen_live.isoformat()} (> {threshold_hours} jam lalu)"
            )
        else:
            reason = (
                f"tidak terlihat di snapshot live; last_seen_live NULL, dibuat "
                f"{created_at.isoformat()} (> {threshold_hours} jam lalu)"
            )
        out.append(
            PruneCandidate(
                onu_uuid=r["id"],
                olt_id=olt_id,
                olt_name=olt_name,
                pon_label=f"{r['slot']}/{r['port']}",
                onu_number=r["onu_id"],
                onu_name=r.get("name"),
                onu_status=str(r.get("status") or "?"),
                last_seen=last_seen,
                created_at=created_at,
                reason=reason,
            )
        )
    return out


def find_pon_ghosts(
    pon_rows: list[dict[str, Any]],
    *,
    olt_id: uuid.UUID,
    olt_name: str,
) -> list[PonGhostCandidate]:
    """Cari PON hantu dari baris DB — murni, tidak ada I/O/DB (bug #2).

    pon_rows: tiap baris punya kunci id, slot, port, total_onu, onu_count
    (jumlah baris `onus` yang merujuk PON itu), last_poll, created_at.
    Kandidat = slot != 0 DAN total_onu == 0 DAN onu_count == 0.

    Kenapa slot != 0 sudah cukup sebagai penanda hantu (tanpa ambang
    waktu): TIDAK ADA PON legit dengan slot != 0 di fleet ini — semua
    kolektor (HSGQ EPON/JL04-L3/G02ID, VSOL, HIOSO, C-Data) mematok
    slot 0, dan parser generik kini menolak slot != 0 (bug #2), jadi
    PON slot != 0 TIDAK PERNAH muncul di snapshot live mana pun. PON
    legit yang kosong (slot 0, total 0 — Pepe 0/4, Danguran 0/4,
    Sekaranom 0/4, TegalYoso 0/2) BUKAN kandidat dan tidak pernah
    disentuh. Guard OLT (check_eligible: Sraten dikecualikan, OLT
    online + last_poll fresh) diterapkan pemanggil — PON hantu pada OLT
    yang sedang down TIDAK dihapus pada run itu.
    """
    out: list[PonGhostCandidate] = []
    for r in pon_rows:
        slot = r["slot"]
        if slot == 0:
            continue  # PON legit (termasuk yang kosong) — jangan sentuh.
        if r.get("total_onu") not in (0, None):
            continue  # Punya ONU menurut hitungan live — tahan, bukan hantu.
        if r.get("onu_count") not in (0, None):
            continue  # Masih ada baris ONU yang merujuk — tahan.
        last_poll = r.get("last_poll")
        out.append(
            PonGhostCandidate(
                pon_id=r["id"],
                olt_id=olt_id,
                olt_name=olt_name,
                slot=slot,
                port=r["port"],
                total_onu=int(r.get("total_onu") or 0),
                last_poll=last_poll,
                created_at=r.get("created_at"),
                reason=(
                    f"PON hantu slot {slot} (tidak ada PON legit slot != 0; "
                    f"total_onu 0, tanpa baris ONU; last_poll "
                    f"{last_poll.isoformat() if last_poll else 'NULL'})"
                ),
            )
        )
    return out


async def check_snapshot_health(
    db: AsyncSession,
    olt_id: uuid.UUID,
    last_poll: datetime | None,
    now: datetime,
) -> tuple[str | None, int, int]:
    """Guard degenerat DB-based (pengganti is_degenerate + fetch live).

    Hitung ONU yang terlihat di poll terakhir (`last_seen_live` >=
    last_poll - 5 mnt) vs total DB OLT itu. Bila yang terlihat < 50% dari
    total, poller dianggap mengembalikan snapshot parsial (mis. output
    SSH terpotong sesaat — insiden Gumulan 26 Nov 2026) dan OLT itu
    DILEWATI pada run ini. Tanpa guard ini, snapshot parsial yang
    berulang akan membuat last_seen_live mayoritas ONU menua lalu
    terhapus secara salah.

    Kembalikan (alasan_skip_atau_None, jumlah_terlihat_terakhir,
    total_db). OLT baru (total DB 0) tidak pernah dianggap degenerat.
    last_poll None -> skip (check_eligible seharusnya sudah menangkap ini,
    tapi dipertahankan defensif di sini).
    """
    if last_poll is None:
        return ("belum pernah poll sukses (last_poll NULL)", 0, 0)
    last = last_poll if last_poll.tzinfo is not None else last_poll.replace(
        tzinfo=timezone.utc
    )
    since = last - timedelta(minutes=LAST_POLL_SLACK_MINUTES)
    total = (
        await db.execute(
            select(func.count())
            .select_from(ONU)
            .join(PON, ONU.pon_id == PON.id)
            .where(PON.olt_id == olt_id)
        )
    ).scalar_one()
    if total == 0:
        return (None, 0, 0)
    recent = (
        await db.execute(
            select(func.count())
            .select_from(ONU)
            .join(PON, ONU.pon_id == PON.id)
            .where(PON.olt_id == olt_id, ONU.last_seen_live >= since)
        )
    ).scalar_one()
    if recent < DEGENERATE_RATIO * total:
        return (
            f"snapshot live tidak sehat (terlihat di poll terakhir "
            f"{recent}/{total} ONU < 50%) — dilewati demi keamanan",
            recent,
            total,
        )
    return (None, recent, total)


# ---------------------------------------------------------------------------
# Backup + delete (satu transaksi per OLT)
# ---------------------------------------------------------------------------
async def _sync_backup_columns(
    db: AsyncSession, backup_table: str, source_table: str
) -> None:
    """Tambah kolom yang hilang di tabel backup (skema sumber berubah).

    PERBAIKAN 4 Des 2026 (hipotesis bug-analysis "INSERT... SELECT *
    backup fragile against schema" — TERBUKTI): tabel backup dibuat
    sekali per hari via `CREATE TABLE ... AS SELECT * FROM <sumber>
    WHERE 1=0`. Bila skema sumber berubah sesudah tabel backup dibuat
    (mis. migrasi menambah `onus.last_seen_live` 4 Des), `INSERT INTO
    <backup> SELECT * FROM <sumber>` GAGAL ("INSERT has more expressions
    than target columns") dan SELURUH apply batal — terbukti run
    c2f7363c 4 Des 00:58 WIB (kandidat ghost Banjurpasar ketemu, tapi
    DELETE 0 karena backup gagal). Fungsi ini menyinkronkan kolom:
    untuk tiap kolom sumber yang belum ada di backup, ALTER TABLE ADD
    COLUMN dengan tipe persis sumber (via pg_catalog.format_type).
    Baris backup lama mendapat NULL untuk kolom baru (benar — mereka
    di-backup sebelum kolom itu ada). Tanpa constraint/PK, jadi aman
    dipanggil berulang (idempotent).
    """
    src_cols = (
        await db.execute(
            text(
                "SELECT a.attname AS name, "
                "pg_catalog.format_type(a.atttypid, a.atttypmod) AS typ "
                "FROM pg_catalog.pg_attribute a "
                "JOIN pg_catalog.pg_class c ON c.oid = a.attrelid "
                "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
                "WHERE c.relname = :tbl AND n.nspname = 'public' "
                "AND a.attnum > 0 AND NOT a.attisdropped "
                "ORDER BY a.attnum"
            ),
            {"tbl": source_table},
        )
    ).all()
    dst_cols = (
        await db.execute(
            text(
                "SELECT a.attname AS name "
                "FROM pg_catalog.pg_attribute a "
                "JOIN pg_catalog.pg_class c ON c.oid = a.attrelid "
                "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
                "WHERE c.relname = :tbl AND n.nspname = 'public' "
                "AND a.attnum > 0 AND NOT a.attisdropped"
            ),
            {"tbl": backup_table},
        )
    ).all()
    dst_names = {r[0] for r in dst_cols}
    for name, typ in src_cols:
        if name not in dst_names:
            await db.execute(
                text(
                    f'ALTER TABLE {backup_table} '
                    f'ADD COLUMN IF NOT EXISTS "{name}" {typ}'
                )
            )
            logger.info(
                "Pruning: tambah kolom %s %s ke tabel backup %s",
                name, typ, backup_table,
            )


async def ensure_backup_tables(
    db: AsyncSession, suffix: str
) -> tuple[str, str, str]:
    """Buat tabel backup tanggal ini kalau belum ada (tanpa constraint — CTAS
    tidak menyalin PK, jadi insert lintas run tidak bentrok id).

    Sesudah CREATE, sinkronkan kolom dengan tabel sumber
    (_sync_backup_columns) supaya perubahan skema (mis. kolom baru di
    `onus`) tidak mematahkan INSERT backup pada run berikutnya.

    Mengembalikan (tabel_onu, tabel_alarm, tabel_pon). Tabel PON
    (`pons_prune_backup_YYYYMMDD`, bug #2) menyimpan baris PON hantu
    sebelum dihapus — alarm yang menempel pada PON hantu ikut ter-backup
    ke tabel alarm yang sama dengan alarm ONU (FK alarms.pon_id
    ON DELETE CASCADE, jadi hapus PON ikut menghapus alarmnya).
    """
    onu_table = f"onus_prune_backup_{suffix}"
    alarm_table = f"alarms_prune_backup_{suffix}"
    pon_table = f"pons_prune_backup_{suffix}"
    await db.execute(
        text(
            f"CREATE TABLE IF NOT EXISTS {onu_table} AS "
            f"SELECT * FROM onus WHERE 1 = 0"
        )
    )
    await db.execute(
        text(
            f"CREATE TABLE IF NOT EXISTS {alarm_table} AS "
            f"SELECT * FROM alarms WHERE 1 = 0"
        )
    )
    await db.execute(
        text(
            f"CREATE TABLE IF NOT EXISTS {pon_table} AS "
            f"SELECT * FROM pons WHERE 1 = 0"
        )
    )
    await _sync_backup_columns(db, onu_table, "onus")
    await _sync_backup_columns(db, alarm_table, "alarms")
    await _sync_backup_columns(db, pon_table, "pons")
    return onu_table, alarm_table, pon_table


async def backup_and_delete(
    db: AsyncSession,
    *,
    run_id: uuid.UUID,
    olt_id: uuid.UUID,
    candidates: list[PruneCandidate],
    onu_backup_table: str,
    alarm_backup_table: str,
    max_per_olt: int,
) -> tuple[int, list[str]]:
    """Backup lalu DELETE kandidat (maks max_per_olt), tulis audit.

    Dipanggil dalam transaksi pemanggil (commit per OLT): backup alarm dulu,
    backup ONU, DELETE ONU (cascade ke alarms + onu_optical_history — riwayat
    optik TIDAK di-backup, by design), lalu audit. Kembalikan
    (jumlah_dihapus, [id ONU yang dihapus]).

    PERBAIKAN 3 Des 2026 (run 76620b1d gagal): DELETE onus men-cascade ke
    `onu_optical_history` (57 jt baris / 11 GB). Dua ONU Danguran saja punya
    135.199 baris riwayat — cascade-nya menabrak statement_timeout 60 dtk
    bawaan aplikasi (database.py) dan menggagalkan run. Perbaikan:
    `SET LOCAL statement_timeout = '600s'` — hanya untuk transaksi ini,
    timeout 60 dtk global untuk poller TIDAK berubah. Cascade 135 ribu baris
    selesai dalam ~1-2 menit, jauh di bawah 600 dtk.
    CATATAN: sempat dicoba hapus riwayat optik DULU secara eksplisit per chunk
    5 ONU (3 Des sore) — ternyata JAUH lebih lambat (satu chunk >9 menit,
    apply kedua terpaksa dihentikan setelah 77 ONU) daripada cascade
    langsung (apply pertama: 231 ONU dalam ~7 menit). Explicit delete itu
    DIHAPUS lagi; cascade + timeout 600 dtk adalah pendekatan yang benar.
    CATATAN 2 (run 07315dae, Gumulan 20 ONU): satu statement
    `DELETE FROM onus WHERE id IN (20 UUID)` MASIH timeout di 600 dtk —
    cascade 20 ONU sekaligus terlalu berat. Perbaikan: DELETE dipecah jadi
    chunk 5 ONU per statement (`DELETE_ONU_CHUNK`). statement_timeout
    dihitung PER STATEMENT, jadi tiap chunk 5 ONU punya budget sendiri.
    CATATAN 3 (run apply kelima, Gumulan): chunk 5 ONU pun MASIH timeout
    di 600 dtk — cascade riwayat optik Gumulan jauh lebih berat dari OLT
    lain (satu chunk 5 ONU >9 menit). Timeout per-statement dinaikkan jadi
    1800 dtk (30 menit) agar chunk 5 ONU punya cukup headroom. Bila ini
    masih gagal, akar masalahnya adalah volume riwayat optik Gumulan
    (bukan kode pruning) — perlu job pembersihan riwayat terpisah atau
    retensi/partitioning tabel `onu_optical_history` (di luar scope).
    """
    to_delete = candidates[:max_per_olt]
    if not to_delete:
        return 0, []
    ids = tuple(c.onu_uuid for c in to_delete)
    ids_param = bindparam("ids", expanding=True)
    # Timeout 30 menit hanya untuk transaksi ini (lihat CATATAN 3 di atas).
    # Poller global tetap 60 dtk.
    await db.execute(text("SET LOCAL statement_timeout = '1800s'"))
    # Backup alarm yang menempel pada ONU kandidat (sebelum cascade).
    await db.execute(
        text(
            f"INSERT INTO {alarm_backup_table} "
            f"SELECT * FROM alarms WHERE onu_id IN :ids AND tenant_id = :tid"
        ).bindparams(ids_param),
        {"ids": ids, "tid": get_tenant_context() or DEFAULT_TENANT_ID},
    )
    await db.execute(
        text(
            f"INSERT INTO {onu_backup_table} "
            f"SELECT * FROM onus WHERE id IN :ids AND tenant_id = :tid"
        ).bindparams(bindparam("ids", expanding=True)),
        {"ids": ids, "tid": get_tenant_context() or DEFAULT_TENANT_ID},
    )
    # DELETE dipecah per chunk 5 ONU — tiap statement punya budget 600 dtk
    # sendiri (lihat CATATAN 2 di docstring). Satu statement 20 ONU terbukti
    # timeout di Gumulan (run 07315dae).
    # PERBAIKAN 3 Des 2026 (bug #4): DELETE memakai RETURNING supaya yang
    # dikembalikan adalah baris yang BENAR-BENAR terhapus, bukan
    # `len(to_delete)`. DELETE `WHERE id IN (...)` itu idempotent — bila
    # baris sudah dihapus lebih dulu (mis. run lain yang lolos sebelum lock
    # ada, atau hapus manual), DELETE mengenai 0 baris untuk id itu.
    # Tanpa RETURNING, laporan + audit akan mengklaim baris itu terhapus
    # padahal tidak. Audit juga hanya ditulis untuk baris yang benar-benar
    # terhapus (bukan untuk semua kandidat).
    deleted_ids: list[uuid.UUID] = []
    for i in range(0, len(ids), DELETE_ONU_CHUNK):
        chunk = ids[i : i + DELETE_ONU_CHUNK]
        result = await db.execute(
            delete(ONU).where(ONU.id.in_(chunk), ONU.tenant_id == (get_tenant_context() or DEFAULT_TENANT_ID)).returning(ONU.id)
        )
        deleted_ids.extend(result.scalars().all())
    deleted_set = set(deleted_ids)
    now = _now()
    for c in to_delete:
        if c.onu_uuid not in deleted_set:
            continue  # Sudah tidak ada saat DELETE — jangan klaim di audit.
        db.add(
            OnuPruningAudit(
                tenant_id=get_tenant_context() or DEFAULT_TENANT_ID,
                run_id=run_id,
                olt_id=olt_id,
                onu_id=None,  # Baris ONU sudah dihapus — FK SET NULL.
                pon_label=c.pon_label,
                onu_number=c.onu_number,
                onu_name=c.onu_name,
                onu_status=c.onu_status,
                last_seen=c.last_seen,
                deleted_at=now,
                backup_table=onu_backup_table,
            )
        )
    return len(deleted_ids), [str(i) for i in deleted_ids]


async def backup_and_delete_pons(
    db: AsyncSession,
    *,
    run_id: uuid.UUID,
    olt_id: uuid.UUID,
    pon_candidates: list[PonGhostCandidate],
    pon_backup_table: str,
    alarm_backup_table: str,
    max_per_olt: int,
) -> tuple[int, list[str]]:
    """Backup lalu DELETE PON hantu (maks max_per_olt), tulis audit (bug #2).

    Dipanggil dalam transaksi pemanggil (commit per OLT), di siklus yang
    sama dengan `backup_and_delete` ONU — di bawah advisory lock dan
    guard OLT yang sama. Urutan: backup alarm yang menempel pada PON
    hantu dulu (FK alarms.pon_id ON DELETE CASCADE — 38 alarm, semua
    closed, menempel pada 32 PON hantu; tanpa backup ini mereka hilang
    tanpa jejak), backup baris PON, DELETE PON (cascade ke alarm yang
    sudah di-backup), lalu audit.

    PON hantu TIDAK punya baris ONU (kriteria find_pon_ghosts), jadi
    DELETE-nya ringan — tidak ada cascade ke `onu_optical_history`
    (tidak seperti DELETE ONU yang berat). Timeout 1800 dtk yang sama
    dipakai untuk konsistensi, meski praktis tidak dibutuhkan.

    Audit ditulis ke `onu_pruning_audit` yang sama (tanpa migrasi):
    onu_id=None, onu_number=None, onu_name=None, pon_label="slot/port",
    onu_status="pon_ghost" (penanda baris ini adalah hapus PON, bukan
    hapus ONU), last_seen=pon.last_poll, backup_table=tabel backup PON.
    Kembalikan (jumlah_dihapus, [id PON yang dihapus]).
    """
    to_delete = pon_candidates[:max_per_olt]
    if not to_delete:
        return 0, []
    ids = tuple(c.pon_id for c in to_delete)
    await db.execute(text("SET LOCAL statement_timeout = '1800s'"))
    # Backup alarm yang menempel pada PON hantu (sebelum cascade).
    await db.execute(
        text(
            f"INSERT INTO {alarm_backup_table} "
            f"SELECT * FROM alarms WHERE pon_id IN :ids AND tenant_id = :tid"
        ).bindparams(bindparam("ids", expanding=True)),
        {"ids": ids, "tid": get_tenant_context() or DEFAULT_TENANT_ID},
    )
    await db.execute(
        text(
            f"INSERT INTO {pon_backup_table} "
            f"SELECT * FROM pons WHERE id IN :ids AND tenant_id = :tid"
        ).bindparams(bindparam("ids", expanding=True)),
        {"ids": ids, "tid": get_tenant_context() or DEFAULT_TENANT_ID},
    )
    deleted_ids: list[uuid.UUID] = []
    result = await db.execute(
        delete(PON).where(PON.id.in_(ids), PON.tenant_id == (get_tenant_context() or DEFAULT_TENANT_ID)).returning(PON.id)
    )
    deleted_ids.extend(result.scalars().all())
    deleted_set = set(deleted_ids)
    now = _now()
    for c in to_delete:
        if c.pon_id not in deleted_set:
            continue  # Sudah tidak ada saat DELETE — jangan klaim di audit.
        db.add(
            OnuPruningAudit(
                tenant_id=get_tenant_context() or DEFAULT_TENANT_ID,
                run_id=run_id,
                olt_id=olt_id,
                onu_id=None,
                pon_label=c.pon_label,
                onu_number=None,
                onu_name=None,
                onu_status="pon_ghost",
                last_seen=c.last_poll,
                deleted_at=now,
                backup_table=pon_backup_table,
            )
        )
    return len(deleted_ids), [str(i) for i in deleted_ids]


# ---------------------------------------------------------------------------
# Siklus utama
# ---------------------------------------------------------------------------
async def _load_db_onu_rows(
    db: AsyncSession, olt_id: uuid.UUID
) -> list[dict[str, Any]]:
    rows = (
        await db.execute(
            select(
                ONU.id,
                PON.slot,
                PON.port,
                ONU.onu_id,
                ONU.name,
                ONU.status,
                ONU.last_seen,
                ONU.last_seen_live,
                ONU.created_at,
            )
            .join(PON, ONU.pon_id == PON.id)
            .where(PON.olt_id == olt_id, ONU.tenant_id == (get_tenant_context() or DEFAULT_TENANT_ID), PON.tenant_id == (get_tenant_context() or DEFAULT_TENANT_ID))
        )
    ).all()
    return [
        {
            "id": r[0],
            "slot": r[1],
            "port": r[2],
            "onu_id": r[3],
            "name": r[4],
            "status": r[5].value if hasattr(r[5], "value") else str(r[5]),
            "last_seen": r[6],
            "last_seen_live": r[7],
            "created_at": r[8],
        }
        for r in rows
    ]


async def _load_db_pon_rows(
    db: AsyncSession, olt_id: uuid.UUID
) -> list[dict[str, Any]]:
    """Baris PON satu OLT + jumlah baris `onus` per PON (bug #2).

    onu_count dihitung via LEFT JOIN + GROUP BY supaya PON tanpa ONU
    tetap muncul dengan onu_count 0 (itulah yang dicari find_pon_ghosts).
    """
    rows = (
        await db.execute(
            select(
                PON.id,
                PON.slot,
                PON.port,
                PON.total_onu,
                func.count(ONU.id).label("onu_count"),
                PON.last_poll,
                PON.created_at,
            )
            .outerjoin(ONU, ONU.pon_id == PON.id)
            .where(PON.olt_id == olt_id)
            .group_by(
                PON.id,
                PON.slot,
                PON.port,
                PON.total_onu,
                PON.last_poll,
                PON.created_at,
            )
        )
    ).all()
    return [
        {
            "id": r[0],
            "slot": r[1],
            "port": r[2],
            "total_onu": r[3],
            "onu_count": r[4],
            "last_poll": r[5],
            "created_at": r[6],
        }
        for r in rows
    ]


async def run_cycle(
    db: AsyncSession,
    *,
    dry_run: bool = True,
    mode: str = "manual",
    olt_ids: list[uuid.UUID] | None = None,
    threshold_hours: float = LAST_SEEN_THRESHOLD_HOURS,
    snapshot_fresh_hours: float = SNAPSHOT_FRESH_HOURS,
    max_per_olt: int = MAX_PER_OLT,
    tenant_id: uuid.UUID = DEFAULT_TENANT_ID,
) -> PruneRunSummary:
    """Satu siklus pruning fleet (entry point yang memegang advisory lock).

    Pegang advisory lock pruning (session-level) SEBELUM membuat run
    record. Bila lock sudah dipegang run lain (API vs loop terjadwal vs
    CLI — lintas proses, karena lock ada di Postgres), lempar
    `PruningAlreadyRunning` TANPA membuat run record — penolakan ini
    bukan kegagalan (API: HTTP 409; CLI/loop: dilewati). Lock dilepas di
    `finally`, setelah run record akhir ditulis, supaya tidak ada run baru
    yang mulai sebelum run ini benar-benar selesai dicatat.
    """
    if not await try_acquire_prune_lock(db, tenant_id):
        running_id = await _find_running_run_id(db)
        raise PruningAlreadyRunning(running_id)
    try:
        return await _run_cycle_locked(
            db,
            dry_run=dry_run,
            mode=mode,
            olt_ids=olt_ids,
            threshold_hours=threshold_hours,
            snapshot_fresh_hours=snapshot_fresh_hours,
            max_per_olt=max_per_olt,
            tenant_id=tenant_id,
        )
    finally:
        try:
            await release_prune_lock(db, tenant_id)
        except Exception:  # noqa: BLE001 — lepas lock best-effort saja
            logger.exception("Pruning: gagal melepas advisory lock")


async def _run_cycle_locked(
    db: AsyncSession,
    *,
    dry_run: bool = True,
    mode: str = "manual",
    olt_ids: list[uuid.UUID] | None = None,
    threshold_hours: float = LAST_SEEN_THRESHOLD_HOURS,
    snapshot_fresh_hours: float = SNAPSHOT_FRESH_HOURS,
    max_per_olt: int = MAX_PER_OLT,
    tenant_id: uuid.UUID = DEFAULT_TENANT_ID,
) -> PruneRunSummary:
    """Isi siklus pruning (dipanggil `run_cycle` SETELAH lock dipegang).

    Dry-run = tanpa DELETE/backup/audit hapus (hanya run record). Apply =
    backup + DELETE + audit per OLT. Run record dibuat di awal (status
    running) lalu di-update di akhir via UPDATE berdasarkan run_id
    (menghindari objek ORM yang expired setelah commit per OLT). Satu OLT
    gagal tidak menggagalkan run.
    """
    started = _now()
    run = OnuPruningRun(
        tenant_id=tenant_id,
        started_at=started,
        dry_run=dry_run,
        mode=mode,
        status="running",
    )
    db.add(run)
    await db.flush()  # run.id terisi
    run_id = run.id
    summary = PruneRunSummary(
        run_id=run_id, started_at=started, dry_run=dry_run, mode=mode
    )
    suffix = _backup_suffix(started, tenant_id)
    onu_backup_table = alarm_backup_table = pon_backup_table = ""
    try:
        if not dry_run:
            onu_backup_table, alarm_backup_table, pon_backup_table = (
                await ensure_backup_tables(db, suffix)
            )
            await db.flush()

        stmt = select(OLT).where(OLT.tenant_id == tenant_id).order_by(OLT.name)
        if olt_ids:
            stmt = stmt.where(OLT.id.in_(olt_ids))
        olts = (await db.execute(stmt)).scalars().all()
        # PERBAIKAN 3 Des 2026 (run 76620b1d + 675b0bbb): snapshot id/nama OLT
        # ke data POLOS segera setelah load. `async_session` memang
        # expire_on_commit=False, tapi ROLLBACK (mis. setelah DELETE timeout)
        # tetap meng-expire SEMUA objek ORM di session — termasuk PRIMARY KEY
        # `olt.id` (terbukti di run 675b0bbb: traceback menunjukkan
        # `OltPruneResult(olt_id=olt.id, ...)` di baris 586 melempar
        # MissingGreenlet karena `_load_expired` butuh greenlet yang tidak
        # ada di luar konteks await). Atribut polos (UUID/str) yang disnapshot
        # di sini TIDAK PERNAH expired, jadi konstruksi result + log + audit
        # tidak pernah menyentuh atribut ORM yang bisa expired. Objek ORM
        # `olt` sendiri hanya dipakai di DALAM try (check_eligible,
        # check_snapshot_health, backup_and_delete) — bila atributnya expired
        # dan melempar MissingGreenlet di sana, itu ditangkap per-OLT.
        olt_ctx = [(olt, olt.id, olt.name) for olt in olts]

        for olt, olt_id, olt_name in olt_ctx:
            t0 = time.monotonic()
            result = OltPruneResult(olt_id=olt_id, olt_name=olt_name, status="checked")
            try:
                # Segarkan atribut ORM dari DB. Rollback di iterasi sebelumnya
                # meng-expire SEMUA objek di session (termasuk `olt` ini);
                # tanpa refresh, check_eligible di bawah melempar
                # MissingGreenlet saat membaca atribut expired. refresh()
                # async dan memakai PK dari identity map, jadi bekerja meski
                # atribut sudah expired. Gagal refresh = ditangkap per-OLT
                # di except di bawah.
                await db.refresh(olt)
                skip = check_eligible(olt, started, snapshot_fresh_hours)
                if skip is not None:
                    result.status = "skipped"
                    result.skipped_reason = skip
                    summary.per_olt.append(result)
                    continue
                # SEKALI JALAN (4 Des 2026): TIDAK ADA fetch live ke OLT di
                # sini. Kandidat dibaca dari DB via kolom last_seen_live
                # yang ditulis poller tiap siklus. Guard degenerat kini
                # DB-based (check_snapshot_health): bila poller sedang
                # mengembalikan snapshot parsial, OLT dilewati.
                health_skip, recent_count, db_total = await check_snapshot_health(
                    db, olt_id, olt.last_poll, started
                )
                if health_skip is not None:
                    result.status = "skipped"
                    result.skipped_reason = health_skip
                    result.live_onu_count = recent_count
                    result.db_onu_count = db_total
                    summary.per_olt.append(result)
                    continue
                db_rows = await _load_db_onu_rows(db, olt_id)
                result.db_onu_count = len(db_rows)
                # live_onu_count = ONU yang terlihat di poll terakhir
                # (padanan "live" dari desain lama yang fetch snapshot).
                result.live_onu_count = recent_count
                candidates = find_candidates(
                    db_rows,
                    olt_id=olt_id,
                    olt_name=olt_name,
                    threshold_hours=threshold_hours,
                    now=started,
                )
                result.candidates = candidates
                if not dry_run and candidates:
                    deleted, deleted_ids = await backup_and_delete(
                        db,
                        run_id=run_id,
                        olt_id=olt_id,
                        candidates=candidates,
                        onu_backup_table=onu_backup_table,
                        alarm_backup_table=alarm_backup_table,
                        max_per_olt=max_per_olt,
                    )
                    result.deleted = deleted
                    result.deleted_ids = deleted_ids
                # PON hantu (bug #2) — siklus yang sama, lock dan guard
                # OLT yang sama (check_eligible + check_snapshot_health di
                # atas sudah meloloskan OLT ini). Kriteria find_pon_ghosts
                # (slot != 0 + total 0 + tanpa baris ONU) bersifat
                # konklusif untuk fleet ini, jadi tidak butuh ambang
                # waktu tambahan. PON legit kosong (slot 0) tidak pernah
                # masuk kandidat. Dry-run hanya mencatat kandidat.
                pon_rows = await _load_db_pon_rows(db, olt_id)
                pon_ghosts = find_pon_ghosts(
                    pon_rows, olt_id=olt_id, olt_name=olt_name
                )
                result.pon_candidates = pon_ghosts
                if not dry_run and pon_ghosts:
                    pon_deleted, pon_deleted_ids = await backup_and_delete_pons(
                        db,
                        run_id=run_id,
                        olt_id=olt_id,
                        pon_candidates=pon_ghosts,
                        pon_backup_table=pon_backup_table,
                        alarm_backup_table=alarm_backup_table,
                        max_per_olt=max_per_olt,
                    )
                    result.pon_deleted = pon_deleted
                    result.pon_deleted_ids = pon_deleted_ids
                # Commit per OLT — satu OLT gagal tidak menggagalkan yang
                # lain; backup+delete satu OLT bersifat atomik.
                await db.commit()
            except Exception as exc:  # noqa: BLE001 — satu OLT gagal ≠ run gagal
                logger.exception("Pruning %s gagal", olt_name)
                result.status = "error"
                result.error = f"{type(exc).__name__}: {exc}"
                try:
                    await db.rollback()
                except Exception:  # noqa: BLE001
                    logger.exception("Pruning: gagal rollback setelah error OLT")
            finally:
                result.duration_seconds = time.monotonic() - t0
            summary.per_olt.append(result)
            await asyncio.sleep(PACE_SECONDS)
    except Exception as exc:  # noqa: BLE001 — gagal total (bukan per-OLT)
        logger.exception("Pruning: siklus gagal total")
        summary.error = f"{type(exc).__name__}: {exc}"
        try:
            await db.rollback()
        except Exception:  # noqa: BLE001
            pass
    finally:
        summary.finished_at = _now()
        # Tulis ringkasan akhir ke run record (UPDATE by id — tidak peduli
        # objek ORM sudah expired karena commit per OLT).
        try:
            await db.execute(
                update(OnuPruningRun)
                .where(OnuPruningRun.id == run_id, OnuPruningRun.tenant_id == tenant_id)
                .values(
                    finished_at=summary.finished_at,
                    total_olts_checked=summary.total_checked,
                    total_candidates=summary.total_candidates,
                    total_deleted=summary.total_deleted,
                    total_skipped=summary.total_skipped,
                    status="failed" if summary.error else "completed",
                    error=summary.error,
                    summary=summary.to_dict(),
                )
            )
            await db.commit()
        except Exception:  # noqa: BLE001
            logger.exception("Pruning: gagal menulis run record akhir")
            try:
                await db.rollback()
            except Exception:  # noqa: BLE001
                pass
    return summary


async def run_pruning_cycle(
    *,
    dry_run: bool = True,
    mode: str = "manual",
    olt_ids: list[uuid.UUID] | None = None,
    threshold_hours: float = LAST_SEEN_THRESHOLD_HOURS,
    snapshot_fresh_hours: float = SNAPSHOT_FRESH_HOURS,
    max_per_olt: int = MAX_PER_OLT,
    tenant_id: uuid.UUID = DEFAULT_TENANT_ID,
) -> dict[str, Any]:
    """Entry point (dipakai API + CLI + loop). Buka session sendiri.

    PERBAIKAN 4 Des 2026 (lock advisory nyangkut — bug #4 lanjutan):
    session HARUS terikat ke SATU koneksi khusus selama siklus.
    Advisory lock itu session-level (= koneksi-level): bila session
    ganti koneksi di tengah jalan (habis commit per OLT, pool bisa
    mengembalikan koneksi lain), `release` jalan di koneksi yang SALAH
    dan lock nyangkut di koneksi lama yang kembali ke pool — terbukti
    4 Des 00:32 + 00:56: dua dry-run API meninggalkan lock, loop
    terjadwal 00:44 + apply 00:57 kena 409 ("run pruning lain sedang
    berjalan") padahal tidak ada run yang jalan. Dengan session yang
    di-bind ke satu koneksi eksplisit (`engine.connect()` +
    `async_session(bind=conn)`), acquire + release DIJAMIN di koneksi
    yang sama. Koneksi dikembalikan ke pool saat `async with` selesai.
    """
    from app.database import engine

    with tenant_context(tenant_id):
        async with engine.connect() as conn:
            async with async_session(bind=conn) as db:
                summary = await run_cycle(
                    db,
                    dry_run=dry_run,
                    mode=mode,
                    olt_ids=olt_ids,
                    threshold_hours=threshold_hours,
                    snapshot_fresh_hours=snapshot_fresh_hours,
                    max_per_olt=max_per_olt,
                    tenant_id=tenant_id,
                )
    return summary.to_dict()


# ---------------------------------------------------------------------------
# CLI: python -m app.services.onu_pruning [--live] [--apply] [--dry-run]
# ---------------------------------------------------------------------------
async def main() -> int:
    """CLI. Default (tanpa --live) = cetak konfigurasi + keluar."""
    ap = argparse.ArgumentParser(description="Pruning ONU otomatis (JOGO-MON)")
    ap.add_argument("--live", action="store_true",
                    help="jalankan satu siklus nyata (default: dry-run)")
    ap.add_argument("--apply", action="store_true",
                    help="DELETE sungguhan (default: dry-run). Hanya dengan --live.")
    ap.add_argument("--dry-run", action="store_true",
                    help="paksa dry-run (menang atas --apply).")
    ap.add_argument("--olt-id", action="append", default=[],
                    help="batasi ke OLT ini (UUID, bisa diulang).")
    ap.add_argument("--max-per-olt", type=int, default=MAX_PER_OLT)
    ap.add_argument("--threshold-hours", type=float, default=LAST_SEEN_THRESHOLD_HOURS)
    ap.add_argument("--tenant-id", default=str(DEFAULT_TENANT_ID),
                    help="tenant yang dijalankan (default tenant bawaan).")
    ap.add_argument("--mode", default="manual",
                    help="mode run record (manual/scheduled/api).")
    args = ap.parse_args()

    if not args.live:
        print(json.dumps({
            "onu_prune_last_seen_hours": LAST_SEEN_THRESHOLD_HOURS,
            "onu_prune_snapshot_fresh_hours": SNAPSHOT_FRESH_HOURS,
            "onu_prune_max_per_olt": MAX_PER_OLT,
            "onu_prune_interval_hours": INTERVAL_HOURS,
            # Nilai env/default SAJA (dipakai sebagai seed saat baris DB
            # pertama dibuat). Nilai EFEKTIF dibaca dari DB tiap siklus
            # (Settings -> Otomatisasi) oleh scheduler, yang meneruskannya
            # lewat flag --apply — subprocess tidak pernah apply dari env.
            "onu_prune_auto_apply": AUTO_APPLY,
            "note": "tambah --live untuk menjalankan siklus (dry-run default). "
                    "Nilai efektif auto-apply ada di DB (Settings -> Otomatisasi).",
        }, indent=2))
        return 0

    dry_run = True
    if args.apply and not args.dry_run:
        dry_run = False
    olt_ids = [uuid.UUID(v) for v in args.olt_id] if args.olt_id else None
    try:
        result = await run_pruning_cycle(
            tenant_id=uuid.UUID(args.tenant_id),
            dry_run=dry_run,
            mode=args.mode,
            olt_ids=olt_ids,
            threshold_hours=args.threshold_hours,
            max_per_olt=args.max_per_olt,
        )
    except PruningAlreadyRunning as exc:
        # #4 — run lain sedang berjalan (mis. API manual saat loop
        # terjadwal jalan). Bukan error: lewati siklus ini dengan jelas,
        # exit 0 supaya loop terjadwal mencatatnya sebagai "selesai
        # dilewati" (backoff satu interval) dan bukan kegagalan.
        logger.info("Pruning CLI dilewati: %s", exc)
        print(json.dumps({
            "status": "skipped",
            "reason": str(exc),
            "running_run_id": (
                str(exc.running_run_id) if exc.running_run_id else None
            ),
            "dry_run": dry_run,
            "mode": args.mode,
        }, indent=2, ensure_ascii=False))
        return 0
    except Exception as exc:  # noqa: BLE001
        logger.exception("Pruning CLI gagal")
        print(json.dumps({"error": f"{type(exc).__name__}: {exc}"}, indent=2))
        return 1
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if not result.get("error") else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
