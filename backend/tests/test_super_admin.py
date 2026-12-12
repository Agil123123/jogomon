"""Unit test SaaS Tahap B langkah 6: super-admin + panel tenant.

Skenario live (panel API + login tenant baru + login-as) dijalankan di
DB test Postgres; di sini gerbang role, token impersonasi, validasi
buat tenant, config default, dan audit diuji murni.
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from fastapi import HTTPException  # noqa: E402
from pydantic import ValidationError  # noqa: E402

from app.api.super_admin import TenantCreate, create_tenant  # noqa: E402
from app.models import (  # noqa: E402
    AutoApplyConfig,
    AutoNamingConfig,
    PollingInterval,
    SuperAdminAudit,
    TelegramConfig,
    Threshold,
    User,
    UserRole,
)
from app.schemas import UserCreate  # noqa: E402
from app.services.auth import (  # noqa: E402
    create_impersonation_token,
    decode_token,
    require_super_admin,
)


def make_user(role: UserRole, username: str = "admin", email: str | None = None) -> User:
    return User(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        username=username,
        email=email,
        password_hash="x",
        role=role,
        is_active=True,
    )


class TestRequireSuperAdmin(unittest.TestCase):
    def test_admin_biasa_403(self):
        with self.assertRaises(HTTPException) as ctx:
            asyncio.run(require_super_admin(make_user(UserRole.ADMIN)))
        self.assertEqual(ctx.exception.status_code, 403)

    def test_viewer_403(self):
        with self.assertRaises(HTTPException) as ctx:
            asyncio.run(require_super_admin(make_user(UserRole.VIEWER)))
        self.assertEqual(ctx.exception.status_code, 403)

    def test_super_admin_lolos(self):
        user = make_user(UserRole.SUPER_ADMIN)
        self.assertIs(asyncio.run(require_super_admin(user)), user)


class TestImpersonationToken(unittest.TestCase):
    def test_klaim_dan_umur_15_menit(self):
        actor = make_user(UserRole.SUPER_ADMIN, "root", "root@pantau.id")
        target = make_user(UserRole.ADMIN, "admin", "admin@isp.id")
        payload = decode_token(create_impersonation_token(target, actor))
        self.assertEqual(payload["sub"], str(target.id))
        self.assertEqual(payload["role"], "admin")  # bukan super_admin
        self.assertEqual(payload["tenant_id"], str(target.tenant_id))
        self.assertEqual(payload["impersonated_by"], "root@pantau.id")
        self.assertLessEqual(payload["exp"] - payload["iat"], 15 * 60)


class TestUserCreateTidakBisaSuperAdmin(unittest.TestCase):
    def test_role_super_admin_ditolak_schema(self):
        with self.assertRaises(ValidationError):
            UserCreate(username="x", password="password123", role="super_admin")


class FakeResult:
    def __init__(self, first=None, scalar=None):
        self._first = first
        self._scalar = scalar

    def first(self):
        return self._first

    def scalar_one_or_none(self):
        return self._scalar


class FakeDB:
    """Session palsu secukupnya untuk create_tenant."""

    def __init__(self, slug_taken=False, email_taken=False):
        self.added = []
        self.slug_taken = slug_taken
        self.email_taken = email_taken
        self.plan = SimpleNamespace(
            id=uuid.uuid4(), name="Starter", max_olt=5, max_onu=500,
            price_monthly_idr=249_000, optical_retention_days=30,
        )

    async def execute(self, stmt):
        text = str(stmt)
        if "FROM tenants" in text:
            return FakeResult(first=(uuid.uuid4(),) if self.slug_taken else None)
        if "FROM users" in text:
            return FakeResult(first=(uuid.uuid4(),) if self.email_taken else None)
        if "FROM plans" in text:
            return FakeResult(scalar=self.plan)
        return FakeResult()

    def add(self, obj):
        self.added.append(obj)

    async def flush(self):
        for obj in self.added:
            if getattr(obj, "id", None) is None:
                obj.id = uuid.uuid4()

    async def commit(self):
        pass

    async def refresh(self, obj):
        if getattr(obj, "created_at", None) is None:
            obj.created_at = datetime.now(timezone.utc)

    async def get(self, model, pk):
        return self.plan

    async def scalar(self, stmt):
        return 0


def payload(**over) -> TenantCreate:
    base = dict(
        name="ISP Uji", slug="isp-uji", plan="Starter",
        admin_email="admin@isp-uji.id", admin_password="password-uji-123",
    )
    base.update(over)
    return TenantCreate(**base)


class TestCreateTenant(unittest.TestCase):
    def setUp(self):
        self.actor = make_user(UserRole.SUPER_ADMIN, "root", "root@pantau.id")

    def test_buat_tenant_config_default_dan_audit(self):
        db = FakeDB()
        out = asyncio.run(create_tenant(payload(), db, self.actor))
        self.assertEqual(out["slug"], "isp-uji")
        self.assertEqual(out["status"], "trial")
        self.assertEqual(out["plan"], "Starter")
        types = [type(o) for o in db.added]
        for model in (Threshold, PollingInterval, TelegramConfig,
                      AutoNamingConfig, AutoApplyConfig):
            self.assertIn(model, types)
        audits = [o for o in db.added if isinstance(o, SuperAdminAudit)]
        self.assertEqual(len(audits), 1)
        self.assertEqual(audits[0].action, "tenant.create")
        self.assertNotIn("password-uji-123", str(audits[0].detail))
        admins = [o for o in db.added if isinstance(o, User)]
        self.assertEqual(admins[0].role, UserRole.ADMIN)
        self.assertNotEqual(admins[0].password_hash, "password-uji-123")

    def test_slug_duplikat_ditolak(self):
        with self.assertRaises(HTTPException) as ctx:
            asyncio.run(create_tenant(payload(), FakeDB(slug_taken=True), self.actor))
        self.assertEqual(ctx.exception.status_code, 400)

    def test_email_duplikat_ditolak(self):
        with self.assertRaises(HTTPException) as ctx:
            asyncio.run(create_tenant(payload(), FakeDB(email_taken=True), self.actor))
        self.assertEqual(ctx.exception.status_code, 400)

    def test_slug_invalid_ditolak(self):
        with self.assertRaises(HTTPException) as ctx:
            asyncio.run(create_tenant(payload(slug="ISP Uji!"), FakeDB(), self.actor))
        self.assertEqual(ctx.exception.status_code, 400)


if __name__ == "__main__":
    unittest.main()
