"""Unit test SaaS Tahap B langkah 4: job per tenant + RLS ketat.

RLS SQL-nya sendiri diuji live di DB test (Postgres); di sini pola
iterasi/context/trigger/ekspresi policy diuji murni.
"""
from __future__ import annotations

import asyncio
import importlib.util
import os
import sys
import unittest
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.database import (  # noqa: E402
    bypass_rls_context,
    get_bypass_context,
    get_tenant_context,
    reset_tenant_context,
    set_tenant_context,
    tenant_context,
)
from app.models import DEFAULT_TENANT_ID, DeviceStatus  # noqa: E402


class TestBypassContext(unittest.TestCase):
    def test_default_mati_dan_context_manager(self):
        self.assertFalse(get_bypass_context())
        with bypass_rls_context():
            self.assertTrue(get_bypass_context())
        self.assertFalse(get_bypass_context())

    def test_tenant_context_reset(self):
        tenant = uuid.uuid4()
        with tenant_context(tenant):
            self.assertEqual(get_tenant_context(), tenant)
        self.assertIsNone(get_tenant_context())


class TestFairQueueDuaTenant(unittest.TestCase):
    def test_interleave_dan_context_per_worker(self):
        from app.collector import scheduler

        tenant_a, tenant_b = uuid.uuid4(), uuid.uuid4()
        olts = {
            tenant_a: [uuid.uuid4() for _ in range(3)],
            tenant_b: [uuid.uuid4() for _ in range(2)],
        }
        seen: list[tuple[uuid.UUID, uuid.UUID, uuid.UUID | None]] = []

        class FakeResult:
            def __init__(self, rows):
                self._rows = rows

            def all(self):
                return [(r,) for r in self._rows]

        class FakeDB:
            async def execute(self, stmt):
                return FakeResult(olts[get_tenant_context()])

        class FakeSession:
            async def __aenter__(self):
                return FakeDB()

            async def __aexit__(self, *a):
                return False

        async def fake_poll(olt_id, tenant_id=None):
            seen.append((tenant_id, olt_id, get_tenant_context()))

        async def run():
            with patch.object(
                scheduler, "list_job_tenant_ids",
                AsyncMock(return_value=[tenant_a, tenant_b]),
            ), patch.object(
                scheduler, "async_session", lambda: FakeSession()
            ), patch.object(scheduler, "poll_olt", fake_poll):
                await scheduler._run_cycle()

        asyncio.run(run())
        # Semua OLT kedua tenant dicoba, context worker = tenant OLT-nya.
        self.assertEqual(len(seen), 5)
        for tenant_id, olt_id, ctx in seen:
            self.assertEqual(ctx, tenant_id)
            self.assertIn(olt_id, olts[tenant_id])
        # Urutan mulai antrean adil: dua pertama beda tenant.
        self.assertNotEqual(seen[0][0], seen[1][0])

    def test_state_path_bawaan_nama_lama(self):
        from app.collector.scheduler import _state_path

        self.assertEqual(
            _state_path("/x/state.json", DEFAULT_TENANT_ID), "/x/state.json"
        )
        other = uuid.uuid4()
        self.assertEqual(
            _state_path("/x/state.json", other),
            f"/x/state-{str(other)[:8]}.json",
        )


class TestTriggerTenantSendiri(unittest.TestCase):
    def test_pruning_trigger_tenant_b_bukan_403(self):
        from app.api import pruning

        tenant_b = uuid.uuid4()
        captured = {}

        async def fake_cycle(**kwargs):
            captured.update(kwargs)
            return {
                "run_id": str(uuid.uuid4()),
                "started_at": "2026-12-12T00:00:00+00:00",
                "finished_at": "2026-12-12T00:00:01+00:00",
                "status": "completed",
                "mode": "api",
                "dry_run": True,
                "total_olts_checked": 0, "total_olts_skipped": 0,
                "total_candidates": 0, "total_deleted": 0,
                "total_updated": 0,
                "per_olt": [],
            }

        token = set_tenant_context(tenant_b)
        try:
            with patch.object(pruning, "run_pruning_cycle", fake_cycle):
                asyncio.run(pruning.dry_run_pruning(_=object(), olt_ids=None))
        finally:
            reset_tenant_context(token)
        self.assertEqual(captured["tenant_id"], tenant_b)

    def test_recon_trigger_tenant_b_bukan_403(self):
        from app.api import name_reconciliation as recon

        tenant_b = uuid.uuid4()
        captured = {}

        async def fake_cycle(**kwargs):
            captured.update(kwargs)
            return {
                "run_id": str(uuid.uuid4()),
                "started_at": "2026-12-12T00:00:00+00:00",
                "finished_at": "2026-12-12T00:00:01+00:00",
                "status": "completed",
                "mode": "api",
                "dry_run": True,
                "total_olts_checked": 0, "total_olts_skipped": 0,
                "total_candidates": 0, "total_deleted": 0,
                "total_updated": 0,
                "per_olt": [],
            }

        token = set_tenant_context(tenant_b)
        try:
            with patch.object(recon, "run_name_recon_cycle", fake_cycle):
                asyncio.run(recon.dry_run_name_recon(_=object(), olt_ids=None))
        finally:
            reset_tenant_context(token)
        self.assertEqual(captured["tenant_id"], tenant_b)


