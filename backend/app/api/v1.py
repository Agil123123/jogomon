"""Aggregator router HTTP.

Semua endpoint REST digabung di bawah prefix `/api` supaya cocok dengan
`API_BASE` di `frontend/lib/api.ts`. Router WebSocket TIDAK ikut di sini —
pathnya `/ws` di root, dimount langsung di `app.main`.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.api import alarms, audit, auth, branding, dashboard, name_reconciliation, olts, predictions, provisioning, pruning, settings, sla, super_admin, traffic, users

api_router = APIRouter(prefix="/api")

api_router.include_router(auth.router)
api_router.include_router(branding.router)
api_router.include_router(dashboard.router)
api_router.include_router(olts.router)
api_router.include_router(alarms.router)
api_router.include_router(audit.router)
api_router.include_router(predictions.router)
api_router.include_router(provisioning.router)
api_router.include_router(pruning.router)
api_router.include_router(name_reconciliation.router)
api_router.include_router(settings.router)
api_router.include_router(sla.router)
api_router.include_router(traffic.router)
api_router.include_router(users.router)
api_router.include_router(super_admin.router)

__all__ = ["api_router"]
