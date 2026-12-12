"""DB-backed config for the ONU auto-naming poller (singleton row).

The poller module itself (app/services/auto_naming.py) reads its switch
from ENV, and it must stay untouched. This helper is the bridge: the
scheduler loop reads the DB row here and translates it into env vars for
the subprocess that runs the cycle. Flipping the toggle in Settings
updates the row — no backend restart is needed.

Also exposes read-only status helpers for the Settings UI: per-region
PPPoE snapshot freshness (same staleness semantics as the poller) and the
list of OLT IPs the poller auto-disabled after a failed save.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AutoNamingConfig
from app.database import get_tenant_context
from app.models import DEFAULT_TENANT_ID

logger = logging.getLogger(__name__)



def _tenant_id(tenant_id=None):
    """Request: context user; background: tenant bawaan (langkah 4)."""
    return tenant_id or get_tenant_context() or DEFAULT_TENANT_ID

async def get_or_create_config(db: AsyncSession, tenant_id=None) -> AutoNamingConfig:
    """Singleton row; created with env-var defaults on first read."""
    tid = _tenant_id(tenant_id)
    row = (
        await db.execute(
            select(AutoNamingConfig).where(AutoNamingConfig.tenant_id == tid).limit(1)
        )
    ).scalar_one_or_none()
    if row is None:
        row = AutoNamingConfig(
            tenant_id=tid,
            enabled=os.environ.get("AUTO_NAMING_ENABLED", "false")
            .strip()
            .lower()
            in ("1", "true", "yes", "on"),
            interval_minutes=int(
                os.environ.get("AUTO_NAMING_INTERVAL_MINUTES", "60")
            ),
            max_per_olt=int(os.environ.get("AUTO_NAMING_MAX_PER_OLT", "5")),
        )
        db.add(row)
        await db.commit()
        await db.refresh(row)
        logger.info("Baris konfigurasi auto-naming default dibuat")
    return row


async def get_effective_config(db: AsyncSession, tenant_id=None) -> dict:
    """Effective poller config (DB row, env defaults on first read)."""
    row = await get_or_create_config(db, tenant_id)
    return {
        "enabled": bool(row.enabled),
        "interval_minutes": int(row.interval_minutes),
        "max_per_olt": int(row.max_per_olt),
        "last_run_at": row.last_run_at,
        "last_run_summary": row.last_run_summary,
    }


def snapshot_status() -> list[dict]:
    if get_tenant_context() not in (None, DEFAULT_TENANT_ID):
        return []  # snapshot PPPoE filesystem milik instalasi bawaan
    """Per-region PPPoE snapshot freshness (same rules as the poller)."""
    from app.services.auto_naming import (
        REGION_BY_PREFIX,
        get_settings,
        load_ppp_snapshot,
    )

    cfg = get_settings()
    seen: dict[str, str] = {}
    for _prefix, (region, snap_file, _router) in REGION_BY_PREFIX.items():
        seen[region] = snap_file
    out: list[dict] = []
    for region in sorted(seen):
        snap_file = seen[region]
        data, err = load_ppp_snapshot(cfg.ppp_dir, snap_file, cfg.ppp_max_age_seconds)
        if data is None:
            out.append(
                {
                    "region": region,
                    "fresh": False,
                    "error": err,
                    "secrets": 0,
                    "active": 0,
                    "age_seconds": None,
                    "fetched_at": None,
                }
            )
            continue
        fetched = data.get("fetched_at")
        age: int | None = None
        if isinstance(fetched, str):
            try:
                dt = datetime.fromisoformat(fetched)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                age = int((datetime.now(timezone.utc) - dt).total_seconds())
            except ValueError:
                age = None
        out.append(
            {
                "region": region,
                "fresh": True,
                "error": None,
                "secrets": len(data.get("secrets") or []),
                "active": len(data.get("active") or []),
                "age_seconds": age,
                "fetched_at": fetched,
            }
        )
    return out


def save_broken_ips() -> list[str]:
    if get_tenant_context() not in (None, DEFAULT_TENANT_ID):
        return []
    """OLT IPs the poller auto-disabled after a failed save (state file)."""
    from app.services.auto_naming import get_settings

    cfg = get_settings()
    try:
        with open(cfg.state_path) as f:
            state = json.load(f)
        ips = state.get("save_broken_ips", [])
        return list(ips) if isinstance(ips, list) else []
    except Exception:  # noqa: BLE001 — no state file yet means none broken
        return []
