"""Endpoint konfigurasi: threshold optik, interval polling, notifikasi Telegram.

Threshold & polling interval adalah tabel singleton (satu baris aktif). Update
bersifat merge partial — field yang tidak dikirim tidak diubah. Bot token
Telegram disimpan terenkripsi (Fernet) dan dikirim balik ter-mask.
"""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models import OnuNameReconRun, OnuPruningRun, PollingInterval
from app.schemas import (
    ActionResult,
    AutoApplyConfigOut,
    AutoApplyConfigUpdate,
    AutoApplyLastRunOut,
    AutoNamingConfigOut,
    AutoNamingConfigUpdate,
    PollingIntervalOut,
    PollingIntervalUpdate,
    TelegramConfigOut,
    TelegramConfigUpdate,
    ThresholdOut,
    ThresholdUpdate,
)
from app.services.auth import AdminUser, CurrentUser
from app.services.auto_apply_config import get_or_create_config as get_auto_apply_config
from app.services.auto_naming_config import (
    get_or_create_config,
    save_broken_ips,
    snapshot_status,
)
from app.services.crypto import encrypt, mask
from app.services.optical import get_threshold_row, invalidate_threshold_cache
from app.services.telegram import get_config, send_test
from app.services.tenant_scope import scope as tenant_scope
from app.services.tenant_scope import stamp

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/settings", tags=["settings"])

DB = Annotated[AsyncSession, Depends(get_db)]


# --------------------------------------------------------------------------
# Threshold optik
# --------------------------------------------------------------------------


@router.get("/thresholds", response_model=ThresholdOut)
async def read_thresholds(db: DB, _: CurrentUser) -> ThresholdOut:
    return ThresholdOut.model_validate(await get_threshold_row(db))


@router.put("/thresholds", response_model=ThresholdOut)
async def update_thresholds(db: DB, _: AdminUser, payload: ThresholdUpdate) -> ThresholdOut:
    row = await get_threshold_row(db)
    data = payload.model_dump(exclude_unset=True)
    data.pop("tenant_id", None)
    for field, value in data.items():
        setattr(row, field, value)
    await db.commit()
    await db.refresh(row)
    # Cache di `services.optical` harus di-refresh supaya klasifikasi Rx memakai
    # ambang baru tanpa perlu restart proses.
    invalidate_threshold_cache()
    logger.info("Threshold optik diperbarui: %s", data)
    return ThresholdOut.model_validate(row)


# --------------------------------------------------------------------------
# Interval polling
# --------------------------------------------------------------------------


async def _get_polling_row(db: AsyncSession) -> PollingInterval:
    row = (await db.execute(tenant_scope(select(PollingInterval).limit(1), PollingInterval))).scalar_one_or_none()
    if row is None:
        row = stamp(PollingInterval())
        db.add(row)
        await db.commit()
        await db.refresh(row)
        logger.info("Baris polling interval default dibuat")
    return row


@router.get("/polling", response_model=PollingIntervalOut)
async def read_polling(db: DB, _: CurrentUser) -> PollingIntervalOut:
    return PollingIntervalOut.model_validate(await _get_polling_row(db))


@router.put("/polling", response_model=PollingIntervalOut)
async def update_polling(db: DB, _: AdminUser, payload: PollingIntervalUpdate) -> PollingIntervalOut:
    row = await _get_polling_row(db)
    data = payload.model_dump(exclude_unset=True)
    data.pop("tenant_id", None)
    for field, value in data.items():
        setattr(row, field, value)
    await db.commit()
    await db.refresh(row)
    logger.info("Interval polling diperbarui: %s", data)
    return PollingIntervalOut.model_validate(row)


# --------------------------------------------------------------------------
# Telegram
# --------------------------------------------------------------------------


@router.get("/telegram", response_model=TelegramConfigOut)
async def read_telegram(db: DB, _: CurrentUser) -> TelegramConfigOut:
    cfg = await get_config(db)
    return TelegramConfigOut(
        id=cfg.id,
        enabled=cfg.enabled,
        bot_token=mask(cfg.bot_token),
        chat_id=cfg.chat_id,
        thread_id=cfg.thread_id,
        notify_on_critical=cfg.notify_on_critical,
        notify_on_warning=cfg.notify_on_warning,
        notify_on_recovery=cfg.notify_on_recovery,
        notify_on_olt_offline=cfg.notify_on_olt_offline,
        last_test_status=cfg.last_test_status,
        last_test_at=cfg.last_test_at,
    )


