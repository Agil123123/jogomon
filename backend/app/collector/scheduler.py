"""Scheduler polling async — loop background yang dijalankan lewat `lifespan`.

Per siklus: ambil semua OLT, poll paralel (batas `POLLING_CONCURRENCY`),
persist snapshot ke DB (upsert idempotent), catat PollingLog, evaluasi alarm,
lalu broadcast event WebSocket. Kegagalan diisolasi per OLT — satu OLT yang
macet tidak boleh menggagalkan siklus atau OLT lain.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import time
import uuid
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import BigInteger, and_, case, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

WIB = ZoneInfo("Asia/Jakarta")

from app.api.websocket import broadcast_event
from app.collector.adapters.cdata import build_collectors as build_cdata_collectors
from app.collector.adapters.hioso import build_collectors as build_hioso_collectors
from app.collector.adapters.hsgq import build_collectors as build_hsgq_collectors
from app.collector.adapters.hsgq.parser import looks_like_cli_error
from app.collector.adapters.vsol import build_collectors as build_vsol_collectors
from app.collector.base import Collector, CollectorError, OLTSnapshot, ONUData, PONData, UplinkData
from app.config import settings
from app.database import async_session, tenant_context
from app.models import (
    DEFAULT_TENANT_ID,
    ONU,
    OLT,
    PON,
    Alarm,
    DeviceStatus,
    ONUOpticalHistory,
    OnuTrafficDaily,
    PollingInterval,
    PollingLog,
    PollingProtocol,
    PollingStatus,
    PortStatus,
    TrafficHistory,
    UplinkPort,
)
from app.schemas import (
    WS_ALARM,
    WS_OLT_STATUS,
)
from app.services.alarms import evaluate_olt_tree
from app.services.auto_apply_config import (
    KEY_NAME_RECON as _AUTO_APPLY_NAME_RECON,
)
from app.services.auto_apply_config import (
    KEY_PRUNING as _AUTO_APPLY_PRUNING,
)
from app.services.auto_apply_config import (
    get_effective_auto_apply as _get_db_auto_apply,
)
from app.services.auto_naming_config import (
    get_effective_config,
    get_or_create_config,
)
from app.services.optical import Thresholds, get_thresholds, is_degraded
from app.services.telegram import notify_alarm, notify_recovery
from app.services.tenancy import list_job_tenant_ids

logger = logging.getLogger(__name__)

# Root backend (parent dari app/) untuk cwd subprocess job. Dulu hardcode
# /opt/jogomon/backend — di instalasi Docker path itu tidak ada dan
# subprocess pruning/recon/prediction gagal spawn (FileNotFoundError).
_BACKEND_DIR = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)

# Jeda antar siklus saat tabel polling interval belum punya nilai.
_DEFAULT_CYCLE_SECONDS = 60

# Timeout per-worker poll satu OLT. Batas keras kolektor: SSH 120 dtk
# (ssh.py _TOTAL_BUDGET) + fast retry 60 dtk (total terburuk 185 dtk),
# SNMP 45 dtk (snmp.py _TOTAL_BUDGET); persist +
# evaluasi alarm + notifikasi Telegram (10 dtk/panggilan) wajarnya < 90 dtk.
# 240 dtk memberi headroom ~2x dari kasus terburuk yang sah; worker yang
# melewatinya sudah pasti nyangkut (contoh: DELETE cascade 29+ menit,
# 26 Nov 2026) dan dibatalkan supaya siklus tetap jalan — OLT itu dicoba
# lagi siklus berikut. Alarm yang sudah ter-commit di DB tidak hilang
# kalau worker dibatalkan saat notifikasi.
_WORKER_TIMEOUT_SECONDS = 240.0

# Backstop absolut satu siklus penuh. Siklus normal ~60-90 dtk (18 OLT /
# concurrency 4); 900 dtk = 2x lipat dari siklus buruk sekalipun. Kalau
# tercapai, gather dibatalkan dan loop lanjut ke siklus berikut.
_CYCLE_TIMEOUT_SECONDS = 900.0

_stop = asyncio.Event()


def _state_path(base_path: str, tenant_id: uuid.UUID) -> str:
    """File state job per tenant; tenant bawaan memakai nama lama persis
    (perilaku/state Joglonet tidak berubah), tenant lain suffix id."""
    if tenant_id == DEFAULT_TENANT_ID:
        return base_path
    root, ext = os.path.splitext(base_path)
    return f"{root}-{str(tenant_id)[:8]}{ext}"


async def run_polling_loop() -> None:
    """Loop utama. Berjalan sampai `stop_polling()` dipanggil (shutdown)."""
    logger.info(
        "Scheduler polling aktif (concurrency=%d)", settings.polling_concurrency
    )
    while not _stop.is_set():
        started = time.monotonic()
        try:
            await _run_cycle()
        except Exception:  # noqa: BLE001 — siklus tidak boleh mati karena satu bug
            logger.exception("Siklus polling gagal")
        interval = await _cycle_interval()
        delay = max(5.0, interval - (time.monotonic() - started))
        try:
            await asyncio.wait_for(_stop.wait(), timeout=delay)
        except asyncio.TimeoutError:
            pass
    logger.info("Scheduler polling berhenti")


async def stop_polling() -> None:
    _stop.set()


# --------------------------------------------------------------------------
# Penamaan otomatis ONU
# --------------------------------------------------------------------------
# Loop terpisah dari polling. Satu siklus auto-naming melakukan I/O blocking
# ke perangkat (~7-8 mnt) dan TIDAK BOLEH dijalankan di event loop utama.
# asyncio.to_thread + asyncio.run dengan engine async yang sama TERBUKTI
# GAGAL ("Future attached to a different loop", test 30 Nov 2026) — karena
# itu siklus dijalankan sebagai SUBPROCESS (python -m app.services.auto_naming
# --live) dengan env var dari konfigurasi DB. Parent hanya menunggu proses
# selesai (non-blocking) lalu menyimpan report JSON ke DB. Polling 60 dtk
# tidak pernah tertunda oleh siklus ini.
_AUTO_NAMING_CHECK_SECONDS = 60.0
_AUTO_NAMING_SUBPROCESS_TIMEOUT = 1800.0
# Dir report siklus auto-naming. WAJIB di luar /tmp: backend berjalan dengan
# PrivateTmp=true sehingga /tmp-nya adalah tmpfs kosong yang tidak bisa
# dilihat subprocess — report yang ditulis ke /tmp/olt-probe hilang dan
# loop mencatat "report tidak ditemukan" (insiden 30 Nov 2026, siklus live
# pertama: 35 rename berhasil tapi summary kehilangan detail per-OLT).
# Diambil dari env (drop-in systemd menyetel AUTO_NAMING_REPORT_DIR ke
# /var/lib/jogomon/snapshots); default-nya dir bersama yang sama.
_AUTO_NAMING_REPORT_DIR = os.environ.get(
    "AUTO_NAMING_REPORT_DIR", "/var/lib/jogomon/snapshots"
)

_auto_stop = asyncio.Event()





async def run_auto_naming_loop() -> None:
    """Loop penamaan otomatis per tenant aktif.

    Konfigurasi (enabled/interval/max/last_run) dibaca per tenant dari
    DB tiap 60 detik. Tenant bawaan: perilaku persis seperti sebelumnya
    (snapshot PPPoE filesystem Joglonet). Tenant SaaS lain: belum ada
    sumber snapshot PPPoE per tenant, jadi siklus di-skip aman dengan
    log jelas — bukan error, bukan memakai snapshot Joglonet.
    """
    logger.info("Auto-naming loop dimulai (cek konfigurasi tiap 60 dtk)")
    was_enabled: dict[uuid.UUID, bool] = {}
    while not _auto_stop.is_set():
        try:
            tenant_ids = await list_job_tenant_ids()
        except Exception:  # noqa: BLE001 — DB belum siap, coba lagi 60 dtk
            logger.exception("Auto-naming: gagal daftar tenant")
            tenant_ids = []
        for tenant_id in tenant_ids:
            cfg: dict | None = None
            try:
                with tenant_context(tenant_id):
                    async with async_session() as db:
                        cfg = await get_effective_config(db, tenant_id)
            except Exception:  # noqa: BLE001
                logger.exception(
                    "Auto-naming: gagal membaca konfigurasi tenant %s", tenant_id
                )
            if cfg is None:
                continue
            if not cfg["enabled"]:
                if was_enabled.get(tenant_id) is not False:
                    logger.info(
                        "Auto-naming tenant %s NONAKTIF — loop idle", tenant_id
                    )
                was_enabled[tenant_id] = False
                continue
            if was_enabled.get(tenant_id) is not True:
                logger.info(
                    "Auto-naming tenant %s AKTIF (interval %d mnt, maks %d/OLT)",
                    tenant_id, cfg["interval_minutes"], cfg["max_per_olt"],
                )
            was_enabled[tenant_id] = True
            if not _auto_naming_due(cfg):
                continue
            if tenant_id != DEFAULT_TENANT_ID:
                logger.info(
                    "Auto-naming tenant %s di-skip: belum ada snapshot "
                    "PPPoE per tenant (sumber nama belum tersedia)",
                    tenant_id,
                )
                # Tandai last_run supaya tidak log tiap 60 detik.
                try:
                    with tenant_context(tenant_id):
                        async with async_session() as db:
                            row = await get_or_create_config(db, tenant_id)
                            row.last_run_at = datetime.now(timezone.utc)
                            row.last_run_summary = {
                                "skipped": "no-pppoe-snapshot",
                                "tenant_id": str(tenant_id),
                            }
                            await db.commit()
                except Exception:  # noqa: BLE001
                    logger.exception("Auto-naming: gagal tandai skip tenant")
                continue
            await _run_auto_naming_subprocess(cfg, tenant_id)
        try:
            await asyncio.wait_for(
                _auto_stop.wait(), timeout=_AUTO_NAMING_CHECK_SECONDS
            )
        except asyncio.TimeoutError:
            pass
    logger.info("Auto-naming loop berhenti")

async def stop_auto_naming() -> None:
    _auto_stop.set()


# --------------------------------------------------------------------------
# Watchlist "Sinyal Melemah" (prediksi tren Rx)
# --------------------------------------------------------------------------
# Loop terpisah dari polling, seperti auto-naming: satu siklus (rollup +
# trend + Telegram) jalan sebagai SUBPROCESS (python -m
# app.services.rx_prediction --live) supaya polling ~2,5 menit tidak pernah
# menunggu job ini. Interval 6 jam; cek jatuh tempo tiap 60 dtk.
#
# Last-run disimpan di file state JSON di report dir
# (/var/lib/jogomon/snapshots/rx-prediction-state.json) — tahan restart
# backend, dan tetap benar saat watchlist KOSONG (tidak ada baris
# onu_rx_prediction yang max(computed_at)-nya bisa dibaca sebagai penanda).
# Kalau file state hilang/rusak, loop jalan sekali lagi — aman, karena
# job-nya idempotent (rollup ON CONFLICT DO NOTHING, upsert prediksi).
_PREDICTION_CHECK_SECONDS = 60.0
_PREDICTION_INTERVAL_SECONDS = 6 * 3600
_PREDICTION_SUBPROCESS_TIMEOUT = 600.0
_PREDICTION_STATE_FILE = os.path.join(
    _AUTO_NAMING_REPORT_DIR, "rx-prediction-state.json"
)

_prediction_stop = asyncio.Event()




def _prediction_due(state_file: str = _PREDICTION_STATE_FILE) -> bool:
    """Siklus jatuh tempo kalau belum pernah jalan, atau >= 6 jam sejak
    last_run_at di file state (tahan restart)."""
    try:
        with open(state_file) as f:
            state = json.load(f)
        last = state.get("last_run_at")
        if not last:
            return True
        last_dt = datetime.fromisoformat(last)
        if last_dt.tzinfo is None:
            last_dt = last_dt.replace(tzinfo=timezone.utc)
        elapsed = (datetime.now(timezone.utc) - last_dt).total_seconds()
        return elapsed >= _PREDICTION_INTERVAL_SECONDS
    except (FileNotFoundError, ValueError, OSError):
        return True


def _prediction_mark_run(returncode: int | None, error: str | None, state_file: str = _PREDICTION_STATE_FILE) -> None:
    """Tulis last_run_at ke file state — backoff satu interval penuh bahkan
    kalau siklus gagal, supaya tidak retry membabi buta."""
    try:
        os.makedirs(_AUTO_NAMING_REPORT_DIR, exist_ok=True)
        with open(state_file, "w") as f:
            json.dump(
                {
                    "last_run_at": datetime.now(timezone.utc).isoformat(),
                    "returncode": returncode,
                    "error": error,
                },
                f,
            )
    except OSError:
        logger.exception("Sinyal Melemah: gagal menulis file state")



async def run_prediction_loop() -> None:
    """Loop watchlist Sinyal Melemah per tenant aktif (interval 6 jam)."""
    logger.info("Loop Sinyal Melemah dimulai (interval 6 jam, cek tiap 60 dtk)")
    while not _prediction_stop.is_set():
        try:
            for tenant_id in await list_job_tenant_ids():
                state_file = _state_path(_PREDICTION_STATE_FILE, tenant_id)
                if _prediction_due(state_file):
                    await _run_prediction_subprocess(tenant_id)
        except Exception:  # noqa: BLE001 — loop tidak boleh mati
            logger.exception("Sinyal Melemah: error di loop")
        try:
            await asyncio.wait_for(
                _prediction_stop.wait(), timeout=_PREDICTION_CHECK_SECONDS
            )
        except asyncio.TimeoutError:
            pass
    logger.info("Loop Sinyal Melemah berhenti")

async def stop_prediction() -> None:
    _prediction_stop.set()


async def _run_prediction_subprocess(tenant_id: uuid.UUID = DEFAULT_TENANT_ID) -> dict:
    """Jalankan satu siklus live lewat subprocess. Tidak pernah raise."""
    cmd = [
        sys.executable,
        "-m",
        "app.services.rx_prediction",
        "--live",
        "--tenant-id", str(tenant_id),
    ]
    started = datetime.now(timezone.utc)
    logger.info("Sinyal Melemah: siklus live dimulai (subprocess, timeout 600 dtk)")
    summary: dict = {
        "started_at": started.isoformat(),
        "error": None,
    }
    returncode: int | None = None
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=_BACKEND_DIR,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(
                proc.communicate(), timeout=_PREDICTION_SUBPROCESS_TIMEOUT
            )
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            summary["error"] = "subprocess melewati 600 dtk, dibatalkan"
            logger.error("Sinyal Melemah: %s", summary["error"])
            stdout, stderr = b"", b""
        returncode = proc.returncode
        out_tail = (stdout or b"").decode(errors="replace")[-2000:]
        err_tail = (stderr or b"").decode(errors="replace")[-2000:]
        if out_tail:
            logger.info("Sinyal Melemah: output subprocess:\n%s", out_tail)
        if err_tail:
            logger.warning("Sinyal Melemah: stderr subprocess:\n%s", err_tail)
        if returncode not in (0, None) and not summary.get("error"):
            summary["error"] = "subprocess exit code %s" % returncode
    except Exception as e:  # noqa: BLE001 — kegagalan spawn tidak membunuh loop
        summary["error"] = "%s: %s" % (type(e).__name__, e)
        logger.exception("Sinyal Melemah: gagal menjalankan subprocess")
    summary["finished_at"] = datetime.now(timezone.utc).isoformat()
    summary["returncode"] = returncode
    _prediction_mark_run(returncode, summary.get("error"), _state_path(_PREDICTION_STATE_FILE, tenant_id))
    logger.info(
        "Sinyal Melemah: siklus selesai (error=%s)", summary.get("error")
    )
    return summary


# --- Pruning ONU otomatis (disisipkan sebelum `def _auto_naming_due` di
# app/collector/scheduler.py; mengikuti pola run_prediction_loop) -----------
# Loop terpisah dari polling. Satu siklus pruning fetch snapshot live semua
# OLT (~2-3 mnt) dan TIDAK BOLEH dijalankan di event loop utama — dijalankan
# sebagai SUBPROCESS (python -m app.services.onu_pruning --live) dengan
# timeout 1800 dtk. Parent hanya menunggu proses selesai (non-blocking).
# Default DRY-RUN saja (ONU_PRUNE_AUTO_APPLY=false); DELETE terjadwal hanya
# aktif setelah user menyetujui apply pertama dan flag itu dinyalakan.
_PRUNING_CHECK_SECONDS = 60.0
_PRUNING_SUBPROCESS_TIMEOUT = 1800.0
_PRUNING_STATE_FILE = os.path.join(
    _AUTO_NAMING_REPORT_DIR, "onu-pruning-state.json"
)

_pruning_stop = asyncio.Event()




def _pruning_interval_seconds() -> float:
    try:
        return float(os.environ.get(
            "ONU_PRUNE_INTERVAL_HOURS",
            getattr(settings, "onu_prune_interval_hours", 6.0),
        )) * 3600
    except (TypeError, ValueError):
        return 6 * 3600


def _pruning_due(state_file: str = _PRUNING_STATE_FILE) -> bool:
    """Siklus jatuh tempo kalau belum pernah jalan, atau >= interval sejak
    last_run_at di file state (tahan restart)."""
    try:
        with open(state_file) as f:
            state = json.load(f)
        last = state.get("last_run_at")
        if not last:
            return True
        last_dt = datetime.fromisoformat(last)
        if last_dt.tzinfo is None:
            last_dt = last_dt.replace(tzinfo=timezone.utc)
        elapsed = (datetime.now(timezone.utc) - last_dt).total_seconds()
        return elapsed >= _pruning_interval_seconds()
    except (FileNotFoundError, ValueError, OSError):
        return True


def _pruning_mark_run(returncode: int | None, error: str | None, state_file: str = _PRUNING_STATE_FILE) -> None:
    """Tulis last_run_at ke file state — backoff satu interval penuh bahkan
    kalau siklus gagal, supaya tidak retry membabi buta."""
    try:
        os.makedirs(_AUTO_NAMING_REPORT_DIR, exist_ok=True)
        with open(state_file, "w") as f:
            json.dump(
                {
                    "last_run_at": datetime.now(timezone.utc).isoformat(),
                    "returncode": returncode,
                    "error": error,
                },
                f,
            )
    except OSError:
        logger.exception("Pruning ONU: gagal menulis file state")


async def _auto_apply_enabled(key: str, tenant_id: uuid.UUID = DEFAULT_TENANT_ID) -> bool:
    """Baca satu toggle auto-apply dari DB (sumber kebenaran tunggal).

    Dipanggil tiap siklus sebelum subprocess dijalankan — jadi perubahan
    toggle di Settings langsung berlaku di siklus berikutnya tanpa restart.
    Fail-closed: bila DB tidak bisa dibaca (belum termigrasi / DB down),
    kembalikan False (dry-run), jangan pernah apply.
    """
    try:
        with tenant_context(tenant_id):
            async with async_session() as db:
                return await _get_db_auto_apply(db, key, tenant_id)
    except Exception:  # noqa: BLE001 — fail-closed ke dry-run
        logger.warning(
            "Auto-apply: gagal membaca toggle %r dari DB -> dry-run", key,
            exc_info=True,
        )
        return False



async def run_pruning_loop() -> None:
    """Loop pruning ONU per tenant aktif; auto-apply dibaca per tenant."""
    logger.info(
        "Loop pruning ONU dimulai (interval %.1f jam, cek tiap 60 dtk)",
        _pruning_interval_seconds() / 3600,
    )
    while not _pruning_stop.is_set():
        try:
            for tenant_id in await list_job_tenant_ids():
                state_file = _state_path(_PRUNING_STATE_FILE, tenant_id)
                if _pruning_due(state_file):
                    await _run_pruning_subprocess(tenant_id)
        except Exception:  # noqa: BLE001 — loop tidak boleh mati
            logger.exception("Pruning ONU: error di loop")
        try:
            await asyncio.wait_for(
                _pruning_stop.wait(), timeout=_PRUNING_CHECK_SECONDS
            )
        except asyncio.TimeoutError:
            pass
    logger.info("Loop pruning ONU berhenti")

async def stop_pruning() -> None:
    _pruning_stop.set()


async def _run_pruning_subprocess(tenant_id: uuid.UUID = DEFAULT_TENANT_ID) -> dict:
    """Jalankan satu siklus pruning lewat subprocess. Tidak pernah raise.

    Keputusan apply dibaca dari DB tiap siklus (Settings -> Otomatisasi),
    bukan env var — env var hanya seed awal saat baris DB pertama dibuat.
    """
    auto_apply = await _auto_apply_enabled(_AUTO_APPLY_PRUNING, tenant_id)
    cmd = [
        sys.executable,
        "-m",
        "app.services.onu_pruning",
        "--live",
        "--mode",
        "scheduled",
        "--tenant-id", str(tenant_id),
    ]
    if auto_apply:
        cmd.append("--apply")
    started = datetime.now(timezone.utc)
    logger.info(
        "Pruning ONU: siklus dimulai (subprocess, timeout 1800 dtk, "
        "apply=%s)", auto_apply,
    )
    summary: dict = {"started_at": started.isoformat(), "error": None}
    returncode: int | None = None
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=_BACKEND_DIR,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(
                proc.communicate(), timeout=_PRUNING_SUBPROCESS_TIMEOUT
            )
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            summary["error"] = "subprocess melewati 1800 dtk, dibatalkan"
            logger.error("Pruning ONU: %s", summary["error"])
            stdout, stderr = b"", b""
        returncode = proc.returncode
        out_tail = (stdout or b"").decode(errors="replace")[-2000:]
        err_tail = (stderr or b"").decode(errors="replace")[-2000:]
        if out_tail:
            logger.info("Pruning ONU: output subprocess:\n%s", out_tail)
        if err_tail:
            logger.warning("Pruning ONU: stderr subprocess:\n%s", err_tail)
        if returncode not in (0, None) and not summary.get("error"):
            summary["error"] = "subprocess exit code %s" % returncode
    except Exception as e:  # noqa: BLE001 — kegagalan spawn tidak membunuh loop
        summary["error"] = "%s: %s" % (type(e).__name__, e)
        logger.exception("Pruning ONU: gagal menjalankan subprocess")
    summary["finished_at"] = datetime.now(timezone.utc).isoformat()
    summary["returncode"] = returncode
    _pruning_mark_run(returncode, summary.get("error"), _state_path(_PRUNING_STATE_FILE, tenant_id))
    logger.info("Pruning ONU: siklus selesai (error=%s)", summary.get("error"))
    return summary



def _auto_naming_due(cfg: dict) -> bool:
    """Siklus jatuh tempo kalau belum pernah jalan, atau interval sudah lewat
    sejak last_run_at (DB — tahan restart)."""
    last = cfg.get("last_run_at")
    if last is None:
        return True
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    elapsed = (datetime.now(timezone.utc) - last).total_seconds()
    return elapsed >= cfg["interval_minutes"] * 60


# --- Rekonsiliasi nama ONU dari web perangkat (disisipkan sesudah blok
# pruning di app/collector/scheduler.py; mengikuti pola run_pruning_loop) ---
# Loop terpisah dari polling. Satu siklus fetch base-info per ONU semua
# OLT HSGQ (~2,5 menit untuk ~2.648 ONU) dan TIDAK BOLEH dijalankan di
# event loop utama — dijalankan sebagai SUBPROCESS (python -m
# app.services.onu_name_reconciliation --live) dengan timeout 1800 dtk.
# Parent hanya menunggu proses selesai (non-blocking).
# Default DRY-RUN saja (ONU_NAME_RECON_AUTO_APPLY=false); UPDATE terjadwal
# hanya aktif setelah user menyetujui apply pertama dan flag itu
# dinyalakan.
_NAME_RECON_CHECK_SECONDS = 60.0
_NAME_RECON_SUBPROCESS_TIMEOUT = 1800.0
_NAME_RECON_STATE_FILE = os.path.join(
    _AUTO_NAMING_REPORT_DIR, "onu-name-recon-state.json"
)

_name_recon_stop = asyncio.Event()




def _name_recon_interval_seconds() -> float:
    try:
        return float(os.environ.get(
            "ONU_NAME_RECON_INTERVAL_HOURS",
            getattr(settings, "onu_name_recon_interval_hours", 6.0),
        )) * 3600
    except (TypeError, ValueError):
        return 6 * 3600


def _name_recon_due(state_file: str = _NAME_RECON_STATE_FILE) -> bool:
    """Siklus jatuh tempo kalau belum pernah jalan, atau >= interval sejak
    last_run_at di file state (tahan restart)."""
    try:
        with open(state_file) as f:
            state = json.load(f)
        last = state.get("last_run_at")
        if not last:
            return True
        last_dt = datetime.fromisoformat(last)
        if last_dt.tzinfo is None:
            last_dt = last_dt.replace(tzinfo=timezone.utc)
        elapsed = (datetime.now(timezone.utc) - last_dt).total_seconds()
        return elapsed >= _name_recon_interval_seconds()
    except (FileNotFoundError, ValueError, OSError):
        return True


def _name_recon_mark_run(returncode: int | None, error: str | None, state_file: str = _NAME_RECON_STATE_FILE) -> None:
    """Tulis last_run_at ke file state — backoff satu interval penuh bahkan
    kalau siklus gagal, supaya tidak retry membabi buta."""
    try:
        os.makedirs(_AUTO_NAMING_REPORT_DIR, exist_ok=True)
        with open(state_file, "w") as f:
            json.dump(
                {
                    "last_run_at": datetime.now(timezone.utc).isoformat(),
                    "returncode": returncode,
                    "error": error,
                },
                f,
            )
    except OSError:
        logger.exception("Rekonsiliasi nama: gagal menulis file state")



async def run_name_recon_loop() -> None:
    """Loop rekonsiliasi nama per tenant aktif; auto-apply per tenant."""
    logger.info(
        "Loop rekonsiliasi nama dimulai (interval %.1f jam, cek tiap 60 dtk)",
        _name_recon_interval_seconds() / 3600,
    )
    while not _name_recon_stop.is_set():
        try:
            for tenant_id in await list_job_tenant_ids():
                state_file = _state_path(_NAME_RECON_STATE_FILE, tenant_id)
                if _name_recon_due(state_file):
                    await _run_name_recon_subprocess(tenant_id)
        except Exception:  # noqa: BLE001 — loop tidak boleh mati
            logger.exception("Rekonsiliasi nama: error di loop")
        try:
            await asyncio.wait_for(
                _name_recon_stop.wait(), timeout=_NAME_RECON_CHECK_SECONDS
            )
        except asyncio.TimeoutError:
            pass
    logger.info("Loop rekonsiliasi nama berhenti")

async def stop_name_recon() -> None:
    _name_recon_stop.set()


async def _run_name_recon_subprocess(tenant_id: uuid.UUID = DEFAULT_TENANT_ID) -> dict:
    """Jalankan satu siklus rekonsiliasi nama lewat subprocess. Tidak pernah raise.

    Keputusan apply dibaca dari DB tiap siklus (Settings -> Otomatisasi),
    bukan env var — env var hanya seed awal saat baris DB pertama dibuat.
    """
    auto_apply = await _auto_apply_enabled(_AUTO_APPLY_NAME_RECON, tenant_id)
    cmd = [
        sys.executable,
        "-m",
        "app.services.onu_name_reconciliation",
        "--live",
        "--mode",
        "scheduled",
        "--tenant-id", str(tenant_id),
    ]
    if auto_apply:
        cmd.append("--apply")
    started = datetime.now(timezone.utc)
    logger.info(
        "Rekonsiliasi nama: siklus dimulai (subprocess, timeout 1800 dtk, "
        "apply=%s)", auto_apply,
    )
    summary: dict = {"started_at": started.isoformat(), "error": None}
    returncode: int | None = None
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=_BACKEND_DIR,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(
                proc.communicate(), timeout=_NAME_RECON_SUBPROCESS_TIMEOUT
            )
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            summary["error"] = "subprocess melewati 1800 dtk, dibatalkan"
            logger.error("Rekonsiliasi nama: %s", summary["error"])
            stdout, stderr = b"", b""
        returncode = proc.returncode
        out_tail = (stdout or b"").decode(errors="replace")[-2000:]
        err_tail = (stderr or b"").decode(errors="replace")[-2000:]
        if out_tail:
            logger.info("Rekonsiliasi nama: output subprocess:\n%s", out_tail)
        if err_tail:
            logger.warning("Rekonsiliasi nama: stderr subprocess:\n%s", err_tail)
        if returncode not in (0, None) and not summary.get("error"):
            summary["error"] = "subprocess exit code %s" % returncode
    except Exception as exc:  # noqa: BLE001
        summary["error"] = f"{type(exc).__name__}: {exc}"
        logger.exception("Rekonsiliasi nama: gagal menjalankan subprocess")
    _name_recon_mark_run(returncode, summary.get("error"), _state_path(_NAME_RECON_STATE_FILE, tenant_id))
    return summary

async def _run_auto_naming_subprocess(cfg: dict, tenant_id: uuid.UUID = DEFAULT_TENANT_ID) -> dict:
    """Jalankan satu siklus live lewat subprocess. Tidak pernah raise —
    selalu mengembalikan ringkasan (atau error) dan menyimpannya ke DB."""
    # Defensif: pastikan dir report ada sebelum subprocess menulis ke sana.
    os.makedirs(_AUTO_NAMING_REPORT_DIR, exist_ok=True)
    report_path = os.path.join(
        _AUTO_NAMING_REPORT_DIR,
        "auto-naming-live-%s.json"
        % time.strftime("%Y%m%d-%H%M%S", time.localtime()),
    )
    cmd = [
        sys.executable,
        "-m",
        "app.services.auto_naming",
        "--live",
        "--report",
        report_path,
        "--tenant-id", str(tenant_id),
    ]
    env = dict(os.environ)
    env["AUTO_NAMING_ENABLED"] = "true"
    env["AUTO_NAMING_INTERVAL_MINUTES"] = str(cfg["interval_minutes"])
    env["AUTO_NAMING_MAX_PER_OLT"] = str(cfg["max_per_olt"])
    started = datetime.now(timezone.utc)
    logger.info("Auto-naming: siklus live dimulai (subprocess, timeout 1800 dtk)")
    summary: dict = {
        "started_at": started.isoformat(),
        "dry_run": False,
        "error": None,
    }
    returncode: int | None = None
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=_BACKEND_DIR,
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(
                proc.communicate(), timeout=_AUTO_NAMING_SUBPROCESS_TIMEOUT
            )
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            summary["error"] = "subprocess melewati 1800 dtk, dibatalkan"
            logger.error("Auto-naming: %s", summary["error"])
            stdout, stderr = b"", b""
        returncode = proc.returncode
        out_tail = (stdout or b"").decode(errors="replace")[-2000:]
        err_tail = (stderr or b"").decode(errors="replace")[-2000:]
        if out_tail:
            logger.info("Auto-naming: output subprocess:\n%s", out_tail)
        if err_tail:
            logger.warning("Auto-naming: stderr subprocess:\n%s", err_tail)
        if returncode not in (0, None) and not summary.get("error"):
            summary["error"] = "subprocess exit code %s" % returncode
    except Exception as e:  # noqa: BLE001 — kegagalan spawn tidak membunuh loop
        summary["error"] = "%s: %s" % (type(e).__name__, e)
        logger.exception("Auto-naming: gagal menjalankan subprocess")
    # Baca report JSON (ditulis main() kalau berhasil) lalu simpan ke DB.
    try:
        with open(report_path) as f:
            report = json.load(f)
        if isinstance(report, dict):
            report.setdefault("error", summary.get("error"))
            summary = report
    except FileNotFoundError:
        logger.warning("Auto-naming: report %s tidak ditemukan", report_path)
        summary["error"] = summary.get("error") or "report tidak ditemukan"
    except Exception as e:  # noqa: BLE001
        logger.warning("Auto-naming: report rusak: %s", e)
        summary["error"] = "report rusak: %s" % e
    summary["finished_at"] = datetime.now(timezone.utc).isoformat()
    summary["returncode"] = returncode
    # Persist ke DB (last_run_at + summary) — backoff satu interval penuh
    # bahkan kalau siklus gagal, supaya tidak retry membabi buta.
    try:
        with tenant_context(tenant_id):
            async with async_session() as db:
                row = await get_or_create_config(db, tenant_id)
                row.last_run_at = datetime.now(timezone.utc)
                row.last_run_summary = summary
                await db.commit()
    except Exception:  # noqa: BLE001
        logger.exception("Auto-naming: gagal menyimpan hasil siklus ke DB")
    renamed = 0
    try:
        totals = summary.get("totals") or {}
        renamed = int(totals.get("renamed", 0) or 0)
    except Exception:  # noqa: BLE001
        pass
    logger.info(
        "Auto-naming: siklus selesai (renamed=%d, error=%s)",
        renamed,
        summary.get("error"),
    )
    return summary



async def _cycle_interval() -> int:
    """Interval siklus global = terkecil dari polling_intervals tenant
    aktif (satu tenant: persis nilai tenant itu, seperti sebelumnya)."""
    try:
        tenant_ids = await list_job_tenant_ids()
        values: list[int] = []
        for tenant_id in tenant_ids:
            with tenant_context(tenant_id):
                async with async_session() as db:
                    row = (
                        await db.execute(
                            select(PollingInterval)
                            .where(PollingInterval.tenant_id == tenant_id)
                            .limit(1)
                        )
                    ).scalar_one_or_none()
                    if row and row.olt_status:
                        values.append(int(row.olt_status))
        return min(values) if values else _DEFAULT_CYCLE_SECONDS
    except Exception:  # noqa: BLE001 — DB belum siap, pakai default
        return _DEFAULT_CYCLE_SECONDS


async def _run_cycle() -> None:
    """Satu siklus polling semua tenant aktif, antrean adil antar tenant.

    OLT dikelompokkan per tenant lalu di-interleave round-robin supaya
    tenant besar tidak memonopoli slot concurrency global; batas per
    tenant = concurrency global dibagi jumlah tenant (satu tenant =
    batas lama persis). Context tenant dipasang di worker selama OLT
    tenant itu diproses (RLS + default tenant_id + thresholds/telegram
    per tenant). Error satu tenant/OLT tidak menghentikan yang lain.
    """
    tenant_ids = await list_job_tenant_ids()
    if not tenant_ids:
        return
    per_tenant: dict[uuid.UUID, list[uuid.UUID]] = {}
    for tenant_id in tenant_ids:
        with tenant_context(tenant_id):
            async with async_session() as db:
                ids = [
                    r
                    for (r,) in (
                        await db.execute(
                            select(OLT.id).where(OLT.tenant_id == tenant_id)
                        )
                    ).all()
                ]
        if ids:
            per_tenant[tenant_id] = ids
    if not per_tenant:
        return

    # Round-robin antar tenant, urutan dalam tenant dipertahankan.
    queue: list[tuple[uuid.UUID, uuid.UUID]] = []
    buckets = {tid: list(ids) for tid, ids in per_tenant.items()}
    while buckets:
        for tid in list(buckets):
            queue.append((tid, buckets[tid].pop(0)))
            if not buckets[tid]:
                del buckets[tid]

    global_concurrency = max(1, settings.polling_concurrency)
    semaphore = asyncio.Semaphore(global_concurrency)
    per_tenant_cap = max(1, global_concurrency // len(per_tenant))
    tenant_semaphores = {
        tid: asyncio.Semaphore(per_tenant_cap) for tid in per_tenant
    }

    async def worker(tenant_id: uuid.UUID, olt_id: uuid.UUID) -> None:
        async with tenant_semaphores[tenant_id]:
            async with semaphore:
                with tenant_context(tenant_id):
                    try:
                        await asyncio.wait_for(
                            poll_olt(olt_id, tenant_id),
                            timeout=_WORKER_TIMEOUT_SECONDS,
                        )
                    except asyncio.TimeoutError:
                        logger.error(
                            "Poll OLT %s timeout setelah %ds — dilewati siklus ini",
                            olt_id, _WORKER_TIMEOUT_SECONDS,
                        )
                    except Exception:  # noqa: BLE001 — isolasi error per OLT
                        logger.exception("Poll OLT %s gagal tak terduga", olt_id)

    try:
        await asyncio.wait_for(
            asyncio.gather(*(worker(tid, oid) for tid, oid in queue)),
            timeout=_CYCLE_TIMEOUT_SECONDS,
        )
    except asyncio.TimeoutError:
        logger.error(
            "Siklus polling timeout setelah %ds — worker tersisa dibatalkan",
            _CYCLE_TIMEOUT_SECONDS,
        )

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _ordered_collectors(olt: OLT) -> list[Collector]:
    """Semua collector aktif, urut preferensi: SSH -> Telnet -> Web -> SNMP.

    SNMP selalu terakhir karena hanya suplemen trafik (lihat poll_olt).
    HSGQ mengembalikan [SSH, Telnet, SNMP]; C-Data mengembalikan [Web];
    HIOSO mengembalikan [Web]; VSOL mengembalikan [Web]. Web disisipkan
    sebelum SNMP supaya OLT web+SNMP tetap dapat suplemen. Pemilihan
    kolektor web berdasarkan vendor supaya OLT HIOSO/VSOL tidak mendapat
    kolektor C-Data (API web-nya berbeda) dan sebaliknya. URUTAN PENTING:
    HIOSO dan VSOL dicek SEBELUM C-Data — C-Data adalah catch-all untuk
    web OLT lain, jadi kalau VSOL dicek setelah C-Data, web VSOL tidak
    pernah terpanggil.
    """
    cols = build_hsgq_collectors(olt)
    web = (
        build_hioso_collectors(olt)
        or build_vsol_collectors(olt)
        or build_cdata_collectors(olt)
    )
    if not web:
        return cols
    snmp_idx = next(
        (i for i, c in enumerate(cols) if c.protocol is PollingProtocol.SNMP), None
    )
    if snmp_idx is None:
        return cols + web
    return cols[:snmp_idx] + web + cols[snmp_idx:]


def _merge_onu_traffic(snapshot: OLTSnapshot, snap: OLTSnapshot) -> None:
    """Tempel rate trafik per-ONU (SNMP ifTable) ke ONUData snapshot SSH.

    Join key (keduanya exact-match, TIDAK ADA prefix matching — nama ONU di
    DB terpotong 10/12 karakter oleh tabel CLI, jadi prefix rawan salah
    tempel ke pelanggan lain):
    1. MAC: o.serial_number (MAC dari tabel CLI, mis. '4c:46:d1:f1:fd:16')
       == key dict snap.onu_traffic (ifPhysAddress). Berlaku untuk 20/21
       OLT HSGQ (serial MAC-shaped; dibuktikan 43/43 di Pepe, 135/135
       unik di Gumulan).
    2. Nama persis: o.name == key snap.onu_traffic_by_name — hanya kalau
       namanya lengkap di kedua sisi (nama pendek <= 10 karakter, atau
       G02ID yang namanya utuh 28 karakter). Adapter hanya memasukkan nama
       yang unik di perangkat, jadi tidak ada tabrakan.
    ONU yang tidak ketemu di kedua join tetap None (trafiknya tidak ditulis
    — _upsert_onu tidak menimpa nilai lama dengan None).
    """
    if not (snap.onu_traffic or snap.onu_traffic_by_name):
        return
    by_mac = {k.lower(): v for k, v in snap.onu_traffic.items()}
    by_name = snap.onu_traffic_by_name
    n_mac = n_name = 0
    for pon in snapshot.pons:
        for o in pon.onus:
            rates = None
            if o.serial_number:
                rates = by_mac.get(o.serial_number.lower())
            if rates is not None:
                n_mac += 1
            elif o.name:
                rates = by_name.get(o.name)
                if rates is not None:
                    n_name += 1
            if rates is not None:
                o.traffic_in_mbps, o.traffic_out_mbps = rates
    if n_mac or n_name:
        logger.info(
            "Trafik per-ONU ditempel: %d via MAC, %d via nama", n_mac, n_name
        )


def onu_traffic_reconciles(snapshot: OLTSnapshot) -> tuple[bool, str]:
    """Rekonsiliasi trafik per-ONU vs uplink OLT (penjaga polish #24, 4 Des 2026).

    Jumlah rate per-ONU (HSGQ, SNMP ifTable) harus mendekati rate uplink OLT
    yang sama: Σ ONU.out ≈ uplink.in (download pelanggan) dan Σ ONU.in ≈
    uplink.out (upload pelanggan). Buktinya di Pepe 0,02% dan di Balongan
    1,7% saat jalur sehat. Pada 3 Des 2026 jumlah per-ONU meleset 119× dari
    uplink (Balongan: Σ ONU.in setara 22.791 GB/hari vs uplink.out 192
    GB/hari) — artefak pengukuran, bukan trafik nyata — dan angka kembung
    itu masuk akumulasi GB harian. Bila selisihnya >2× DAN >20 Mbps
    (ambang absolut mencegah false positive saat OLT sepi / uplink ~0),
    kembalikan (False, alasan): pemanggil membuang rate per-ONU siklus itu
    (fail-closed) supaya tidak pernah masuk akumulasi lagi. Snapshot ONU
    tetap tersimpan — hanya trafiknya yang dibuang. Uplink None/0 dengan
    Σ ONU >20 Mbps juga ditandai (uplink mati tapi ONU ramai = tidak mungkin).
    """
    total_in = 0.0
    total_out = 0.0
    n = 0
    for p in snapshot.pons:
        for o in p.onus:
            if o.traffic_in_mbps is not None:
                total_in += o.traffic_in_mbps
                n += 1
            if o.traffic_out_mbps is not None:
                total_out += o.traffic_out_mbps
    if n == 0:
        return True, ""
    up_in = snapshot.traffic_in_mbps or 0.0  # uplink in  = download pelanggan
    up_out = snapshot.traffic_out_mbps or 0.0  # uplink out = upload pelanggan
    # Σ ONU.out (download) vs uplink.in; Σ ONU.in (upload) vs uplink.out.
    if total_out > 2 * up_in and (total_out - up_in) > 20:
        return False, (
            f"Σ ONU.out {total_out:.1f} Mbps >> uplink.in {up_in:.1f} Mbps"
        )
    if total_in > 2 * up_out and (total_in - up_out) > 20:
        return False, (
            f"Σ ONU.in {total_in:.1f} Mbps >> uplink.out {up_out:.1f} Mbps"
        )
    return True, ""


async def poll_olt(olt_id: uuid.UUID, tenant_id: uuid.UUID | None = None) -> None:
    """Poll satu OLT: SSH -> Telnet -> Web -> SNMP, persist, evaluasi alarm, broadcast."""
    if tenant_id is not None:
        # Worker siklus sudah memasang context; pasang lagi defensif
        # untuk pemanggil langsung (tes/CLI) supaya RLS + default
        # tenant_id selalu tenant OLT ini.
        from app.database import set_tenant_context

        set_tenant_context(tenant_id)
    async with async_session() as db:
        olt = await db.get(OLT, olt_id)
        if olt is None:
            return
        tenant_id = olt.tenant_id or DEFAULT_TENANT_ID
        collectors = _ordered_collectors(olt)
        if not collectors:
            logger.warning("OLT %s (%s) tidak punya protokol aktif", olt.name, olt.ip_address)
            return

        snapshot: OLTSnapshot | None = None
        last_error: str | None = None

        for collector in collectors:
            started = time.monotonic()
            try:
                snap = await collector.collect()
                duration = time.monotonic() - started
            except CollectorError as exc:
                duration = time.monotonic() - started
                last_error = str(exc)
                logger.warning(
                    "Poll %s %s gagal: %s", collector.protocol.value, olt.name, exc
                )
                await _record_poll(
                    db, olt, collector.protocol, PollingStatus.FAILED,
                    duration=duration, error_msg=str(exc),
                )
                continue
            except Exception as exc:  # noqa: BLE001 — bug adapter ≠ crash siklus
                duration = time.monotonic() - started
                last_error = f"{type(exc).__name__}: {exc}"
                logger.exception(
                    "Poll %s %s error tak terduga", collector.protocol.value, olt.name
                )
                await _record_poll(
                    db, olt, collector.protocol, PollingStatus.FAILED,
                    duration=duration, error_msg=last_error,
                )
                continue

            # SSH EPON returns ONU/PON data but often no traffic counters.
            # Continue to SNMP as a traffic supplement instead of stopping at
            # the first reachable collector. Preserve SSH ONU data.
            if snapshot is not None and collector.protocol is PollingProtocol.SNMP:
                if snap.reachable and (snap.uplinks or snap.traffic_in_mbps or snap.traffic_out_mbps or snap.onu_traffic):
                    snap.uplinks = snap.uplinks
                    snap.pons = snapshot.pons
                    snap.protocol = collector.protocol
                    snap.firmware = snap.firmware or snapshot.firmware
                    snap.uptime = snap.uptime or snapshot.uptime
                    # Blocker 2 (4 Des 2026): SNMP TIDAK BOLEH menimpa
                    # telemetri SSH dengan None. OID CPU-load / storage
                    # SNMP tidak ada di firmware HSGQ ini (SNMP selalu
                    # mengembalikan cpu=None, mem=None), sementara SSH
                    # berhasil baca CPU ("Get the CPU usage is 25%").
                    # Tanpa baris ini, CPU SSH 6,06% tertimpa None tiap
                    # siklus dan kartu CPU/RAM di UI selalu "—".
                    # Pola yang sama seperti firmware/uptime di atas.
                    snap.cpu_usage = snap.cpu_usage if snap.cpu_usage is not None else snapshot.cpu_usage
                    snap.memory_usage = snap.memory_usage if snap.memory_usage is not None else snapshot.memory_usage
                    snap.temperature = snap.temperature if snap.temperature is not None else snapshot.temperature
                    # Tempel trafik per-ONU (SNMP ifTable, join MAC/nama)
                    # ke data ONU dari SSH.
                    _merge_onu_traffic(snapshot, snap)
                else:
                    continue
            snapshot = snap
            if not snap.reachable:
                status = PollingStatus.FAILED
                last_error = snap.error
            elif snap.is_partial:
                status = PollingStatus.PARTIAL
            else:
                status = PollingStatus.SUCCESS
            await _record_poll(
                db, olt, collector.protocol, status,
                duration=duration, error_msg=snap.error, onu_count=snap.onu_count,
            )
            if snap.reachable:
                # A reachable SSH/Telnet snapshot may still lack traffic counters.
                # Let following SNMP collector supplement uplink traffic.
                if not (
                    collector.protocol in (PollingProtocol.SSH, PollingProtocol.TELNET, PollingProtocol.WEB)
                    and olt.snmp_enabled
                    and not (snap.traffic_in_mbps or snap.traffic_out_mbps)
                ):
                    break

        if snapshot is None or not snapshot.reachable:
            # Semua protokol gagal → OLT offline + satu alarm SEV-1.
            olt.status = DeviceStatus.OFFLINE
            olt.last_error = last_error or "tidak merespons SSH/Telnet/Web maupun SNMP"
            olt.last_poll = _now()
            await db.commit()
            await broadcast_event(
                WS_OLT_STATUS,
                {"olt_id": str(olt.id), "status": DeviceStatus.OFFLINE.value, "group": olt.group},
                group=olt.group,
                tenant_id=olt.tenant_id,
            )
            await db.refresh(olt)
            await _evaluate_and_notify(db, olt)
            return

        # Reachable: persist snapshot penuh + evaluasi alarm di bawahnya.
        # Penjaga #24 (4 Des 2026): rekonsiliasi trafik per-ONU vs uplink
        # SEBELUM persist. Bila jumlah per-ONU meleset jauh dari uplink
        # (artefak pengukuran 3 Des 2026: 119×), buang rate per-ONU siklus
        # ini — jangan sampai angka kembung masuk akumulasi GB harian.
        # Snapshot ONU tetap tersimpan (hanya trafiknya yang dibuang);
        # _onu_conflict_set juga tidak menimpa rate terakhir yang masih
        # valid dengan None, jadi kartu trafik memakai nilai terakhir yang
        # sehat sampai siklus sehat berikutnya.
        ok, why = onu_traffic_reconciles(snapshot)
        if not ok:
            logger.warning(
                "Trafik per-ONU %s tidak rekonsiliasi (%s) — dibuang siklus ini",
                olt.name,
                why,
            )
            for p in snapshot.pons:
                for o in p.onus:
                    o.traffic_in_mbps = None
                    o.traffic_out_mbps = None
        traffic_rows = await _persist_snapshot(db, olt, snapshot)
        await db.commit()
        # Akumulasi GB harian per ONU — transaksi TERPISAH + try/except:
        # gagal di sini TIDAK BOLEH menggagalkan snapshot yang sudah
        # tersimpan (Postgres membatalkan seluruh transaksi saat satu
        # statement error, jadi jangan satukan dengan persist di atas).
        if traffic_rows:
            try:
                await _accumulate_onu_traffic(db, traffic_rows, olt.tenant_id or DEFAULT_TENANT_ID)
                await db.commit()
            except Exception:
                logger.exception(
                    "Akumulasi trafik harian gagal untuk %s", olt.name
                )
                await db.rollback()
        await broadcast_event(
            WS_OLT_STATUS,
            {"olt_id": str(olt.id), "status": DeviceStatus.ONLINE.value, "group": olt.group},
            group=olt.group,
            tenant_id=olt.tenant_id,
        )
        await db.refresh(olt)
        await _evaluate_and_notify(db, olt, snapshot)


def _is_degenerate_snapshot(
    snap_pon_count: int,
    snap_onu_count: int,
    known_pon_count: int,
    db_onu_total: int,
) -> bool:
    """True kalau snapshot jauh lebih kecil dari yang dikenal di DB.

    Snapshot degenerat (mis. output SSH terpotong sesaat) membuat PON/ONU
    hidup tampak hilang. Ambang 50%: di bawah itu snapshot dianggap rusak
    dan penanganan missing-PON dilewati. OLT baru (DB masih 0) tidak pernah
    dianggap degenerat.
    """
    if known_pon_count and snap_pon_count < 0.5 * known_pon_count:
        return True
    if db_onu_total and snap_onu_count < 0.5 * db_onu_total:
        return True
    return False


async def _persist_snapshot(
    db: AsyncSession, olt: OLT, snap: OLTSnapshot
) -> list[tuple[uuid.UUID, float | None, float | None]]:
    """Upsert idempotent snapshot → OLT/PON/ONU + uplink + history trafik.

    Kembalikan daftar (onu_id, rate_in_mbps, rate_out_mbps) untuk ONU yang
    punya rate di snapshot ini — dipakai _accumulate_onu_traffic untuk
    mengisi tabel harian GB. Bukan bagian dari transaksi snapshot: pemanggil
    yang menjalankan akumulasinya di transaksi terpisah.
    """
    now = _now()

    # --- Telemetry chassis ---
    # Blocker 2 (4 Des 2026): telemetri HANYA ditimpa bila snapshot punya
    # nilai — jangan hapus nilai terakhir yang masih valid dengan None.
    # Pola yang sama seperti trafik ONU di _onu_conflict_set: snapshot
    # tanpa nilai (mis. SNMP gagal baca CPU, atau vendor tanpa suhu) tidak
    # boleh mengosongkan kolom yang sudah terisi. Nilai basi tetap lebih
    # berguna daripada "—", dan last_poll menunjukkan kapan terakhir
    # diperbarui. (Kasus riil: SNMP menimpa CPU SSH 6,06% dengan None
    # tiap siklus karena OID CPU/load tidak ada di firmware HSGQ ini.)
    olt.status = DeviceStatus.ONLINE
    if snap.cpu_usage is not None:
        olt.cpu_usage = snap.cpu_usage
    if snap.memory_usage is not None:
        olt.memory_usage = snap.memory_usage
    if snap.temperature is not None:
        olt.temperature = snap.temperature
    olt.uptime = snap.uptime
    olt.firmware = snap.firmware
    olt.traffic_in_mbps = snap.traffic_in_mbps
    olt.traffic_out_mbps = snap.traffic_out_mbps
    olt.last_error = None
    olt.last_poll = now

    # --- Uplink (SFP+/QSFP) ---
    for u in snap.uplinks:
        await _upsert_uplink(db, olt.id, u, now, olt.tenant_id or DEFAULT_TENANT_ID)

    # --- Snapshot trafik per OLT (time-series) ---
    db.add(
        TrafficHistory(
            tenant_id=olt.tenant_id or DEFAULT_TENANT_ID,
            olt_id=olt.id,
            traffic_in_mbps=snap.traffic_in_mbps,
            traffic_out_mbps=snap.traffic_out_mbps,
        )
    )

    # --- PON → ONU. Snapshot partial (SNMP chassis-only) tidak menyentuh PON. ---
    if not snap.pons:
        return []

    traffic_rows: list[tuple[uuid.UUID, float | None, float | None]] = []
    thresholds = await get_thresholds(db)
    seen_pon_ids: set[uuid.UUID] = set()
    for p in snap.pons:
        pon_id = await _upsert_pon(db, olt.id, p, thresholds, now, olt.tenant_id or DEFAULT_TENANT_ID)
        seen_pon_ids.add(pon_id)
        for o in p.onus:
            onu_id = await _upsert_onu(db, pon_id, o, now, olt.tenant_id or DEFAULT_TENANT_ID)
            if o.traffic_in_mbps is not None or o.traffic_out_mbps is not None:
                traffic_rows.append((onu_id, o.traffic_in_mbps, o.traffic_out_mbps))
        # NOTE: dulu ada prune ONU-di-dalam-PON di sini, DICABUT 24 Nov 2026.
        # DELETE ONU men-cascade ke onu_optical_history (48 jt baris / 9,1 GB)
        # dan sekali jalan 9+ menit, bikin satu siklus polling macet total.
        # Baris basi di PON hidup sekarang residu yang tidak berbahaya (tidak
        # ada hitungan yang baca tabel ONU lagi) — pruning-nya pindah ke
        # background job, jangan pernah di dalam siklus polling.

    # PON yang tidak muncul lagi di hasil poll = port mati/hilang.
    # Dulu baris ONU-nya ikut dihapus — DICABUT 26 Nov 2026. Penghapusan
    # itu men-cascade ke onu_optical_history (~47 jt baris) dan alarms:
    # snapshot degenerat sesaat (Gumulan 10:53 26 Nov 2026: 1 ONU dari
    # normal 145) memicu DELETE 29+ menit yang membekukan seluruh loop
    # polling, dan snapshot degenerat Ngawen pasca-restart menghapus 34 ONU
    # PON3 + history + alarm mereka secara permanen. Siklus polling TIDAK
    # BOLEH menghapus data lagi — baris basi jadi residu yang tidak
    # berbahaya (tidak ada hitungan yang baca tabel ONU), pruning-nya
    # pindah ke background job. Yang tersisa di jalur ini hanya penolaan
    # counter PON, yang pulih sendiri lewat upsert di siklus berikut.
    # Snapshot chassis-only (snap.pons kosong) return lebih awal di atas.
    missing_pon_ids = (
        await db.execute(
            select(PON.id).where(
                PON.olt_id == olt.id,
                PON.tenant_id == (olt.tenant_id or DEFAULT_TENANT_ID),
                PON.id.notin_(seen_pon_ids),
            )
        )
    ).scalars().all()
    if missing_pon_ids:
        snap_onu_count = sum(len(p.onus) for p in snap.pons)
        known_pon_count = (
            await db.execute(
                select(func.count()).select_from(PON).where(
                    PON.olt_id == olt.id,
                    PON.tenant_id == (olt.tenant_id or DEFAULT_TENANT_ID),
                )
            )
        ).scalar_one()
        db_onu_total = (
            await db.execute(
                select(func.count())
                .select_from(ONU)
                .join(PON, ONU.pon_id == PON.id)
                .where(
                    PON.olt_id == olt.id,
                    ONU.tenant_id == (olt.tenant_id or DEFAULT_TENANT_ID),
                )
            )
        ).scalar_one()
        if _is_degenerate_snapshot(
            len(snap.pons), snap_onu_count, known_pon_count, db_onu_total
        ):
            # Snapshot jauh lebih kecil dari DB = data poll sesaat yang
            # rusak, bukan PON yang benar-benar hilang. Lewati seluruh blok
            # (counter pun dibiarkan) supaya snapshot sehat berikutnya yang
            # menentukan.
            logger.warning(
                "OLT %s: snapshot degenerat (PON %d/%d, ONU %d/%d) — "
                "lewati prune missing-PON",
                olt.name, len(snap.pons), known_pon_count,
                snap_onu_count, db_onu_total,
            )
        else:
            await db.execute(
                update(PON)
                .where(
                    PON.id.in_(missing_pon_ids),
                    PON.tenant_id == (olt.tenant_id or DEFAULT_TENANT_ID),
                )
                .values(
                    status=PortStatus.OFFLINE.value,
                    total_onu=0,
                    online_onu=0,
                    offline_onu=0,
                    low_rx_onu=0,
                )
            )

    return traffic_rows


async def _accumulate_onu_traffic(
    db: AsyncSession,
    rows: list[tuple[uuid.UUID, float | None, float | None]],
    tenant_id: uuid.UUID = DEFAULT_TENANT_ID,
) -> None:
    """Bulk upsert akumulasi GB harian per ONU (tabel onu_traffic_daily).

    SATU statement per OLT per siklus (bukan per ONU — 3.400 ONU akan
    jadi 3.400 statement). bytes += rate x dt, dt = selang (detik) sejak
    last_sample_at; dt di luar 1..600 detik menyumbang 0 (jeda polling /
    restart bukan trafik). Sampel pertama suatu hari menyumbang 0 byte
    (belum ada selang). rate NULL satu arah di-COALESCE ke 0 supaya tidak
    meracuni bytes dengan NULL. 1 Mbps = 125.000 byte/detik.

    day = tanggal WIB. bytes_in = upload pelanggan (ONU -> OLT),
    bytes_out = download pelanggan (OLT -> ONU).
    """
    now = _now()
    day = now.astimezone(WIB).date()
    stmt = pg_insert(OnuTrafficDaily).values(
        [
            {
                "tenant_id": tenant_id,
                "onu_id": onu_id,
                "day": day,
                "bytes_in": 0,
                "bytes_out": 0,
                "samples": 1,
                "first_sample_at": now,
                "last_sample_at": now,
                "rate_in_mbps": rate_in,
                "rate_out_mbps": rate_out,
            }
            for onu_id, rate_in, rate_out in rows
        ]
    )
    excluded = stmt.excluded
    dt = func.extract("epoch", excluded.last_sample_at - OnuTrafficDaily.last_sample_at)
    in_range = and_(dt >= 1, dt <= 600)
    # rate (Mbps) x dt (detik) x 125.000 = byte. Dibulatkan ke byte terdekat.
    add_in = func.round(
        case(
            (in_range, func.coalesce(excluded.rate_in_mbps, 0) * dt * 125000),
            else_=0,
        )
    ).cast(BigInteger)
    add_out = func.round(
        case(
            (in_range, func.coalesce(excluded.rate_out_mbps, 0) * dt * 125000),
            else_=0,
        )
    ).cast(BigInteger)
    stmt = stmt.on_conflict_do_update(
        constraint="uq_onu_traffic_daily_onu_day",
        set_={
            "bytes_in": OnuTrafficDaily.bytes_in + add_in,
            "bytes_out": OnuTrafficDaily.bytes_out + add_out,
            "samples": OnuTrafficDaily.samples + 1,
            "last_sample_at": excluded.last_sample_at,
            "rate_in_mbps": excluded.rate_in_mbps,
            "rate_out_mbps": excluded.rate_out_mbps,
            "updated_at": func.now(),
        },
    )
    await db.execute(stmt)


async def _upsert_uplink(db: AsyncSession, olt_id: uuid.UUID, u: UplinkData, now: datetime, tenant_id: uuid.UUID = DEFAULT_TENANT_ID) -> None:
    # Blocker 4 (pertahanan berlapis, 4 Des 2026): nama port mirip string
    # error CLI (mis. "vty% [VTY] vty[node:4],Unknown command: ...")
    # JANGAN PERNAH masuk DB — sumbernya sudah disaring di
    # parser.parse_uplink, ini jaring pengaman bila ada adapter lain yang
    # lolos membawa nama error.
    if looks_like_cli_error(u.name):
        logger.warning(
            "Uplink bernama error CLI ditolak (olt %s): %r", olt_id, u.name
        )
        return
    stmt = pg_insert(UplinkPort).values(
        tenant_id=tenant_id,
        olt_id=olt_id,
        name=u.name,
        type=u.type,
        status=u.status.value,
        speed_gbps=u.speed_gbps,
        traffic_in_mbps=u.traffic_in_mbps,
        traffic_out_mbps=u.traffic_out_mbps,
    )
    excluded = stmt.excluded
    stmt = stmt.on_conflict_do_update(
        constraint="uq_uplink_olt_name",
        set_={
            "type": excluded.type,
            "status": excluded.status,
            "speed_gbps": excluded.speed_gbps,
            "traffic_in_mbps": excluded.traffic_in_mbps,
            "traffic_out_mbps": excluded.traffic_out_mbps,
        },
    )
    await db.execute(stmt)


def _effective_pon_counts(
    p: PONData, preserved: dict[int, str]
) -> tuple[int, int, int]:
    """Hitung (total, online, offline) satu PON.

    Status UNKNOWN = "tidak tahu": pakai status DB yang dipertahankan
    (lihat _upsert_onu) — jangan jadikan hitungan 0/0. `preserved`:
    onu_id -> status DB ('online'/'offline'/'unknown'). ONU UNKNOWN
    tanpa status DB (baru pertama kali terlihat) tidak masuk online
    maupun offline — total tetap menghitungnya.
    """
    total = len(p.onus)
    online = 0
    offline = 0
    for o in p.onus:
        if o.status is DeviceStatus.ONLINE:
            online += 1
        elif o.status is DeviceStatus.OFFLINE:
            offline += 1
        else:  # UNKNOWN -> pakai status yang dipertahankan
            kept = preserved.get(o.onu_id)
            if kept == DeviceStatus.ONLINE.value:
                online += 1
            elif kept == DeviceStatus.OFFLINE.value:
                offline += 1
    return total, online, offline


def _pon_traffic_from_onus(
    onus: list[ONUData],
) -> tuple[float | None, float | None, bool]:
    """Hitung trafik PON dari trafik per-ONU (blocker 1, 4 Des 2026).

    Mengembalikan (pon_in_mbps, pon_out_mbps, has_traffic). Arah dibalik
    (lihat parser.assemble_pons): PON.in (Down) = Σ ONU.out (download),
    PON.out (Up) = Σ ONU.in (upload). `has_traffic` False bila TIDAK ADA
    ONU bertrafik (vendor tanpa counter per-ONU) — pemanggil JANGAN
    menimpa nilai lama dengan 0 dalam kasus itu.
    """
    onu_in = [o.traffic_in_mbps for o in onus if o.traffic_in_mbps is not None]
    onu_out = [o.traffic_out_mbps for o in onus if o.traffic_out_mbps is not None]
    has_traffic = bool(onu_in or onu_out)
    if not has_traffic:
        return None, None, False
    return round(sum(onu_out), 3), round(sum(onu_in), 3), True


async def _upsert_pon(
    db: AsyncSession,
    olt_id: uuid.UUID,
    p: PONData,
    thresholds: Thresholds,
    now: datetime,
    tenant_id: uuid.UUID = DEFAULT_TENANT_ID,
) -> uuid.UUID:
    # Status UNKNOWN = "tidak tahu": jangan jadikan hitungan 0/0. Untuk
    # ONU yang snapshot-nya UNKNOWN, ambil status DB yang dipertahankan
    # (lihat _upsert_onu) — hanya bila ada yang UNKNOWN, supaya poll
    # normal tanpa UNKNOWN tidak kena query tambahan.
    preserved: dict[int, str] = {}
    unknown_ids = [o.onu_id for o in p.onus if o.status is DeviceStatus.UNKNOWN]
    if unknown_ids:
        existing_pon_id = await db.scalar(
            select(PON.id).where(
                PON.olt_id == olt_id, PON.slot == p.slot, PON.port == p.port
            )
        )
        if existing_pon_id is not None:
            rows = (
                await db.execute(
                    select(ONU.onu_id, ONU.status).where(
                        ONU.pon_id == existing_pon_id,
                        ONU.onu_id.in_(unknown_ids),
                    )
                )
            ).all()
            preserved = {onu_id: status for onu_id, status in rows}
    total, online, offline = _effective_pon_counts(p, preserved)
    low_rx = sum(1 for o in p.onus if is_degraded(o.rx_power, thresholds))

    # Blocker 1 (4 Des 2026): trafik PON dihitung ulang dari trafik
    # per-ONU yang sudah di-merge SNMP ke p.onus (lihat
    # _pon_traffic_from_onus). `assemble_pons` di parser menghitungnya
    # TERLALU DINI (saat parse, ONU belum punya trafik), jadi nilai
    # parser selalu 0 dan kartu PON di UI selalu "0 Mbps".
    # Bila TIDAK ADA ONU bertrafik di PON ini (vendor tanpa counter
    # per-ONU: VSOL/HIOSO/C-Data/G02ID), JANGAN timpa nilai lama dengan 0
    # — biarkan nilai terakhir. Nilai 0 di DB untuk PON tanpa data
    # ditampilkan UI sebagai "—" lewat flag traffic_available (api/olts.py).
    pon_in, pon_out, has_traffic = _pon_traffic_from_onus(p.onus)

    set_traffic: dict[str, object] = {}
    if has_traffic:
        set_traffic = {
            "traffic_in_mbps": pon_in,
            "traffic_out_mbps": pon_out,
        }

    stmt = pg_insert(PON).values(
        tenant_id=tenant_id,
        olt_id=olt_id,
        slot=p.slot,
        port=p.port,
        status=p.status.value,
        total_onu=total,
        online_onu=online,
        offline_onu=offline,
        low_rx_onu=low_rx,
        # INSERT baris baru: kolom NOT NULL, jadi tanpa data isi 0.0.
        # (Baris lama yang konflik tidak tersentuh trafiknya — lihat
        # set_traffic di bawah.)
        traffic_in_mbps=pon_in if pon_in is not None else 0.0,
        traffic_out_mbps=pon_out if pon_out is not None else 0.0,
        last_poll=now,
    )
    excluded = stmt.excluded
    stmt = stmt.on_conflict_do_update(
        constraint="uq_pon_olt_slot_port",
        set_={
            "status": excluded.status,
            "total_onu": excluded.total_onu,
            "online_onu": excluded.online_onu,
            "offline_onu": excluded.offline_onu,
            "low_rx_onu": excluded.low_rx_onu,
            **set_traffic,
            "last_poll": excluded.last_poll,
        },
    ).returning(PON.id)
    return (await db.execute(stmt)).scalar_one()


def _onu_conflict_set(o: ONUData, excluded) -> dict[str, object]:
    """Kolom yang ditimpa saat ONU sudah ada (ON CONFLICT DO UPDATE).

    Status UNKNOWN = "tidak tahu": JANGAN timpa status DB yang sudah
    diketahui (ONLINE/OFFLINE) — satu siklus poll tidak boleh menurunkan
    status yang sudah diketahui menjadi UNKNOWN (bug #1, 3 Des 2026).
    Rx/Tx tetap diperbarui (bacaan optik segar dan nyata). last_seen
    hanya naik saat ONLINE (last_seen = terakhir terlihat ONLINE; kita
    tidak tahu dia online saat UNKNOWN). disconnect_reason hanya ditulis
    saat OFFLINE dengan alasan yang diketahui — saat UNKNOWN, biarkan
    nilai lama (alasan dari alarm-history bisa basi / milik episode lalu).
    """
    online = o.status is DeviceStatus.ONLINE
    unknown = o.status is DeviceStatus.UNKNOWN
    set_: dict[str, object] = {
        "rx_power": excluded.rx_power,
        "tx_power": excluded.tx_power,
        "olt_rx_power": excluded.olt_rx_power,
        "olt_tx_power": excluded.olt_tx_power,
        "distance": excluded.distance,
        # Sekali jalan (4 Des 2026): SETIAP ONU yang ada di snapshot live
        # ditandai last_seen_live=now — TANPA SYARAT status (online,
        # offline, maupun UNKNOWN). Kehadiran di snapshot = terlihat live.
        # Inilah yang memungkinkan deleter pruning menemukan baris stale
        # dari DB tanpa fetch live kedua: yang ABSEN dari snapshot tidak
        # ditandai, last_seen_live-nya menua, dan setelah ambang 1 jam
        # menjadi kandidat. Murah: satu kolom tambahan di SET clause
        # upsert yang sudah ada (tidak ada query tambahan).
        "last_seen_live": excluded.last_seen_live,
    }
    # Status: hanya timpa kalau snapshot tahu (ONLINE/OFFLINE).
    if not unknown:
        set_["status"] = excluded.status
    # Jangan timpa serial dengan None saat ONU offline, dan jangan geser
    # last_seen ke belakang untuk ONU yang tetap offline.
    if o.serial_number is not None:
        set_["serial_number"] = excluded.serial_number
    if o.name is not None:
        # Blocker 6 (4 Des 2026): JANGAN timpa nama DB yang lebih panjang
        # dengan nama poll yang lebih pendek bila nama poll adalah PREFIX
        # nama DB — itu truncation tampilan CLI (12 karakter), bukan nama
        # baru. Contoh: DB "AGUS WAGIANTO" (13, dari auto-naming) vs poll
        # "AGUS WAGIANT" (12, dari `show onu-info`) — poller TIDAK BOLEH
        # memotong nama lengkap yang sudah tersimpan. Nama baru yang lebih
        # panjang atau berbeda tetap ditulis. Diwujudkan sebagai CASE di
        # SET clause (bukan WHERE — WHERE akan memblokir SEMUA kolom
        # upsert, bukan cuma nama).
        set_["name"] = case(
            (
                and_(
                    func.length(ONU.name) > func.length(excluded.name),
                    # starts_with() fungsi Postgres (bukan LIKE — LIKE
                    # akan salah bila nama baru mengandung '%'/'_').
                    func.starts_with(ONU.name, excluded.name),
                ),
                ONU.name,
            ),
            else_=excluded.name,
        )
    # Trafik: hanya timpa kalau snapshot punya nilai. Snapshot tanpa suplemen
    # SNMP (mis. SNMP gagal satu siklus, atau vendor tanpa trafik per-ONU)
    # membawa None — menimpanya akan menghapus rate terakhir yang masih
    # valid (pola yang sama seperti serial/name/disconnect_reason).
    if o.traffic_in_mbps is not None:
        set_["traffic_in_mbps"] = excluded.traffic_in_mbps
    if o.traffic_out_mbps is not None:
        set_["traffic_out_mbps"] = excluded.traffic_out_mbps
    if online:
        set_["last_seen"] = excluded.last_seen
        # ONU sudah kembali online — penyebab putusnya tidak berlaku lagi.
        set_["disconnect_reason"] = None
    elif not unknown and o.deregister_reason is not None:
        # ONU offline dan collector tahu alasannya — tulis. Kalau collector
        # TIDAK tahu alasannya (None, mis. alarm-history gagal dibaca),
        # biarkan nilai lama (pola yang sama seperti raise_alarm: alasan
        # yang sudah diketahui tidak boleh tertimpa None oleh poll yang
        # belum sempat baca alarm-history).
        set_["disconnect_reason"] = o.deregister_reason
    return set_


async def _upsert_onu(db: AsyncSession, pon_id: uuid.UUID, o: ONUData, now: datetime, tenant_id: uuid.UUID = DEFAULT_TENANT_ID) -> uuid.UUID:
    online = o.status is DeviceStatus.ONLINE
    stmt = pg_insert(ONU).values(
        tenant_id=tenant_id,
        pon_id=pon_id,
        onu_id=o.onu_id,
        serial_number=o.serial_number,
        name=o.name,
        status=o.status.value,
        rx_power=o.rx_power,
        tx_power=o.tx_power,
        olt_rx_power=o.olt_rx_power,
        olt_tx_power=o.olt_tx_power,
        distance=o.distance,
        traffic_in_mbps=o.traffic_in_mbps,
        traffic_out_mbps=o.traffic_out_mbps,
        last_seen=now if online else None,
        # Sekali jalan (4 Des 2026): ONU baru yang pertama kali terlihat
        # langsung ditandai last_seen_live=now (ada di snapshot live).
        last_seen_live=now,
        # Alasan disconnect episode terakhir — sudah ternormalisasi
        # (lowercase_underscore, mis. dying_gasp / laser_out) oleh
        # collector (HSGQ: parse_alarm_history; JL04-L3: "Power Off";
        # HIOSO: _OFF_REASON_MAP). Kolektor hanya mengisinya untuk ONU
        # offline; untuk ONU online nilainya None.
        disconnect_reason=o.deregister_reason,
    )
    excluded = stmt.excluded
    set_ = _onu_conflict_set(o, excluded)

    stmt = stmt.on_conflict_do_update(constraint="uq_onu_pon_onuid", set_=set_).returning(ONU.id)
    onu_id = (await db.execute(stmt)).scalar_one()

    # Riwayat optik hanya saat terukur (untuk grafik tren Rx/Tx).
    if o.rx_power is not None or o.tx_power is not None:
        db.add(ONUOpticalHistory(tenant_id=tenant_id, onu_id=onu_id, rx_power=o.rx_power, tx_power=o.tx_power))
    return onu_id


async def _record_poll(
    db: AsyncSession,
    olt: OLT,
    protocol: PollingProtocol,
    status: PollingStatus,
    *,
    duration: float,
    error_msg: str | None = None,
    onu_count: int | None = None,
) -> None:
    db.add(
        PollingLog(
            tenant_id=olt.tenant_id or DEFAULT_TENANT_ID,
            olt_id=olt.id,
            protocol=protocol,
            status=status,
            error_msg=error_msg,
            duration=round(duration, 3),
            onu_count=onu_count,
        )
    )
    await db.commit()


async def _evaluate_and_notify(
    db: AsyncSession, olt: OLT, snapshot: OLTSnapshot | None = None
) -> None:
    # Ambang optik dari Pengaturan (DB), bukan default hardcoded — kalau tidak
    # di-pass, evaluate_olt_tree jatuh ke DEFAULT_THRESHOLDS dan setting user
    # tidak pernah sampai ke logika raise/close alarm.
    thresholds = await get_thresholds(db)
    # Peta alasan disconnect dari snapshot: (slot, port, onu_id) -> reason.
    deregister: dict[tuple[int, int, int], str] = {}
    if snapshot is not None:
        for p in snapshot.pons:
            for o in p.onus:
                if o.deregister_reason:
                    deregister[(p.slot, p.port, o.onu_id)] = o.deregister_reason
    delta = await evaluate_olt_tree(db, olt, thresholds, deregister)
    for alarm in delta.raised:
        await broadcast_event(
            WS_ALARM, _alarm_payload(alarm), group=olt.group,
            tenant_id=olt.tenant_id,
        )
        await notify_alarm(db, alarm, olt.name)
    for alarm in delta.updated:
        await broadcast_event(
            WS_ALARM, _alarm_payload(alarm), group=olt.group,
            tenant_id=olt.tenant_id,
        )
    for alarm in delta.closed:
        await broadcast_event(
            WS_ALARM,
            {"alarm_id": str(alarm.id), "status": "closed", "message": alarm.message},
            group=olt.group,
            tenant_id=olt.tenant_id,
        )
        await notify_recovery(db, alarm, olt.name)


def _alarm_payload(alarm: Alarm) -> dict[str, object]:
    return {
        "alarm_id": str(alarm.id),
        "severity": alarm.severity.value,
        "status": alarm.status.value,
        "type": alarm.type.value,
        "message": alarm.message,
        "olt_id": str(alarm.olt_id) if alarm.olt_id else None,
        "pon_id": str(alarm.pon_id) if alarm.pon_id else None,
        "onu_id": str(alarm.onu_id) if alarm.onu_id else None,
        "onu_serial": alarm.onu.serial_number if alarm.onu else None,
        "onu_name": alarm.onu.name if alarm.onu else None,
        "olt_name": alarm.olt.name if alarm.olt else None,
        "pon_label": alarm.pon.label if alarm.pon else None,
        "rx_power": alarm.rx_power,
        "disconnect_reason": alarm.disconnect_reason,
    }
