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

Desain (disetujui user 3 Des 2026)
-----------------------------------
- Sumber kebenaran = snapshot LIVE OLT (daftar ONU yang SEKARANG ada di
  perangkat). Baris DB yang tidak ada di snapshot live = calon hapus. Yang
  masih ada di snapshot = tetap. ONU yang cuma offline tapi masih terdaftar
  (muncul di snapshot sebagai offline) TIDAK dihapus — hanya yang benar-benar
  HILANG dari daftar yang dihapus.
- Ambang last_seen = 1 JAM (configurable, env ONU_PRUNE_LAST_SEEN_HOURS).
  Poll ~2-3 menit/siklus, jadi 1 jam = ~25 poll berturut-turut hilang; satu
  snapshot rusak (1-2 poll) tidak bisa menghapus apa-apa.
- JANGAN PERNAH di dalam siklus polling. Job terpisah (loop scheduler +
  subprocess, tiap 6 jam, configurable) supaya DELETE lama tidak membekukan
  polling. Loop terjadwal default DRY-RUN saja (ONU_PRUNE_AUTO_APPLY=false);
  DELETE sungguhan hanya lewat API eksplisit `dry_run=false` (menunggu "gas"
  user untuk apply pertama).
- Guard snapshot degenerat: `_is_degenerate_snapshot` dari scheduler
  (snapshot < 50% dari DB = rusak) → SKIP OLT itu pada run tersebut.
- Hanya OLT yang poll terakhirnya SUKSES dan fresh (last_poll < 1 jam, status
  online). OLT yang poll-nya gagal / snapshot kosong = SKIP.
- Sraten DIKECUALIKAN selamanya (IP + nama, pola `is_sraten` provisioning).
- Dry-run dulu + backup baris sebelum hapus (tabel
  `onus_prune_backup_YYYYMMDD` + `alarms_prune_backup_YYYYMMDD`, pola Ngawen).
  Hapus bertahap (max 20 baris per OLT per run). JANGAN backup
  `onu_optical_history` (11 GB / 57 jt baris) — riwayat optik baris yang
  dihapus ikut ter-cascade-delete TANPA backup (by design, seperti Ngawen).

DEVIASI PENTING dari brief (didokumentasikan jujur)
----------------------------------------------------
Brief meminta job ini membandingkan DB vs "snapshot terakhir yang sudah ada"
(TANPA fetch ulang ke OLT). Setelah diperiksa, ternyata TIDAK ADA snapshot
per-ONU yang tersimpan di DB:
- `onus.updated_at` BEKU (semua baris Bulus PON 2 = 2026-11-26 03:47:05,
  bahkan yang online dan baru di-poll) — upsert Core
  `pg_insert(...).on_conflict_do_update(...)` tidak memicu ORM `onupdate`,
  dan `updated_at` tidak ada di `set_` upsert. Jadi `updated_at` BUKAN
  penanda "terakhir di-poll".
- `onus.last_seen` hanya diperbarui saat ONU ONLINE — tidak bisa membedakan
  "offline tapi masih ada di perangkat" dari "sudah tidak ada di perangkat".
- `onu_optical_history` (11 GB) memang mencatat tiap poll, tapi hanya untuk
  ONU yang punya Rx/Tx (ONU offline sering tidak punya baris), dan query ke
  tabel itu berisiko (full scan > 5 menit, membunuh sesi — pelajaran Ngawen).
Jadi SATU-SATUNYA sumber akurat "ONU apa yang sekarang ada di OLT" adalah
fetch live via collector yang sama dengan poller. Job ini fetch live (read-only,
tanpa persist/record/broadcast), memakai `_ordered_collectors` yang sama,
sekali per OLT per run (tiap 6 jam — beban < 1% dibanding poller yang fetch
tiap ~2-3 menit). Tanpa fetch, job ini harus menebak dari `last_seen` dan
bisa salah hapus ONU yang masih ada (offline) atau melewatkan yang stale.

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

from sqlalchemy import bindparam, delete, select, text, update  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: E402

