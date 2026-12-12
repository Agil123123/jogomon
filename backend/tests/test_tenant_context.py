"""Unit test SaaS Tahap B langkah 2: JWT tenant_id + context + hub WS.

Murni unit — RLS SQL-nya sendiri diuji live di DB test (Postgres),
bukan di sini.

- create_access_token menyertakan klaim tenant_id (fallback tenant
  bawaan bila user.tenant_id null).
- Token lama tanpa klaim tenant_id tetap ter-decode (tenant diambil
  dari baris user saat get_current_user).
- Contextvar tenant: set/get/reset.
- ConnectionHub.broadcast memfilter penerima per tenant.

Jalankan dari /opt/jogomon/backend:
    .venv/bin/python -m unittest tests.test_tenant_context
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from jose import jwt  # noqa: E402

from app.config import settings  # noqa: E402
from app.database import (  # noqa: E402
    get_tenant_context,
    reset_tenant_context,
    set_tenant_context,
)
from app.models import DEFAULT_TENANT_ID, UserRole  # noqa: E402
from app.services.auth import create_access_token, decode_token  # noqa: E402


def fake_user(tenant_id):
    return SimpleNamespace(
        id=uuid.uuid4(),
        username="uji",
        role=UserRole.ADMIN,
        tenant_id=tenant_id,
    )


class TestJwtTenantClaim(unittest.TestCase):
    def test_token_baru_ada_klaim_tenant(self):
        tenant = uuid.uuid4()
        payload = decode_token(create_access_token(fake_user(tenant)))
        self.assertEqual(payload["tenant_id"], str(tenant))

    def test_tenant_null_fallback_bawaan(self):
        payload = decode_token(create_access_token(fake_user(None)))
        self.assertEqual(payload["tenant_id"], str(DEFAULT_TENANT_ID))

    def test_token_lama_tanpa_klaim_tetap_lolos(self):
        now = datetime.now(timezone.utc)
        old = jwt.encode(
            {
                "sub": str(uuid.uuid4()),
                "username": "lama",
                "role": "admin",
                "iat": now,
                "exp": now + timedelta(minutes=5),
            },
            settings.secret_key,
            algorithm=settings.algorithm,
        )
        payload = decode_token(old)
        self.assertNotIn("tenant_id", payload)


class TestContextVar(unittest.TestCase):
    def test_set_get_reset(self):
        self.assertIsNone(get_tenant_context())
        tenant = uuid.uuid4()
        token = set_tenant_context(tenant)
        try:
            self.assertEqual(get_tenant_context(), tenant)
        finally:
            reset_tenant_context(token)
        self.assertIsNone(get_tenant_context())


class FakeWS:
    def __init__(self):
        self.sent = []

    async def send_text(self, text):
        self.sent.append(text)


class TestHubTenantFilter(unittest.TestCase):
    def test_broadcast_hanya_ke_tenant_pemilik(self):
        from app.api.websocket import ConnectionHub

        async def run():
            hub = ConnectionHub()
            tenant_a, tenant_b = uuid.uuid4(), uuid.uuid4()
            ws_a, ws_b = FakeWS(), FakeWS()
            await hub.connect(ws_a, {None}, tenant_a)
            await hub.connect(ws_b, {None}, tenant_b)
            await hub.broadcast("alarm", {"x": 1}, tenant_id=tenant_a)
            self.assertEqual(len(ws_a.sent), 1)
            self.assertEqual(len(ws_b.sent), 0)
            # Tanpa tenant_id = event global, semua menerima.
            await hub.broadcast("kpi", {"x": 2})
            self.assertEqual(len(ws_a.sent), 2)
            self.assertEqual(len(ws_b.sent), 1)

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
