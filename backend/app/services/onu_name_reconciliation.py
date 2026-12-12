"""Rekonsiliasi nama ONU — nama lengkap dari web perangkat ke DB.

Latar belakang
--------------
Nama ONU di DB terpotong ~11-12 karakter karena poller membaca dari CLI
HSGQ (`show onu-info`) yang kolom namanya cuma 12 karakter lebar (format
tampilan firmware). Nama lengkap (sampai 26 karakter buat HSGQ) TERSIMPAN
penuh di config perangkat dan terlihat di web, tapi CLI cuma nunjukin 12
karakter pertama. Apostrof bikin lebih parah: perangkat menyimpan `'` sebagai
entitas `&#039;` (5 karakter), jadi "FINA NI'MAH" (11 kar.) di storage jadi
"FINA NI&#039;MAH" (15 kar.), CLI motong 12 pertama -> "FINA NI&#039",
decode -> "FINA NI" (7 kar.). Parser juga dulu ada bug misalignment
(diperbaiki B6, commit 965f378 — kini pulih sampai 12 karakter, tapi 12 itu
mentok CLI).

Frontend TIDAK memotong nama — dia menampilkan apa adanya dari DB tanpa cap
(bukti: "FINA NI'MATUN KAMILAH" 19 kar. dan "FARIH NU'MAN HAKIM" 17 kar.
tampil penuh). Jadi yang diperbaiki di sini adalah SUMBER DATA, bukan
tampilan.

Temuan desain (probing 4 Des 2026 — PENTING, jangan ulangi asumsi lama)
------------------------------------------------------------------------
Brief awal mengasumsikan endpoint bulk `/onutable` bekerja di semua OLT
HSGQ. SALAH: `/onutable` mengembalikan HTTP 200 dengan body KOSONG di 5/5
OLT HSGQ yang diprobe (Danguran, Pepe, Gumulan, Bulus Ayam Putih, Mirit
Kaibon2) dan 404 di TegalYoso (G02ID). SATU-SATUNYA OLT yang mengembalikan
data dari `/onutable` adalah Ngawen — dan Ngawen DIKECUALIKAN (web-nya beku
sejak 14 Nov 2026). Jadi sumber web yang dipakai di sini adalah per-ONU
`GET /onumgmt?form=base-info&port_id=X&onu_id=Y` (dipakai rename_hsgq,
terbukti): mengembalikan nama LENGKAP (mis. "ISNAINI HANDAYANI" 17 kar.,
"FASUM RT 01 SENDEN" 18 kar.) + `status` ("Online"/"Offline") untuk ONU
online MAUPUN offline, dengan kecepatan ~0,05 dtk/panggilan (seluruh fleet
~2.648 ONU HSGQ = ~2,5 menit per run).

Aturan update (fail-closed)
---------------------------
Satu baris DB HANYA di-update bila SEMUA kondisi terpenuhi:
(a) nama web (setelah decode) LEBIH PANJANG dari nama DB saat ini;
(b) nama DB saat ini (tidak kosong) adalah PREFIX dari nama web
    (perbandingan case-insensitive; nama web ditulis apa adanya);
(c) nama web BUKAN placeholder (ONU<port>/<onu>, ONT01/%, kosong, "NA").
    Nama DB placeholder tidak pernah lolos (b) karena placeholder bukan
    prefix nama pelanggan — dan job ini TIDAK memperbaiki placeholder
    (itu ranah auto-naming poller via PPPoE).
Bila salah satu kondisi gagal -> JANGAN update (dicatat skipped + alasan).
Nama DB kosong juga di-skip (bukan truncasi — ranah auto-naming).

Pengecekan kesegaran web (WAJIB, karena kasus Ngawen)
-----------------------------------------------------
Sebelum memakai nama web sebuah OLT, buktikan web-nya HIDUP: bandingkan
`status` web (base-info) vs status DB per ONU. Bila dari >= 10 ONU yang
dibandingkan, tingkat kesepakatan < 80% -> web dianggap beku/mencurigakan
dan OLT DIKECUALIKAN dari run ini. Bila > 50% panggilan base-info gagal
-> OLT juga dikecualikan. Ngawen (10.0.1.6) dan Sraten DIKECUALIKAN secara
hardcoded (by IP + nama + UUID) di samping pengecekan ini.

Guard B6 (polling tidak menimpa nama lengkap)
---------------------------------------------
`_onu_conflict_set` (scheduler.py) menulis nama sebagai SQL CASE: nama DB
dipertahankan bila LEBIH PANJANG dari nama poll DAN nama poll adalah prefix-
nya (`func.starts_with`, case-sensitive). Karena nama poll (CLI, decode) dan
nama web (base-info, decode) berasal dari string tersimpan yang SAMA di
perangkat, nama poll selalu prefix nama web — jadi nama hasil rekonsiliasi
TIDAK akan ditimpa poller. Ini DIVERIFIKASI sesudah apply pertama (tunggu
1-2 siklus poll, cek nama masih di DB).

Hanya tulis ke DB — TIDAK ADA write ke perangkat (tidak ada rename/save/
reboot/deregister). Sraten dikecualikan selamanya. Ngawen dikecualikan
(web beku; namanya tetap bisa dipulihkan via PPPoE/auto-naming).

Jalankan sebagai:  python -m app.services.onu_name_reconciliation [--live] [--apply]
    [--dry-run] [--olt-id UUID ...] [--max-per-olt N]
--live = siklus nyata (default dry-run; --apply = UPDATE sungguhan).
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

from sqlalchemy import bindparam, select, text, update  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: E402

from app.collector.adapters.hsgq.parser import decode_onu_name  # noqa: E402
from app.config import settings  # noqa: E402
from app.database import async_session, get_tenant_context, tenant_context  # noqa: E402
from app.models import (  # noqa: E402
    DEFAULT_TENANT_ID,
    OLT,
    ONU,
    PON,
    DeviceStatus,
    OnuNameReconAudit,
    OnuNameReconRun,
)
from app.services.auto_naming import HsgqWeb, is_placeholder  # noqa: E402
from app.services.onu_pruning import _sync_backup_columns  # noqa: E402
from app.services.provisioning import is_sraten  # noqa: E402

logger = logging.getLogger(__name__)

# --- Konfigurasi (env / settings; getattr defensif supaya impor tidak gagal
# kalau config.py belum diperbarui) -----------------------------------------
INTERVAL_HOURS = float(
    os.environ.get(
        "ONU_NAME_RECON_INTERVAL_HOURS",
        getattr(settings, "onu_name_recon_interval_hours", 6.0),
    )
)
AUTO_APPLY = os.environ.get(
    "ONU_NAME_RECON_AUTO_APPLY",
    str(getattr(settings, "onu_name_recon_auto_apply", False)),
).lower() in ("1", "true", "yes", "on")
MAX_PER_OLT = int(
    os.environ.get(
        "ONU_NAME_RECON_MAX_PER_OLT",
        getattr(settings, "onu_name_recon_max_per_olt", 100),
    )
)
SNAPSHOT_FRESH_HOURS = float(
    os.environ.get(
        "ONU_NAME_RECON_SNAPSHOT_FRESH_HOURS",
        getattr(settings, "onu_name_recon_snapshot_fresh_hours", 1.0),
    )
)
# Jeda antar OLT (detik) — jangan membanjiri perangkat.
PACE_SECONDS = 0.5

# Kunci advisory lock rekonsiliasi (PostgreSQL, session-level). BEDA dari
# kunci pruning (2026120301) supaya kedua job bisa jalan beriringan tanpa
# saling blokir. Dipilih 2026120401 (tanggal job dibangun + 01).
RECON_ADVISORY_LOCK_KEY = 2026120401

# --- Pengecualian hardcoded -------------------------------------------------
# Ngawen: web /onutable-nya BEKU sejak 14 Nov 2026 (dua fetch 60 dtk
# berselang byte-identik 28.228 byte; PON 3 ONU 33 receive_power="-inf"
# tapi status "Online"). JOGO-MON (CLI) adalah kebenaran untuk Ngawen;
# web Ngawen TIDAK BOLEH dipakai sebagai sumber nama. Dicocokkan via IP +
# UUID + nama (nama DB punya spasi di depan: " OLT-DIST-NGAWEN-...").
NGAWEN_IP = "10.0.1.6"
NGAWEN_ID = uuid.UUID("c49e8e44-5511-46e1-8936-cabe2f7075de")
NGAWEN_NAME = "OLT-DIST-NGAWEN-JONGGRANGAN-KWAREN"


def is_ngawen(olt: OLT) -> bool:
    """True kalau OLT ini Ngawen (IP / UUID / nama tanpa spasi di depan)."""
    return (
        olt.ip_address == NGAWEN_IP
        or olt.id == NGAWEN_ID
        or (olt.name or "").strip() == NGAWEN_NAME
    )


# --- Pengecekan kesegaran web ----------------------------------------------
# Tingkat kesepakatan status web-vs-DB minimum (dari >= 10 ONU yang
# dibandingkan). Di bawah ini web dianggap beku/mencurigakan -> OLT dilewati.
FRESH_AGREE_MIN = 0.80
FRESH_MIN_COMPARED = 10
# Bila lebih dari separuh panggilan base-info gagal (timeout/404/code != 1),
# OLT dilewati — web-nya tidak bisa diandalkan.
FETCH_ERROR_MAX_RATE = 0.5


class ReconAlreadyRunning(Exception):
    """Dilempar bila advisory lock rekonsiliasi sudah dipegang run lain.

    Bukan kegagalan — run kedua DITOLAK dengan jelas (API: HTTP 409;
    CLI/loop: dilewati, bukan error).
    """

    def __init__(self, running_run_id: uuid.UUID | None = None):
        self.running_run_id = running_run_id
        msg = "run rekonsiliasi nama lain sedang berjalan"
        if running_run_id is not None:
            msg += f" (run_id={running_run_id})"
        super().__init__(msg)


def _lock_key(tenant_id: uuid.UUID) -> int:
    if tenant_id == DEFAULT_TENANT_ID:
        return RECON_ADVISORY_LOCK_KEY
    return RECON_ADVISORY_LOCK_KEY + (tenant_id.int % 100000)


async def try_acquire_recon_lock(db: AsyncSession, tenant_id: uuid.UUID = DEFAULT_TENANT_ID) -> bool:
    """Pegang advisory lock rekonsiliasi pada koneksi session ini."""
    result = await db.execute(
        text("SELECT pg_try_advisory_lock(:key)"), {"key": _lock_key(tenant_id)}
    )
    return bool(result.scalar())


async def release_recon_lock(db: AsyncSession, tenant_id: uuid.UUID = DEFAULT_TENANT_ID) -> None:
    """Lepas advisory lock (best-effort; hasil SELECT HARUS dibaca)."""
    result = await db.execute(
        text("SELECT pg_advisory_unlock(:key)"), {"key": _lock_key(tenant_id)}
    )
    result.scalar()


async def _find_running_run_id(db: AsyncSession) -> uuid.UUID | None:
    """ID run rekonsiliasi yang sedang berstatus 'running' (untuk pesan 409)."""
    row = (
        await db.execute(
            select(OnuNameReconRun.id)
            .where(OnuNameReconRun.status == "running", OnuNameReconRun.tenant_id == (get_tenant_context() or DEFAULT_TENANT_ID))
            .order_by(OnuNameReconRun.started_at.desc())
            .limit(1)
        )
    ).first()
    return row[0] if row else None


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
class NameReconCandidate:
    """Satu baris ONU DB yang namanya terpotong dan bisa dipulihkan dari web."""

    onu_uuid: uuid.UUID
    olt_id: uuid.UUID
    olt_name: str
    pon_label: str
    onu_number: int
    old_name: str | None
    new_name: str
    onu_status: str
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "onu_uuid": str(self.onu_uuid),
            "pon": self.pon_label,
            "onu_number": self.onu_number,
            "old_name": self.old_name,
            "new_name": self.new_name,
            "status": self.onu_status,
            "reason": self.reason,
        }


@dataclass(slots=True)
class OltReconResult:
    olt_id: uuid.UUID
    olt_name: str
    status: str = "checked"  # checked | skipped | error
    candidates: list[NameReconCandidate] = field(default_factory=list)
    updated: int = 0
    updated_ids: list[str] = field(default_factory=list)
    skipped_reason: str | None = None
    error: str | None = None
    web_onu_count: int | None = None
    db_onu_count: int | None = None
    web_agree: int | None = None
    web_compared: int | None = None
    fetch_errors: int = 0
    duration_seconds: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "olt_id": str(self.olt_id),
            "olt_name": self.olt_name,
            "status": self.status,
            "candidates": len(self.candidates),
            "candidate_detail": [c.to_dict() for c in self.candidates],
            "updated": self.updated,
            "skipped_reason": self.skipped_reason,
            "error": self.error,
            "web_onu_count": self.web_onu_count,
            "db_onu_count": self.db_onu_count,
            "web_agree": self.web_agree,
            "web_compared": self.web_compared,
            "fetch_errors": self.fetch_errors,
            "duration_seconds": self.duration_seconds,
        }


@dataclass(slots=True)
class ReconRunSummary:
    run_id: uuid.UUID
    started_at: datetime
    dry_run: bool
    mode: str
    finished_at: datetime | None = None
    error: str | None = None
    per_olt: list[OltReconResult] = field(default_factory=list)

    @property
    def total_checked(self) -> int:
        return sum(1 for r in self.per_olt if r.status == "checked")

    @property
    def total_skipped(self) -> int:
        return sum(1 for r in self.per_olt if r.status == "skipped")

    @property
    def total_candidates(self) -> int:
        return sum(len(r.candidates) for r in self.per_olt)

    @property
    def total_updated(self) -> int:
        return sum(r.updated for r in self.per_olt)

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
            "total_updated": self.total_updated,
            "error": self.error,
            "per_olt": [r.to_dict() for r in self.per_olt],
        }


# ---------------------------------------------------------------------------
# Kelayakan OLT + aturan kandidat (murni)
# ---------------------------------------------------------------------------
def check_eligible(
    olt: OLT, now: datetime, snapshot_fresh_hours: float = SNAPSHOT_FRESH_HOURS
) -> str | None:
    """None kalau OLT layak direkonsiliasi; kalau tidak, kembalikan alasan skip.

    Murni (gampang di-test): tidak ada I/O. HSGQ saja — vendor lain tidak
    punya endpoint web `/onumgmt` yang sama (VSOL/HIOSO/C-Data/G02ID
    adalah follow-up terpisah).
    """
    # Eksklusi Sraten/Ngawen adalah kekhasan fleet Joglonet: hanya
    # tenant bawaan. OLT tenant lain dengan IP/nama sama tidak ikut.
    if (get_tenant_context() or DEFAULT_TENANT_ID) == DEFAULT_TENANT_ID and is_sraten(olt):
        return "sraten dikecualikan selamanya"
    if (get_tenant_context() or DEFAULT_TENANT_ID) == DEFAULT_TENANT_ID and is_ngawen(olt):
        return "ngawen dikecualikan (web beku sejak 14 Nov 2026)"
    if (olt.vendor or "") != "HSGQ-E04MID":
        return f"vendor {olt.vendor} bukan HSGQ-E04MID (di luar cakupan)"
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


def _norm_status(raw: str | None) -> str | None:
    """Normalisasi status web ("Online"/"Offline") ke 'online'/'offline'."""
    if raw is None:
        return None
    s = str(raw).strip().lower()
    if s in ("online", "up", "on", "true", "1"):
        return "online"
    if s in ("offline", "down", "off", "false", "0"):
        return "offline"
    return s


def check_web_freshness(
    web_names: dict[tuple[int, int], dict[str, Any]],
    db_rows: list[dict[str, Any]],
    fetch_errors: int = 0,
) -> tuple[str | None, int, int]:
    """Guard kesegaran web (murni): bandingkan status web vs status DB.

    web_names: {(port, onu): {"name": str, "status": str}} dari base-info.
    db_rows: baris DB OLT itu (kunci port, onu_id, status).
    Kembalikan (alasan_skip_atau_None, jumlah_sepakat, jumlah_dibandingkan).

    Aturan:
    - Bila > 50% panggilan base-info gagal -> web tidak bisa diandalkan.
    - Bila dari >= 10 ONU yang dibandingkan, kesepakatan status < 80% ->
      web dianggap beku/mencurigakan (pola Ngawen: web bilang PON 3 = 34
      Online sementara CLI/DB bilang 0/34) -> OLT dilewati.
    - Di bawah 10 ONU yang dibandingkan, tidak ada cukup bukti untuk
      menolak — lolos (OLT kecil tetap bisa direkonsiliasi; risiko
      ditanggung aturan kandidat yang fail-closed).
    """
    total = len(db_rows)
    if total and fetch_errors > FETCH_ERROR_MAX_RATE * total:
        return (
            f"web tidak bisa diandalkan ({fetch_errors}/{total} panggilan "
            f"base-info gagal > 50%)",
            0,
            0,
        )
    db_status = {
        (r["port"], r["onu_id"]): str(r.get("status") or "").strip().lower()
        for r in db_rows
    }
    agree = compared = 0
    for key, w in web_names.items():
        ds = db_status.get(key)
        ws = _norm_status(w.get("status"))
        if ds is None or ws is None:
            continue
        compared += 1
        if ds == ws:
            agree += 1
    if compared >= FRESH_MIN_COMPARED and agree < FRESH_AGREE_MIN * compared:
        return (
            f"web tidak segar (status web-vs-DB sepakat {agree}/{compared} "
            f"< 80% — kemungkinan web beku, pola Ngawen)",
            agree,
            compared,
        )
    return (None, agree, compared)


def find_name_candidates(
    db_rows: list[dict[str, Any]],
    web_names: dict[tuple[int, int], dict[str, Any]],
    *,
    olt_id: uuid.UUID,
    olt_name: str,
) -> list[NameReconCandidate]:
    """Cari kandidat dari DB + nama web — TANPA I/O (murni).

    db_rows: tiap baris punya kunci id, slot, port, onu_id, name, status.
    web_names: {(port, onu): {"name": str (sudah decode), "status": str}}.
    Aturan (fail-closed, SEMUA harus terpenuhi):
    (a) nama web LEBIH PANJANG dari nama DB;
    (b) nama DB (tidak kosong) adalah PREFIX dari nama web
        (perbandingan case-insensitive; nama web ditulis apa adanya);
    (c) nama web BUKAN placeholder.
    Nama DB placeholder / kosong TIDAK PERNAH jadi kandidat (bukan
    truncasi — ranah auto-naming poller via PPPoE).
    """
    out: list[NameReconCandidate] = []
    for r in db_rows:
        key = (r["port"], r["onu_id"])
        w = web_names.get(key)
        if w is None:
            continue  # Web tidak mengembalikan ONU ini — jangan tebak.
        web_name = (w.get("name") or "").strip()
        db_name = (r.get("name") or "").strip()
        if not web_name:
            continue
        if is_placeholder(web_name):
            continue  # (c) nama web placeholder — jangan tulis.
        if not db_name or is_placeholder(db_name):
            continue  # Bukan truncasi — ranah auto-naming (PPPoE).
        if len(web_name) <= len(db_name):
            continue  # (a) nama web harus LEBIH PANJANG.
        if not web_name.lower().startswith(db_name.lower()):
            continue  # (b) nama DB harus prefix nama web.
        out.append(
            NameReconCandidate(
                onu_uuid=r["id"],
                olt_id=olt_id,
                olt_name=olt_name,
                pon_label=f"{r['slot']}/{r['port']}",
                onu_number=r["onu_id"],
                old_name=r.get("name"),
                new_name=web_name,
                onu_status=str(r.get("status") or "?"),
                reason=(
                    f"nama DB {len(db_name)} kar. adalah prefix nama web "
                    f"{len(web_name)} kar."
                ),
            )
        )
    return out


# ---------------------------------------------------------------------------
# Fetch web (blocking — dijalankan via asyncio.to_thread oleh pemanggil)
# ---------------------------------------------------------------------------
def _fetch_web_names_blocking(
    web: HsgqWeb, pairs: list[tuple[int, int]]
) -> tuple[dict[tuple[int, int], dict[str, Any]], int]:
    """GET base-info per ONU (blocking urllib) -> {(port, onu): {...}}.

    Mengembalikan (names, fetch_errors). Satu ONU gagal (timeout/404/
    code != 1/data kosong) HANYA dihitung sebagai error untuk ONU itu —
    tidak menggagalkan OLT. Nama di-decode via decode_onu_name (entitas
    lengkap + terpotong, urutan yang benar sebelum html.unescape).
    """
    names: dict[tuple[int, int], dict[str, Any]] = {}
    errors = 0
    for port, onu in pairs:
        try:
            _st, jb, _ = web.call(
                "GET",
                "/onumgmt?form=base-info&port_id=%d&onu_id=%d" % (port, onu),
                timeout=20,
            )
            d = jb.get("data", {}) if isinstance(jb.get("data"), dict) else {}
            if jb.get("code") != 1 or not d:
                errors += 1
                continue
            raw_name = d.get("onu_name")
            if raw_name is None:
                errors += 1
                continue
            names[(port, onu)] = {
                "name": decode_onu_name(str(raw_name)),
                "status": d.get("status"),
            }
        except Exception:  # noqa: BLE001 — satu ONU gagal != OLT gagal
            errors += 1
            logger.debug(
                "NameRecon: base-info gagal untuk PON %d ONU %d",
                port,
                onu,
                exc_info=True,
            )
    return names, errors


# ---------------------------------------------------------------------------
# Backup + update (satu transaksi per OLT)
# ---------------------------------------------------------------------------
async def ensure_backup_table(db: AsyncSession, suffix: str) -> str:
    """Buat tabel backup tanggal ini kalau belum ada (tanpa constraint).

    Hanya baris ONU yang AKAN diubah yang di-backup (INSERT ... WHERE id
    IN ... di backup_and_update) — bukan seluruh tabel. Sinkronkan kolom
    dengan `onus` (pola pruning 4 Des 2026) supaya perubahan skema tidak
    mematahkan INSERT backup.
    """
    table = f"onus_name_recon_backup_{suffix}"
    await db.execute(
        text(f"CREATE TABLE IF NOT EXISTS {table} AS SELECT * FROM onus WHERE 1 = 0")
    )
    await _sync_backup_columns(db, table, "onus")
    return table


async def backup_and_update(
    db: AsyncSession,
    *,
    run_id: uuid.UUID,
    olt_id: uuid.UUID,
    candidates: list[NameReconCandidate],
    backup_table: str,
    max_per_olt: int,
) -> tuple[int, list[str]]:
    """Backup lalu UPDATE nama kandidat (maks max_per_olt), tulis audit.

    Dipanggil dalam transaksi pemanggil (commit per OLT). UPDATE memakai
    guard optimistis `WHERE id = :id AND name = :old_name` — bila nama DB
    sudah berubah sejak kandidat dihitung (mis. poller/auto-naming menulis
    duluan), baris itu TIDAK di-update dan TIDAK masuk audit (dilaporkan
    sebagai tidak ter-update, bukan diklaim berhasil). Audit hanya untuk
    baris yang BENAR-BENAR ter-update (RETURNING id).

    Kembalikan (jumlah_diupdate, [id ONU yang di-update]).
    """
    to_update = candidates[:max_per_olt]
    if not to_update:
        return 0, []
    ids = tuple(c.onu_uuid for c in to_update)
    ids_param = bindparam("ids", expanding=True)
    await db.execute(
        text(f"INSERT INTO {backup_table} SELECT * FROM onus WHERE id IN :ids")
        .bindparams(ids_param),
        {"ids": ids, "tid": get_tenant_context() or DEFAULT_TENANT_ID},
    )
    updated_ids: list[uuid.UUID] = []
    now = _now()
    by_id = {c.onu_uuid: c for c in to_update}
    for c in to_update:
        result = await db.execute(
            update(ONU)
            .where(ONU.id == c.onu_uuid, ONU.name == c.old_name, ONU.tenant_id == (get_tenant_context() or DEFAULT_TENANT_ID))
            .values(name=c.new_name)
            .returning(ONU.id)
        )
        row_id = result.scalar_one_or_none()
        if row_id is None:
            continue  # Nama DB sudah berubah — jangan klaim di audit.
        updated_ids.append(row_id)
        db.add(
            OnuNameReconAudit(
                tenant_id=get_tenant_context() or DEFAULT_TENANT_ID,
                run_id=run_id,
                olt_id=olt_id,
                onu_id=c.onu_uuid,
                pon_label=c.pon_label,
                onu_number=c.onu_number,
                old_name=c.old_name,
                new_name=c.new_name,
                onu_status=c.onu_status,
                updated_at=now,
                backup_table=backup_table,
            )
        )
    return len(updated_ids), [str(i) for i in updated_ids]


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
        }
        for r in rows
    ]


async def _load_olt_creds(
    db: AsyncSession, olt_id: uuid.UUID
) -> tuple[str, str, str] | None:
    """(host, ssh_username, ssh_password_plain) untuk web HSGQ OLT ini.

    HSGQ web memakai kredensial SSH. Dekripsi in-memory; password TIDAK
    PERNAH ditulis ke log/file. None bila kredensial tidak lengkap.
    """
    from app.services.crypto import decrypt

    olt = await db.get(OLT, olt_id)
    if olt is None:
        return None
    user = olt.ssh_username or ""
    pw = decrypt(olt.ssh_password) if olt.ssh_password else None
    if not user or not pw:
        return None
    return (olt.ip_address, user, pw)


async def run_cycle(
    db: AsyncSession,
    *,
    dry_run: bool = True,
    mode: str = "manual",
    olt_ids: list[uuid.UUID] | None = None,
    max_per_olt: int = MAX_PER_OLT,
    snapshot_fresh_hours: float = SNAPSHOT_FRESH_HOURS,
    tenant_id: uuid.UUID = DEFAULT_TENANT_ID,
) -> ReconRunSummary:
    """Satu siklus rekonsiliasi fleet (entry point yang memegang lock).

    Pegang advisory lock SEBELUM membuat run record. Bila lock sudah
    dipegang run lain, lempar `ReconAlreadyRunning` TANPA membuat run
    record. Lock dilepas di `finally`.
    """
    if not await try_acquire_recon_lock(db, tenant_id):
        running_id = await _find_running_run_id(db)
        raise ReconAlreadyRunning(running_id)
    try:
        return await _run_cycle_locked(
            db,
            dry_run=dry_run,
            mode=mode,
            olt_ids=olt_ids,
            max_per_olt=max_per_olt,
            snapshot_fresh_hours=snapshot_fresh_hours,
            tenant_id=tenant_id,
        )
    finally:
        try:
            await release_recon_lock(db, tenant_id)
        except Exception:  # noqa: BLE001 — lepas lock best-effort saja
            logger.exception("NameRecon: gagal melepas advisory lock")


async def _run_cycle_locked(
    db: AsyncSession,
    *,
    dry_run: bool = True,
    mode: str = "manual",
    olt_ids: list[uuid.UUID] | None = None,
    max_per_olt: int = MAX_PER_OLT,
    snapshot_fresh_hours: float = SNAPSHOT_FRESH_HOURS,
    tenant_id: uuid.UUID = DEFAULT_TENANT_ID,
) -> ReconRunSummary:
    """Isi siklus rekonsiliasi (dipanggil `run_cycle` SETELAH lock dipegang).

    Dry-run = tanpa UPDATE/backup/audit (hanya run record + kandidat).
    Apply = backup + UPDATE + audit per OLT. Run record dibuat di awal
    (status running) lalu di-update di akhir via UPDATE berdasarkan run_id
    (menghindari objek ORM yang expired setelah commit per OLT). Satu OLT
    gagal tidak menggagalkan run.
    """
    started = _now()
    run = OnuNameReconRun(
        tenant_id=tenant_id,
        started_at=started,
        dry_run=dry_run,
        mode=mode,
        status="running",
    )
    db.add(run)
    await db.flush()  # run.id terisi
    run_id = run.id
    summary = ReconRunSummary(
        run_id=run_id, started_at=started, dry_run=dry_run, mode=mode
    )
    suffix = _backup_suffix(started, tenant_id)
    backup_table = ""
    try:
        if not dry_run:
            backup_table = await ensure_backup_table(db, suffix)
            await db.flush()

        stmt = select(OLT).where(OLT.tenant_id == tenant_id).order_by(OLT.name)
        if olt_ids:
            stmt = stmt.where(OLT.id.in_(olt_ids))
        olts = (await db.execute(stmt)).scalars().all()
        # Snapshot id/nama OLT ke data POLOS segera setelah load (pola
        # pruning 3 Des 2026): rollback meng-expire SEMUA objek ORM di
        # session — termasuk PRIMARY KEY — sehingga konstruksi result di
        # luar try bisa melempar MissingGreenlet. Atribut polos tidak
        # pernah expired.
        olt_ctx = [(olt, olt.id, olt.name) for olt in olts]

        for olt, olt_id, olt_name in olt_ctx:
            t0 = time.monotonic()
            result = OltReconResult(olt_id=olt_id, olt_name=olt_name, status="checked")
            try:
                await db.refresh(olt)
                skip = check_eligible(olt, started, snapshot_fresh_hours)
                if skip is not None:
                    result.status = "skipped"
                    result.skipped_reason = skip
                    summary.per_olt.append(result)
                    continue
                creds = await _load_olt_creds(db, olt_id)
                if creds is None:
                    result.status = "skipped"
                    result.skipped_reason = "kredensial web OLT tidak lengkap"
                    summary.per_olt.append(result)
                    continue
                host, user, pw = creds
                db_rows = await _load_db_onu_rows(db, olt_id)
                result.db_onu_count = len(db_rows)
                pairs = [(r["port"], r["onu_id"]) for r in db_rows]
                # Fetch web di thread terpisah (urllib blocking) supaya
                # event loop tetap responsif selama ~2,5 menit run fleet.
                web = HsgqWeb(host, [("ssh", user, pw)])
                if not await asyncio.to_thread(web.login):
                    result.status = "skipped"
                    result.skipped_reason = "login web OLT gagal"
                    summary.per_olt.append(result)
                    continue
                web_names, fetch_errors = await asyncio.to_thread(
                    _fetch_web_names_blocking, web, pairs
                )
                result.web_onu_count = len(web_names)
                result.fetch_errors = fetch_errors
                fresh_skip, agree, compared = check_web_freshness(
                    web_names, db_rows, fetch_errors
                )
                result.web_agree = agree
                result.web_compared = compared
                if fresh_skip is not None:
                    result.status = "skipped"
                    result.skipped_reason = fresh_skip
                    summary.per_olt.append(result)
                    continue
                candidates = find_name_candidates(
                    db_rows,
                    web_names,
                    olt_id=olt_id,
                    olt_name=olt_name,
                )
                result.candidates = candidates
                if not dry_run and candidates:
                    updated, updated_ids = await backup_and_update(
                        db,
                        run_id=run_id,
                        olt_id=olt_id,
                        candidates=candidates,
                        backup_table=backup_table,
                        max_per_olt=max_per_olt,
                    )
                    result.updated = updated
                    result.updated_ids = updated_ids
                await db.commit()
            except Exception as exc:  # noqa: BLE001 — satu OLT gagal ≠ run gagal
                logger.exception("NameRecon %s gagal", olt_name)
                result.status = "error"
                result.error = f"{type(exc).__name__}: {exc}"
                try:
                    await db.rollback()
                except Exception:  # noqa: BLE001
                    logger.exception("NameRecon: gagal rollback setelah error OLT")
            finally:
                result.duration_seconds = time.monotonic() - t0
            summary.per_olt.append(result)
            await asyncio.sleep(PACE_SECONDS)
    except Exception as exc:  # noqa: BLE001 — gagal total (bukan per-OLT)
        logger.exception("NameRecon: siklus gagal total")
        summary.error = f"{type(exc).__name__}: {exc}"
        try:
            await db.rollback()
        except Exception:  # noqa: BLE001
            pass
    finally:
        summary.finished_at = _now()
        try:
            await db.execute(
                update(OnuNameReconRun)
                .where(OnuNameReconRun.id == run_id, OnuNameReconRun.tenant_id == tenant_id)
                .values(
                    finished_at=summary.finished_at,
                    total_olts_checked=summary.total_checked,
                    total_candidates=summary.total_candidates,
                    total_updated=summary.total_updated,
                    total_skipped=summary.total_skipped,
                    status="failed" if summary.error else "completed",
                    error=summary.error,
                    summary=summary.to_dict(),
                )
            )
            await db.commit()
        except Exception:  # noqa: BLE001
            logger.exception("NameRecon: gagal menulis run record akhir")
            try:
                await db.rollback()
            except Exception:  # noqa: BLE001
                pass
    return summary


async def run_name_recon_cycle(
    *,
    dry_run: bool = True,
    mode: str = "manual",
    olt_ids: list[uuid.UUID] | None = None,
    max_per_olt: int = MAX_PER_OLT,
    snapshot_fresh_hours: float = SNAPSHOT_FRESH_HOURS,
    tenant_id: uuid.UUID = DEFAULT_TENANT_ID,
) -> dict[str, Any]:
    """Entry point (dipakai API + CLI + loop). Buka session sendiri.

    Session HARUS terikat ke SATU koneksi khusus selama siklus (pola
    pruning 4 Des 2026): advisory lock itu session-level (= koneksi-
    level); bila session ganti koneksi di tengah jalan, `release` jalan
    di koneksi yang SALAH dan lock nyangkut. Dengan session yang di-bind
    ke satu koneksi eksplisit, acquire + release DIJAMIN di koneksi yang
    sama.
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
                    max_per_olt=max_per_olt,
                    snapshot_fresh_hours=snapshot_fresh_hours,
                    tenant_id=tenant_id,
                )
    return summary.to_dict()


