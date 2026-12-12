"""Unit test SaaS Tahap B langkah 3: scoping tenant eksplisit.

Skenario dua tenant live (endpoint per grup) dijalankan di DB test
Postgres; di sini pola helper + login email/ambigu diuji murni.
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest
import uuid
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.dialects import postgresql  # noqa: E402

from app.database import reset_tenant_context, set_tenant_context  # noqa: E402
from app.models import OLT, ONU, PON, User  # noqa: E402
from app.services.auth import authenticate_user, hash_password  # noqa: E402
from app.services.tenant_scope import (  # noqa: E402
    require_tenant_id,
    scope,
    scoped_get,
    stamp,
)


def sql(stmt) -> str:
    return str(stmt.compile(dialect=postgresql.dialect(),
                             compile_kwargs={"literal_binds": True}))


class TestScopeHelper(unittest.TestCase):
    def setUp(self):
        self.tenant = uuid.uuid4()
        self.token = set_tenant_context(self.tenant)

    def tearDown(self):
        reset_tenant_context(self.token)

    def test_scope_menambah_filter_tenant_semua_model(self):
        stmt = scope(
            select(ONU).join(PON, ONU.pon_id == PON.id)
            .join(OLT, PON.olt_id == OLT.id),
            ONU, PON, OLT,
        )
        text = sql(stmt)
        for table in ("onus.tenant_id", "pons.tenant_id", "olts.tenant_id"):
            self.assertIn(table, text)
        self.assertIn(str(self.tenant), text)

    def test_stamp_menimpa_tenant_kiriman_client(self):
        obj = SimpleNamespace(tenant_id=uuid.uuid4())
        self.assertIs(stamp(obj), obj)
        self.assertEqual(obj.tenant_id, self.tenant)

    def test_scoped_get_query_berfilter_tenant(self):
        captured = {}

        class FakeResult:
            def scalar_one_or_none(self):
                return None

        class FakeDB:
            async def execute(self, stmt):
                captured["sql"] = sql(stmt)
                return FakeResult()

        row_id = uuid.uuid4()
        result = asyncio.run(scoped_get(FakeDB(), OLT, row_id))
        self.assertIsNone(result)
        self.assertIn("olts.tenant_id", captured["sql"])
        self.assertIn(str(row_id), captured["sql"])


class TestRequireTenantFailClosed(unittest.TestCase):
    def test_tanpa_context_raise(self):
        with self.assertRaises(RuntimeError):
            require_tenant_id()
        with self.assertRaises(RuntimeError):
            scope(select(OLT), OLT)


class FakeResult:
    def __init__(self, users):
        self._users = users

    def scalars(self):
        return SimpleNamespace(all=lambda: list(self._users))


class FakeDB:
    def __init__(self, users):
        self._users = users
        self.committed = False

    async def execute(self, stmt):
        return FakeResult(self._users)

    async def commit(self):
        self.committed = True


def fake_user(username="admin", email=None, password="rahasia-123"):
    return SimpleNamespace(
        id=uuid.uuid4(), username=username, email=email, is_active=True,
        password_hash=hash_password(password), last_login=None,
        tenant_id=uuid.uuid4(),
    )


class TestLoginEmailDanAmbigu(unittest.TestCase):
    def test_login_email(self):
        user = fake_user(email="noc@isp.example")
        got = asyncio.run(authenticate_user(FakeDB([user]), "noc@isp.example", "rahasia-123"))
        self.assertIs(got, user)

    def test_username_ambigu_antar_tenant_ditolak(self):
        a, b = fake_user(), fake_user()
        got = asyncio.run(authenticate_user(FakeDB([a, b]), "admin", "rahasia-123"))
        self.assertIsNone(got)

    def test_username_unik_tetap_bisa(self):
        user = fake_user()
        got = asyncio.run(authenticate_user(FakeDB([user]), "admin", "rahasia-123"))
        self.assertIs(got, user)

    def test_password_salah_ditolak(self):
        user = fake_user(email="noc@isp.example")
        got = asyncio.run(authenticate_user(FakeDB([user]), "noc@isp.example", "salah"))
        self.assertIsNone(got)


if __name__ == "__main__":
    unittest.main()