from app.collector.base import CollectorError, OLTSnapshot  # noqa: E402
from app.config import settings  # noqa: E402
from app.database import async_session  # noqa: E402
from app.models import (  # noqa: E402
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


async def try_acquire_prune_lock(db: AsyncSession) -> bool:
    """Pegang advisory lock pruning pada koneksi session ini.

    Session-level (bukan transaction-level): bertahan melewati commit
    per OLT, dan hanya lepas saat `release_prune_lock` eksplisit atau
    koneksi ditutup/dikembalikan ke pool. AsyncSession memegang koneksinya
    selama session hidup, jadi lock yang dipegang di sini tetap berlaku
    untuk seluruh `run_cycle` yang memakai session yang sama.
    """
    result = await db.execute(
        text("SELECT pg_try_advisory_lock(:key)"), {"key": PRUNE_ADVISORY_LOCK_KEY}
    )
    return bool(result.scalar())


async def release_prune_lock(db: AsyncSession) -> None:
    """Lepas advisory lock (best-effort; koneksi yang tertutup juga
    melepas lock saat dikembalikan ke pool)."""
    await db.execute(
        text("SELECT pg_advisory_unlock(:key)"), {"key": PRUNE_ADVISORY_LOCK_KEY}
    )


async def _find_running_run_id(db: AsyncSession) -> uuid.UUID | None:
    """ID run pruning yang sedang berstatus 'running' (untuk pesan 409)."""
    row = (
        await db.execute(
            select(OnuPruningRun.id)
            .where(OnuPruningRun.status == "running")
            .order_by(OnuPruningRun.started_at.desc())
            .limit(1)
        )
    ).first()
    return row[0] if row else None

# Jumlah ONU per statement DELETE (lihat CATATAN 2 di backup_and_delete).
# Satu statement 20 ONU terbukti timeout 600 dtk di Gumulan (run 07315dae).
DELETE_ONU_CHUNK = 5
# Budget fetch per OLT (detik) — kolektor punya timeout sendiri; ini pengaman
# supaya satu OLT yang menggantung tidak menahan seluruh run.
FETCH_BUDGET_SECONDS = 120.0


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _backup_suffix(now: datetime | None = None) -> str:
    return (_now() if now is None else now).strftime("%Y%m%d")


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
class OltPruneResult:
    olt_id: uuid.UUID
    olt_name: str
    status: str  # checked | skipped | error
    candidates: list[PruneCandidate] = field(default_factory=list)
    deleted: int = 0
    deleted_ids: list[str] = field(default_factory=list)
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
    if is_sraten(olt):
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


def live_onu_keys(snapshot: OLTSnapshot) -> set[tuple[int, int, int]]:
    """Kunci (slot, port, onu_id) dari snapshot live. Murni."""
    keys: set[tuple[int, int, int]] = set()
    for p in snapshot.pons:
        for o in p.onus:
            keys.add((p.slot, p.port, o.onu_id))
    return keys


def find_candidates(
    db_rows: list[dict[str, Any]],
    live_keys: set[tuple[int, int, int]],
    *,
    olt_id: uuid.UUID,
    olt_name: str,
    threshold_hours: float,
    now: datetime,
) -> list[PruneCandidate]:
    """Bandingkan baris DB vs snapshot live. Murni — tidak ada I/O/DB.

    db_rows: tiap baris punya kunci id, slot, port, onu_id, name, status,
    last_seen, created_at. Baris yang (slot, port, onu_id)-nya TIDAK ADA di
    live_keys adalah calon hapus, DENGAN SYARAT recency-nya sudah lewat
    ambang: last_seen (atau created_at kalau last_seen NULL) lebih tua dari
    `threshold_hours`. Ini melindungi dari satu snapshot yang kebetulan
    kehilangan satu ONU sesaat — ONU yang baru hilang (last_seen masih
    fresh) tidak ikut terhapus.
    """
    threshold = timedelta(hours=threshold_hours)
    out: list[PruneCandidate] = []
    for r in db_rows:
        key = (r["slot"], r["port"], r["onu_id"])
        if key in live_keys:
            continue
        last_seen = r.get("last_seen")
        created_at = r.get("created_at")
        ref = last_seen if last_seen is not None else created_at
        if ref is None:
            continue  # Tidak ada penanda waktu sama sekali — jangan tebak.
        ref_utc = ref if ref.tzinfo is not None else ref.replace(tzinfo=timezone.utc)
        if now - ref_utc < threshold:
            continue  # Baru hilang — tunggu ambang lewat.
        if last_seen is not None:
            reason = (
                f"tidak ada di snapshot live; last_seen "
                f"{last_seen.isoformat()} (> {threshold_hours} jam lalu)"
            )
        else:
            reason = (
                f"tidak ada di snapshot live; last_seen NULL, dibuat "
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


async def fetch_live_snapshot(olt: OLT) -> OLTSnapshot | None:
    """Fetch snapshot live (read-only) via kolektor yang sama dengan poller.

    Mencoba kolektor berurutan (SSH -> Telnet -> Web -> SNMP); ambil snapshot
    pertama yang reachable DAN punya data PON/ONU. SNMP chassis-only (tanpa
    PON) dilewati — tidak ada daftar ONU untuk dibandingkan. TIDAK persist,
    TIDAK record poll, TIDAK broadcast, TIDAK evaluasi alarm. Kembalikan None
    kalau tidak ada snapshot yang bisa dipakai.
    """
    # Lazy import — menghindari import cycle saat modul ini diimpor dari API
    # (scheduler mengimpor banyak service; service ini hanya butuh selector
    # kolektor dari scheduler).
    from app.collector.scheduler import _ordered_collectors

    collectors = _ordered_collectors(olt)
    if not collectors:
        logger.warning("Pruning %s: tidak punya protokol aktif", olt.name)
        return None
    for collector in collectors:
        try:
            snap = await asyncio.wait_for(
                collector.collect(), timeout=FETCH_BUDGET_SECONDS
            )
        except (CollectorError, asyncio.TimeoutError) as exc:
            logger.warning(
                "Pruning %s: %s gagal (%s)", olt.name, collector.protocol.value, exc
            )
            continue
        except Exception:  # noqa: BLE001 — bug adapter tidak membunuh run
            logger.exception(
                "Pruning %s: %s error tak terduga", olt.name, collector.protocol.value
            )
            continue
        if not snap.reachable:
            continue
        if not snap.pons:
            # Snapshot chassis-only (SNMP) — tidak ada daftar ONU.
            continue
        return snap
    return None


def is_degenerate(
    snapshot: OLTSnapshot, known_pon_count: int, db_onu_total: int
) -> bool:
    """Wrapper tipis `_is_degenerate_snapshot` (mudah di-test/di-mock)."""
    from app.collector.scheduler import _is_degenerate_snapshot

    return _is_degenerate_snapshot(
        len(snapshot.pons), snapshot.onu_count, known_pon_count, db_onu_total
    )


# ---------------------------------------------------------------------------
# Backup + delete (satu transaksi per OLT)
# ---------------------------------------------------------------------------
async def ensure_backup_tables(db: AsyncSession, suffix: str) -> tuple[str, str]:
    """Buat tabel backup tanggal ini kalau belum ada (tanpa constraint — CTAS
    tidak menyalin PK, jadi insert lintas run tidak bentrok id)."""
    onu_table = f"onus_prune_backup_{suffix}"
    alarm_table = f"alarms_prune_backup_{suffix}"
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
    return onu_table, alarm_table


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
            f"SELECT * FROM alarms WHERE onu_id IN :ids"
        ).bindparams(ids_param),
        {"ids": ids},
    )
    await db.execute(
        text(
            f"INSERT INTO {onu_backup_table} "
            f"SELECT * FROM onus WHERE id IN :ids"
        ).bindparams(bindparam("ids", expanding=True)),
        {"ids": ids},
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
            delete(ONU).where(ONU.id.in_(chunk)).returning(ONU.id)
        )
        deleted_ids.extend(result.scalars().all())
    deleted_set = set(deleted_ids)
    now = _now()
    for c in to_delete:
        if c.onu_uuid not in deleted_set:
            continue  # Sudah tidak ada saat DELETE — jangan klaim di audit.
        db.add(
            OnuPruningAudit(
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
                ONU.created_at,
            )
            .join(PON, ONU.pon_id == PON.id)
            .where(PON.olt_id == olt_id)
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
            "created_at": r[7],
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
    if not await try_acquire_prune_lock(db):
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
        )
    finally:
        try:
            await release_prune_lock(db)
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
    suffix = _backup_suffix(started)
    onu_backup_table = alarm_backup_table = ""
    try:
        if not dry_run:
            onu_backup_table, alarm_backup_table = await ensure_backup_tables(
                db, suffix
            )
            await db.flush()

        stmt = select(OLT).order_by(OLT.name)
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
        # fetch_live_snapshot, backup_and_delete) — bila atributnya expired
        # dan melempar MissingGreenlet di sana, itu ditangkap per-OLT.
        olt_ctx = [(olt, olt.id, olt.name) for olt in olts]

        for olt, olt_id, olt_name in olt_ctx:
            t0 = time.monotonic()
            result = OltPruneResult(olt_id=olt_id, olt_name=olt_name, status="checked")
            try:
                # Segarkan atribut ORM dari DB. Rollback di iterasi sebelumnya
                # meng-expire SEMUA objek di session (termasuk `olt` ini);
                # tanpa refresh, check_eligible/fetch_live_snapshot di bawah
                # melempar MissingGreenlet saat membaca atribut expired.
                # refresh() async dan memakai PK dari identity map, jadi
                # bekerja meski atribut sudah expired. Gagal refresh =
                # ditangkap per-OLT di except di bawah.
                await db.refresh(olt)
                skip = check_eligible(olt, started, snapshot_fresh_hours)
                if skip is not None:
                    result.status = "skipped"
                    result.skipped_reason = skip
                    summary.per_olt.append(result)
                    continue
                snapshot = await fetch_live_snapshot(olt)
                if snapshot is None:
                    result.status = "skipped"
                    result.skipped_reason = (
                        "fetch snapshot live gagal di semua protokol"
                    )
                    summary.per_olt.append(result)
                    continue
                result.live_onu_count = snapshot.onu_count
                db_rows = await _load_db_onu_rows(db, olt_id)
                result.db_onu_count = len(db_rows)
                known_pon_count = len({(r["slot"], r["port"]) for r in db_rows})
                if is_degenerate(snapshot, known_pon_count, len(db_rows)):
                    result.status = "skipped"
                    result.skipped_reason = (
                        f"snapshot degenerat (live {snapshot.onu_count} ONU / "
                        f"{len(snapshot.pons)} PON vs DB {len(db_rows)} ONU / "
                        f"{known_pon_count} PON) — dilewati demi keamanan"
                    )
                    summary.per_olt.append(result)
                    continue
                keys = live_onu_keys(snapshot)
                candidates = find_candidates(
                    db_rows,
                    keys,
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
                .where(OnuPruningRun.id == run_id)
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
) -> dict[str, Any]:
    """Entry point (dipakai API + CLI + loop). Buka session sendiri."""
    async with async_session() as db:
        summary = await run_cycle(
            db,
            dry_run=dry_run,
            mode=mode,
            olt_ids=olt_ids,
            threshold_hours=threshold_hours,
            snapshot_fresh_hours=snapshot_fresh_hours,
            max_per_olt=max_per_olt,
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
    ap.add_argument("--mode", default="manual",
                    help="mode run record (manual/scheduled/api).")
    args = ap.parse_args()

    if not args.live:
        print(json.dumps({
            "onu_prune_last_seen_hours": LAST_SEEN_THRESHOLD_HOURS,
            "onu_prune_snapshot_fresh_hours": SNAPSHOT_FRESH_HOURS,
            "onu_prune_max_per_olt": MAX_PER_OLT,
            "onu_prune_interval_hours": INTERVAL_HOURS,
            "onu_prune_auto_apply": AUTO_APPLY,
            "note": "tambah --live untuk menjalankan siklus (dry-run default).",
        }, indent=2))
        return 0

    dry_run = True
    if args.apply and not args.dry_run:
        dry_run = False
    olt_ids = [uuid.UUID(v) for v in args.olt_id] if args.olt_id else None
    try:
        result = await run_pruning_cycle(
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