@router.put("/telegram", response_model=TelegramConfigOut)
async def update_telegram(db: DB, _: AdminUser, payload: TelegramConfigUpdate) -> TelegramConfigOut:
    cfg = await get_config(db)
    data = payload.model_dump(exclude_unset=True)
    data.pop("tenant_id", None)

    # Token di-mask dikirim balik oleh form sebagai "•••1234" — validator schema
    # sudah mengubahnya menjadi None supaya tidak menimpa token tersimpan.
    if data.get("bot_token"):
        cfg.bot_token = encrypt(data.pop("bot_token"))
    else:
        data.pop("bot_token", None)

    for field, value in data.items():
        setattr(cfg, field, value)
    await db.commit()
    await db.refresh(cfg)
    logger.info("Konfigurasi Telegram diperbarui")
    return TelegramConfigOut(
        id=cfg.id,
        enabled=cfg.enabled,
        bot_token=mask(cfg.bot_token),
        chat_id=cfg.chat_id,
        thread_id=cfg.thread_id,
        notify_on_critical=cfg.notify_on_critical,
        notify_on_warning=cfg.notify_on_warning,
        notify_on_recovery=cfg.notify_on_recovery,
        notify_on_olt_offline=cfg.notify_on_olt_offline,
        last_test_status=cfg.last_test_status,
        last_test_at=cfg.last_test_at,
    )


@router.post("/telegram/test", response_model=ActionResult)
async def test_telegram(db: DB, _: AdminUser) -> ActionResult:
    ok, err = await send_test(db)
    if ok:
        return ActionResult(success=True, message="Pesan pengujian berhasil dikirim.")
    return ActionResult(success=False, message=f"Gagal mengirim pesan uji: {err}")


# --------------------------------------------------------------------------
# Penamaan otomatis ONU
# --------------------------------------------------------------------------


def _auto_naming_out(row) -> AutoNamingConfigOut:
    """Bangun response: kolom DB + status snapshot/save-broken (filesystem)."""
    return AutoNamingConfigOut(
        id=row.id,
        enabled=row.enabled,
        interval_minutes=row.interval_minutes,
        max_per_olt=row.max_per_olt,
        last_run_at=row.last_run_at,
        last_run_summary=row.last_run_summary,
        snapshots=snapshot_status(),
        save_broken_ips=save_broken_ips(),
    )


@router.get("/auto-naming", response_model=AutoNamingConfigOut)
async def read_auto_naming(db: DB, _: CurrentUser) -> AutoNamingConfigOut:
    return _auto_naming_out(await get_or_create_config(db))


@router.put("/auto-naming", response_model=AutoNamingConfigOut)
async def update_auto_naming(
    db: DB, _: AdminUser, payload: AutoNamingConfigUpdate
) -> AutoNamingConfigOut:
    row = await get_or_create_config(db)
    data = payload.model_dump(exclude_unset=True)
    data.pop("tenant_id", None)
    for field, value in data.items():
        setattr(row, field, value)
    await db.commit()
    await db.refresh(row)
    logger.info("Konfigurasi auto-naming diperbarui: %s", data)
    return _auto_naming_out(row)


# --------------------------------------------------------------------------
# Otomatisasi terjadwal (toggle auto-apply rekonsiliasi nama + pruning)
# --------------------------------------------------------------------------


def _last_run_out(row) -> AutoApplyLastRunOut | None:
    """Ringkasan run terakhir satu loop (None bila belum pernah jalan)."""
    if row is None:
        return None
    return AutoApplyLastRunOut(
        id=row.id,
        started_at=row.started_at,
        finished_at=row.finished_at,
        dry_run=row.dry_run,
        status=row.status,
        total_updated=getattr(row, "total_updated", None),
        total_deleted=getattr(row, "total_deleted", None),
        total_candidates=row.total_candidates,
        error=row.error,
    )


async def _auto_apply_out(db: AsyncSession) -> AutoApplyConfigOut:
    """Bangun response: toggle DB + run terakhir tiap loop."""
    row = await get_auto_apply_config(db)
    last_recon = (
        await db.execute(
            tenant_scope(select(OnuNameReconRun).order_by(OnuNameReconRun.started_at.desc()).limit(1), OnuNameReconRun)
        )
    ).scalar_one_or_none()
    last_pruning = (
        await db.execute(
            tenant_scope(select(OnuPruningRun).order_by(OnuPruningRun.started_at.desc()).limit(1), OnuPruningRun)
        )
    ).scalar_one_or_none()
    return AutoApplyConfigOut(
        id=row.id,
        name_recon_auto_apply=row.name_recon_auto_apply,
        pruning_auto_apply=row.pruning_auto_apply,
        updated_at=row.updated_at,
        last_name_recon_run=_last_run_out(last_recon),
        last_pruning_run=_last_run_out(last_pruning),
    )


@router.get("/auto-apply", response_model=AutoApplyConfigOut)
async def read_auto_apply(db: DB, _: CurrentUser) -> AutoApplyConfigOut:
    return await _auto_apply_out(db)


@router.put("/auto-apply", response_model=AutoApplyConfigOut)
async def update_auto_apply(
    db: DB, _: AdminUser, payload: AutoApplyConfigUpdate
) -> AutoApplyConfigOut:
    row = await get_auto_apply_config(db)
    data = payload.model_dump(exclude_unset=True)
    data.pop("tenant_id", None)
    for field, value in data.items():
        setattr(row, field, value)
    await db.commit()
    await db.refresh(row)
    logger.info("Konfigurasi auto-apply diperbarui: %s", data)
    return await _auto_apply_out(db)
