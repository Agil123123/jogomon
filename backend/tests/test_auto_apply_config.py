"""Unit test toggle auto-apply terjadwal (Settings -> Otomatisasi, 4 Des 2026).

Murni logika + fake session — tidak ada akses jaringan/device/DB nyata.

Kasus yang diuji:
- env_flag (pure): "1"/"true"/"TRUE"/"yes"/"on"/"  true  " -> True;
  "0"/"false"/"no"/"off"/"" -> False; tidak disetel -> default.
- get_or_create_config (fake session):
  * baris belum ada + env true -> baris dibuat true (seed).
  * baris belum ada + env tidak disetel -> baris dibuat false (default).
  * baris sudah ada -> dikembalikan apa adanya (env diabaikan).
- get_effective_config: dict dengan kedua kunci + updated_at.
- get_effective_auto_apply: kunci tidak dikenal -> False; DB error ->
  False (fail-closed, dry-run).
- resolve_auto_apply (session sendiri): DB bisa dibaca -> nilai DB;
  session gagal dibuka -> fallback (False).
- API settings (fake session): GET mengembalikan nilai efektif + run
  terakhir (None bila belum pernah jalan); PUT merge partial (hanya
  field yang dikirim berubah), validasi bool (nilai non-bool ditolak
  pydantic).
- Scheduler _auto_apply_enabled (async_session dipatch): DB mengembalikan
  True -> True; DB error -> False (fail-closed).

Test ini GAGAL di kode lama (modul app.services.auto_apply_config tidak
ada -> ImportError; endpoint /settings/auto-apply tidak ada) dan LOLOS
di kode baru.

Jalankan dari /opt/jogomon/backend:
    .venv/bin/python tests/test_auto_apply_config.py
atau:
    .venv/bin/python -m unittest tests.test_auto_apply_config
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest
import uuid
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.models import AutoApplyConfig  # noqa: E402
from app.schemas import AutoApplyConfigUpdate  # noqa: E402
from app.services import auto_apply_config as aac  # noqa: E402

UTC = timezone.utc


# ---------------------------------------------------------------------------
# Fake session (mimik AsyncSession secukupnya untuk service + API handler)
# ---------------------------------------------------------------------------
class _FakeResult:
    def __init__(self, value):
        self._value = value

    def scalar_one_or_none(self):
        return self._value


class _FakeSession:
    """execute() dispatch berdasarkan nama tabel di str(statement)."""

    def __init__(self, by_table: dict | None = None, raise_on_execute: Exception | None = None):
        self.by_table = by_table or {}
        self.raise_on_execute = raise_on_execute
        self.added: list = []
        self.commits = 0
        self.refreshes = 0

    async def execute(self, stmt):
        if self.raise_on_execute is not None:
            raise self.raise_on_execute
        text = str(stmt)
        for table, value in self.by_table.items():
            if table in text:
                return _FakeResult(value)
        return _FakeResult(None)

    def add(self, row):
        self.added.append(row)

    async def commit(self):
        self.commits += 1

    async def refresh(self, row):
        self.refreshes += 1


class _FakeSessionCM:
    """async context manager untuk patch async_session()."""

    def __init__(self, session):
        self.session = session

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, *exc):
        return False


def _run(coro):
    return asyncio.run(coro)


def _row(name_recon: bool = False, pruning: bool = False) -> AutoApplyConfig:
    row = AutoApplyConfig()
    row.id = uuid.uuid4()
    row.name_recon_auto_apply = name_recon
    row.pruning_auto_apply = pruning
    row.created_at = datetime.now(UTC)
    row.updated_at = datetime.now(UTC)
    return row


class TestEnvFlag(unittest.TestCase):
    def test_truthy(self):
        for v in ("1", "true", "TRUE", "True", "yes", "YES", "on", "ON", "  true  "):
            with self.subTest(v=v):
                with patch.dict(os.environ, {"X_FLAG": v}):
                    self.assertTrue(aac.env_flag("X_FLAG", False))

    def test_falsy(self):
        for v in ("0", "false", "FALSE", "no", "off", "", "  "):
            with self.subTest(v=v):
                with patch.dict(os.environ, {"X_FLAG": v}):
                    self.assertFalse(aac.env_flag("X_FLAG", True))

    def test_unset_uses_default(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("X_FLAG", None)
            self.assertFalse(aac.env_flag("X_FLAG", False))
            self.assertTrue(aac.env_flag("X_FLAG", True))


class TestGetOrCreate(unittest.TestCase):
    def test_seed_from_env_true(self):
        env = {
            "ONU_NAME_RECON_AUTO_APPLY": "true",
            "ONU_PRUNE_AUTO_APPLY": "true",
        }
        with patch.dict(os.environ, env):
            db = _FakeSession()
            row = _run(aac.get_or_create_config(db))
        self.assertTrue(row.name_recon_auto_apply)
        self.assertTrue(row.pruning_auto_apply)
        self.assertEqual(len(db.added), 1)
        self.assertEqual(db.commits, 1)

    def test_seed_default_false_when_env_unset(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ONU_NAME_RECON_AUTO_APPLY", None)
            os.environ.pop("ONU_PRUNE_AUTO_APPLY", None)
            db = _FakeSession()
            row = _run(aac.get_or_create_config(db))
        self.assertFalse(row.name_recon_auto_apply)
        self.assertFalse(row.pruning_auto_apply)

    def test_seed_mixed(self):
        env = {
            "ONU_NAME_RECON_AUTO_APPLY": "1",
            "ONU_PRUNE_AUTO_APPLY": "false",
        }
        with patch.dict(os.environ, env):
            db = _FakeSession()
            row = _run(aac.get_or_create_config(db))
        self.assertTrue(row.name_recon_auto_apply)
        self.assertFalse(row.pruning_auto_apply)

    def test_existing_row_returned_unchanged(self):
        existing = _row(name_recon=True, pruning=False)
        env = {
            "ONU_NAME_RECON_AUTO_APPLY": "false",
            "ONU_PRUNE_AUTO_APPLY": "true",
        }
        with patch.dict(os.environ, env):
            db = _FakeSession({"auto_apply_config": existing})
            row = _run(aac.get_or_create_config(db))
        self.assertIs(row, existing)
        self.assertTrue(row.name_recon_auto_apply)
        self.assertFalse(row.pruning_auto_apply)
        self.assertEqual(len(db.added), 0)
        self.assertEqual(db.commits, 0)


class TestEffective(unittest.TestCase):
    def test_get_effective_config(self):
        existing = _row(name_recon=True, pruning=True)
        db = _FakeSession({"auto_apply_config": existing})
        cfg = _run(aac.get_effective_config(db))
        self.assertEqual(cfg["name_recon"], True)
        self.assertEqual(cfg["pruning"], True)
        self.assertIn("updated_at", cfg)

    def test_unknown_key_is_false(self):
        db = _FakeSession({"auto_apply_config": _row(True, True)})
        self.assertFalse(_run(aac.get_effective_auto_apply(db, "bogus")))

    def test_db_error_is_fail_closed_false(self):
        db = _FakeSession(raise_on_execute=RuntimeError("db down"))
        self.assertFalse(_run(aac.get_effective_auto_apply(db, "name_recon")))
        self.assertFalse(_run(aac.get_effective_auto_apply(db, "pruning")))

    def test_resolve_auto_apply_reads_db(self):
        existing = _row(name_recon=True, pruning=False)
        db = _FakeSession({"auto_apply_config": existing})
        with patch.object(aac, "async_session", lambda: _FakeSessionCM(db)):
            self.assertTrue(_run(aac.resolve_auto_apply("name_recon")))
            self.assertFalse(_run(aac.resolve_auto_apply("pruning")))

    def test_resolve_auto_apply_fallback_on_session_error(self):
        def _boom():
            raise RuntimeError("cannot connect")

        with patch.object(aac, "async_session", _boom):
            self.assertFalse(_run(aac.resolve_auto_apply("name_recon")))
            self.assertTrue(_run(aac.resolve_auto_apply("name_recon", fallback=True)))


class TestApiHandlers(unittest.TestCase):
    def setUp(self):
        # Handler settings sekarang tenant-scoped (langkah 3): pasang
        # context tenant bawaan seperti get_current_user di request asli.
        from app.database import set_tenant_context
        from app.models import DEFAULT_TENANT_ID

        self._ctx = set_tenant_context(DEFAULT_TENANT_ID)

    def tearDown(self):
        from app.database import reset_tenant_context

        reset_tenant_context(self._ctx)

    def test_read_returns_effective_plus_last_runs_none(self):
        from app.api import settings as settings_api

        existing = _row(name_recon=True, pruning=False)
        db = _FakeSession({"auto_apply_config": existing})
        out = _run(settings_api.read_auto_apply(db=db, _=None))
        self.assertTrue(out.name_recon_auto_apply)
        self.assertFalse(out.pruning_auto_apply)
        self.assertIsNone(out.last_name_recon_run)
        self.assertIsNone(out.last_pruning_run)

    def test_read_returns_last_runs(self):
        from app.api import settings as settings_api

        existing = _row(name_recon=True, pruning=True)
        recon_run = type(
            "R",
            (),
            {
                "id": uuid.uuid4(),
                "started_at": datetime.now(UTC),
                "finished_at": datetime.now(UTC),
                "dry_run": False,
                "status": "completed",
                "total_updated": 857,
                "total_candidates": 857,
                "error": None,
            },
        )()
        db = _FakeSession(
            {
                "auto_apply_config": existing,
                "onu_name_recon_runs": recon_run,
                "onu_pruning_runs": None,
            }
        )
        out = _run(settings_api.read_auto_apply(db=db, _=None))
        self.assertIsNotNone(out.last_name_recon_run)
        self.assertEqual(out.last_name_recon_run.total_updated, 857)
        self.assertFalse(out.last_name_recon_run.dry_run)
        self.assertIsNone(out.last_pruning_run)

    def test_update_merges_partial(self):
        from app.api import settings as settings_api

        existing = _row(name_recon=True, pruning=True)
        db = _FakeSession({"auto_apply_config": existing})
        out = _run(
            settings_api.update_auto_apply(
                db=db, _=None, payload=AutoApplyConfigUpdate(pruning_auto_apply=False)
            )
        )
        # Hanya pruning yang diubah; name_recon tetap True.
        self.assertTrue(out.name_recon_auto_apply)
        self.assertFalse(out.pruning_auto_apply)
        self.assertEqual(db.commits, 1)

    def test_update_validates_bool(self):
        with self.assertRaises(Exception):
            AutoApplyConfigUpdate(name_recon_auto_apply="bukan-bool")  # type: ignore[arg-type]


class TestSchedulerHelper(unittest.TestCase):
    def test_auto_apply_enabled_true_from_db(self):
        from app.collector import scheduler

        existing = _row(name_recon=True, pruning=False)
        db = _FakeSession({"auto_apply_config": existing})
        with patch.object(
            scheduler, "async_session", lambda: _FakeSessionCM(db)
        ):
            self.assertTrue(_run(scheduler._auto_apply_enabled("name_recon")))
            self.assertFalse(_run(scheduler._auto_apply_enabled("pruning")))

    def test_auto_apply_enabled_false_on_db_error(self):
        from app.collector import scheduler

        def _boom():
            raise RuntimeError("db down")

        with patch.object(scheduler, "async_session", _boom):
            self.assertFalse(_run(scheduler._auto_apply_enabled("name_recon")))
            self.assertFalse(_run(scheduler._auto_apply_enabled("pruning")))


if __name__ == "__main__":
    unittest.main()