class TestEksklusiHanyaBawaan(unittest.TestCase):
    def _sraten_like(self):
        return SimpleNamespace(
            ip_address="10.0.1.22",
            name="OLT DIST SRATEN-KALIKOTES-NGINGAS",
            vendor="HSGQ-E04MID",
            status=DeviceStatus.OFFLINE,
            last_poll=datetime.now(timezone.utc),
            id=uuid.uuid4(),
        )

    def test_sraten_tenant_lain_tidak_dikecualikan(self):
        from app.services.onu_pruning import check_eligible

        with tenant_context(uuid.uuid4()):
            reason = check_eligible(self._sraten_like(), datetime.now(timezone.utc))
        self.assertNotIn("sraten", reason or "")

    def test_sraten_tenant_bawaan_tetap_dikecualikan(self):
        from app.services.onu_pruning import check_eligible

        with tenant_context(DEFAULT_TENANT_ID):
            reason = check_eligible(self._sraten_like(), datetime.now(timezone.utc))
        self.assertIn("sraten", reason or "")

    def test_lock_dan_backup_per_tenant(self):
        from app.services.onu_pruning import _backup_suffix, _lock_key

        now = datetime(2026, 12, 12, tzinfo=timezone.utc)
        self.assertEqual(_backup_suffix(now, DEFAULT_TENANT_ID), "20261212")
        other = uuid.uuid4()
        self.assertEqual(
            _backup_suffix(now, other), f"20261212_{str(other)[:8]}"
        )
        self.assertEqual(_lock_key(DEFAULT_TENANT_ID), 2026120301)
        self.assertNotEqual(_lock_key(other), 2026120301)


class TestAutoNamingSkipTenantLain(unittest.TestCase):
    def test_tanpa_snapshot_skip_aman(self):
        from app.services.auto_naming import (
            AutoNamingSettings,
            run_auto_naming_cycle,
        )

        result = asyncio.run(
            run_auto_naming_cycle(
                dry_run=True,
                settings=AutoNamingSettings(enabled=True),
                tenant_id=uuid.uuid4(),
            )
        )
        self.assertEqual(result["skipped"], "no-pppoe-snapshot")
        self.assertEqual(result["olts"], [])


class TestPolicyKetat(unittest.TestCase):
    def _migration(self):
        path = os.path.join(
            os.path.dirname(__file__), "..", "alembic", "versions",
            "20261212_d4e5f6a7b8c9_rls_strict.py",
        )
        spec = importlib.util.spec_from_file_location("mig_d4", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def test_ekspresi_ketat_fail_closed(self):
        mod = self._migration()
        # Ketat: bypass eksplisit ATAU tenant cocok; context kosong tidak
        # lagi membuka semua (tidak ada cabang IS NULL/'' yang true).
        self.assertIn("app.bypass_rls", mod.STRICT_EXPR)
        self.assertIn("NULLIF(current_setting('app.tenant_id'", mod.STRICT_EXPR)
        self.assertNotIn("IS NULL", mod.STRICT_EXPR)
        # Downgrade balik longgar tanpa bypass.
        self.assertNotIn("bypass", mod.LOOSE_EXPR)
        self.assertEqual(len(mod.TENANT_TABLES), 24)
        self.assertEqual(mod.down_revision, "20261212_c3d4e5f6a7b8")


if __name__ == "__main__":
    unittest.main()
