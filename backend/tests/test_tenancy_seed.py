"""Unit test SaaS Tahap B langkah 1: plans/tenants/tenant_id (12 Des 2026).

Murni metadata + fake session — tidak ada DB nyata.

- Semua tabel aplikasi (selain plans/tenants) punya kolom tenant_id
  NOT NULL (langkah 5), FK ke tenants.id, default tenant bawaan.
- Plan/Tenant terdaftar; slug + nama plan unik; email user unik.
- seed_tenancy idempoten: panggilan kedua tidak menambah baris.
- Harga/batas plans sesuai keputusan penetrasi 12 Des 2026.

Jalankan dari /opt/jogomon/backend:
    .venv/bin/python -m unittest tests.test_tenancy_seed
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.database import Base  # noqa: E402
import app.models as models  # noqa: E402
from app.models import DEFAULT_TENANT_ID  # noqa: E402
from app.services.tenancy import PLANS_SEED, seed_tenancy  # noqa: E402


class TestMetadata(unittest.TestCase):
    def test_semua_tabel_aplikasi_punya_tenant_id(self):
        tenant_tables = [
            t
            for name, t in Base.metadata.tables.items()
            if name not in ("plans", "tenants", "super_admin_audit")
        ]
        self.assertEqual(len(tenant_tables), 24)
        for table in tenant_tables:
            col = table.c.tenant_id
            self.assertFalse(col.nullable, table.name)
            fks = {fk.target_fullname for fk in col.foreign_keys}
            self.assertEqual(fks, {"tenants.id"}, table.name)
            self.assertIsNotNone(col.server_default, table.name)

    def test_plans_tenants_email_unik(self):
        plans = Base.metadata.tables["plans"]
        tenants = Base.metadata.tables["tenants"]
        users = Base.metadata.tables["users"]
        self.assertTrue(plans.c.name.unique)
        self.assertTrue(tenants.c.slug.unique)
        self.assertTrue(users.c.email.unique)
        self.assertTrue(users.c.email.nullable)

    def test_harga_plans_keputusan_penetrasi(self):
        by_name = {row[1]: row for row in PLANS_SEED}
        self.assertEqual(by_name["Starter"][2:], (5, 500, 249_000, 30))
        self.assertEqual(by_name["Growth"][2:], (20, 3000, 999_000, 90))
        self.assertEqual(by_name["Scale"][2:], (None, None, 1_990_000, 90))


class FakeResult:
    def __init__(self, values):
        self._values = values

    def scalars(self):
        return self

    def all(self):
        return self._values


class FakeSession:
    """Session palsu: simpan objek yang di-add, jawab query seed dari simpanan."""

    def __init__(self):
        self.added = []
        self.commits = 0

    async def execute(self, stmt):
        return FakeResult([o.id for o in self.added if isinstance(o, models.Plan)])

    async def get(self, model, pk):
        for obj in self.added:
            if isinstance(obj, model) and obj.id == pk:
                return obj
        return None

    def add(self, obj):
        self.added.append(obj)

    async def commit(self):
        self.commits += 1


class TestSeedIdempoten(unittest.TestCase):
    def test_seed_dua_kali_tidak_menambah(self):
        async def run():
            db = FakeSession()
            await seed_tenancy(db)
            first = list(db.added)
            await seed_tenancy(db)
            return db, first

        db, first = asyncio.run(run())
        self.assertEqual(len(first), 4)  # 3 plans + 1 tenant
        self.assertEqual(len(db.added), 4)
        tenant = [o for o in db.added if isinstance(o, models.Tenant)][0]
        self.assertEqual(tenant.id, DEFAULT_TENANT_ID)
        self.assertEqual(tenant.slug, "default")
        self.assertEqual(tenant.status, models.TenantStatus.ACTIVE)


if __name__ == "__main__":
    unittest.main()
