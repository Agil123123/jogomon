"""Hub broadcast WebSocket (path `/ws`, dimount di `app.main`).

Klien NOC subscribe dengan token JWT sebagai query param, opsional dengan
`?group=<nama>` untuk berlangganan satu site cluster saja. Server mendorong
envelope `WSEvent` (olt-status / onu-status / optical / alarm / kpi /
poll-cycle). Koneksi mati dibersihkan otomatis; broadcast ke klien yang
hilang tidak boleh mengganggu pengirim.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import uuid

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.schemas import WSEvent
from app.services.auth import AUTH_COOKIE_NAME, get_user_by_token
from app.database import async_session, reset_tenant_context, set_tenant_context
from app.models import DEFAULT_TENANT_ID

logger = logging.getLogger(__name__)

router = APIRouter()


class ConnectionHub:
    """Registry klien aktif + broadcast fan-out per grup dan per tenant.

    SaaS Tahap B langkah 2: tiap klien dicatat tenant pemilik user-nya;
    broadcast dengan tenant_id hanya sampai ke klien tenant itu. Broadcast
    tanpa tenant_id (pemanggil lama) tetap ke semua klien yang cocok grup.
    """

    def __init__(self) -> None:
        self._clients: dict[WebSocket, tuple[set[str | None], uuid.UUID]] = {}
        self._lock = asyncio.Lock()

    async def connect(
        self, ws: WebSocket, groups: set[str | None], tenant_id: uuid.UUID
    ) -> None:
        async with self._lock:
            self._clients[ws] = (groups, tenant_id)

    async def disconnect(self, ws: WebSocket) -> None:
        async with self._lock:
            self._clients.pop(ws, None)

    async def broadcast(
        self,
        event: str,
        data: dict,
        group: str | None = None,
        tenant_id: uuid.UUID | None = None,
    ) -> None:
        """Kirim envelope ke klien yang cocok grup DAN tenant.

        group None = semua grup; tenant_id None = semua tenant (hanya
        untuk event yang memang bukan milik tenant tertentu).
        """
        envelope = WSEvent(event=event, group=group, data=data)
        payload = json.loads(envelope.model_dump_json())
        async with self._lock:
            targets = [
                ws
                for ws, (subs, client_tenant) in self._clients.items()
                if (None in subs or group in subs or group is None)
                and (tenant_id is None or client_tenant == tenant_id)
            ]
        if not targets:
            return
        results = await asyncio.gather(
            *(self._safe_send(ws, payload) for ws in targets), return_exceptions=True
        )
        failed = [ws for ws, r in zip(targets, results) if isinstance(r, Exception)]
        for ws in failed:
            await self.disconnect(ws)

    @staticmethod
    async def _safe_send(ws: WebSocket, payload: dict) -> None:
        await ws.send_text(json.dumps(payload, default=str))


hub = ConnectionHub()


@router.websocket("/ws")
async def websocket_endpoint(ws: WebSocket) -> None:
    """Handshake: token wajib, grup opsional (bisa >1 via `groups` param)."""
    # JM-06/07: cookie httpOnly dikirim otomatis saat handshake WS.
    # Query param dipertahankan sebagai fallback (kompat lama).
    token = ws.cookies.get(AUTH_COOKIE_NAME) or ws.query_params.get("token")
    if not token:
        await ws.close(code=4401)
        return

    try:
        async with async_session() as db:
            user = await get_user_by_token(db, token)
    except Exception:  # noqa: BLE001 — auth gagal dalam bentuk apapun = tolak
        await ws.close(code=4401)
        return
    tenant_id = user.tenant_id or DEFAULT_TENANT_ID
    ctx_token = set_tenant_context(tenant_id)

    requested = ws.query_params.getlist("group") or ws.query_params.getlist("groups")
    groups: set[str | None] = {g for g in requested if g} or {None}

    await ws.accept()
    await hub.connect(ws, groups, tenant_id)
    logger.info("WS client tersambung (grup=%s)", groups or "semua")
    try:
        while True:
            # Server tidak menunggu perintah; ping dikirim supaya klien yakin hidup.
            msg = await ws.receive_text()
            if msg == "ping":
                await ws.send_text(json.dumps({"event": "pong"}))
    except WebSocketDisconnect:
        pass
    finally:
        await hub.disconnect(ws)
        reset_tenant_context(ctx_token)


async def broadcast_event(
    event: str,
    data: dict,
    group: str | None = None,
    tenant_id: uuid.UUID | None = None,
) -> None:
    """Fasad untuk scheduler/API: tak peduli ada klien atau tidak."""
    await hub.broadcast(event, data, group, tenant_id)


__all__ = ["router", "hub", "broadcast_event"]