# ---------------------------------------------------------------------------
# CLI: python -m app.services.onu_name_reconciliation [--live] [--apply]
# ---------------------------------------------------------------------------
async def main() -> int:
    """CLI. Default (tanpa --live) = cetak konfigurasi + keluar."""
    ap = argparse.ArgumentParser(
        description="Rekonsiliasi nama ONU dari web perangkat (JOGO-MON)"
    )
    ap.add_argument("--live", action="store_true",
                    help="jalankan satu siklus nyata (default: dry-run)")
    ap.add_argument("--apply", action="store_true",
                    help="UPDATE sungguhan (default: dry-run). Hanya dengan --live.")
    ap.add_argument("--dry-run", action="store_true",
                    help="paksa dry-run (menang atas --apply).")
    ap.add_argument("--olt-id", action="append", default=[],
                    help="batasi ke OLT ini (UUID, bisa diulang).")
    ap.add_argument("--max-per-olt", type=int, default=MAX_PER_OLT)
    ap.add_argument("--tenant-id", default=str(DEFAULT_TENANT_ID),
                    help="tenant yang dijalankan (default tenant bawaan).")
    ap.add_argument("--mode", default="manual",
                    help="mode run record (manual/scheduled/api).")
    args = ap.parse_args()

    if not args.live:
        print(json.dumps({
            "onu_name_recon_interval_hours": INTERVAL_HOURS,
            # Nilai env/default SAJA (dipakai sebagai seed saat baris DB
            # pertama dibuat). Nilai EFEKTIF dibaca dari DB tiap siklus
            # (Settings -> Otomatisasi) oleh scheduler, yang meneruskannya
            # lewat flag --apply — subprocess tidak pernah apply dari env.
            "onu_name_recon_auto_apply": AUTO_APPLY,
            "onu_name_recon_max_per_olt": MAX_PER_OLT,
            "onu_name_recon_snapshot_fresh_hours": SNAPSHOT_FRESH_HOURS,
            "note": "tambah --live untuk menjalankan siklus (dry-run default). "
                    "Nilai efektif auto-apply ada di DB (Settings -> Otomatisasi).",
        }, indent=2))
        return 0

    dry_run = True
    if args.apply and not args.dry_run:
        dry_run = False
    olt_ids = [uuid.UUID(v) for v in args.olt_id] if args.olt_id else None
    try:
        result = await run_name_recon_cycle(
            tenant_id=uuid.UUID(args.tenant_id),
            dry_run=dry_run,
            mode=args.mode,
            olt_ids=olt_ids,
            max_per_olt=args.max_per_olt,
        )
    except ReconAlreadyRunning as exc:
        logger.info("NameRecon CLI dilewati: %s", exc)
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
        logger.exception("NameRecon CLI gagal")
        print(json.dumps({"error": f"{type(exc).__name__}: {exc}"}, indent=2))
        return 1
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if not result.get("error") else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
