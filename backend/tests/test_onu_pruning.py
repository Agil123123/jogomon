"""Unit test pruning ONU otomatis (baris stale).

Murni logika + mock — tidak ada akses jaringan/device/DB di sini.
Satu-satunya yang menyentuh "DB" adalah fake session (MagicMock) untuk
membuktikan dry-run TIDAK PERNAH mengeksekusi DELETE.

Kasus yang diuji:
- find_candidates: hadir di snapshot -> bukan kandidat; hilang + last_seen
  lama -> kandidat; hilang + last_seen baru -> bukan; hilang + last_seen NULL
  + created_at lama -> kandidat; hilang + last_seen NULL + created_at baru
  -> bukan; PON tidak ada di snapshot -> kandidat; tanpa penanda waktu ->
  bukan (jangan tebak).
- live_onu_keys: membangun set (slot, port, onu_id).
- check_eligible: Sraten ditolak; OLT offline ditolak; last_poll NULL / basi
  ditolak; OLT sehat -> layak.
- _is_degenerate_snapshot: ambang 50% (snapshot kecil -> degenerat).
- Dry-run: run_cycle(dry_run=True) TIDAK PERNAH memanggil backup_and_delete
  dan TIDAK mengeksekusi DELETE / INSERT backup (fake session mencatat).
- backup_and_delete([]) -> (0, []) tanpa menyentuh DB.

Jalankan dari /opt/jogomon/backend:
    .venv/bin/python tests/test_onu_pruning.py
atau:
    .venv/bin/python -m unittest tests.test_onu_pruning
"""
from __future__ import annotations

import sys
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.collector.base import OLTSnapshot, ONUData, PONData  # noqa: E402
from app.collector.scheduler import _is_degenerate_snapshot  # noqa: E402
from app.models import OLT, DeviceStatus  # noqa: E402
from app.services import onu_pruning as prune  # noqa: E402

UTC = timezone.utc


def _now() -> datetime:
    return datetime.now(UTC)


def _olt(**kw) -> OLT:
    o = OLT()
    o.id = kw.get("id", uuid.uuid4())
    o.name = kw.get("name", "OLT TEST")
    o.ip_address = kw.get("ip_address", "10.0.0.1")
    o.status = kw.get("status", DeviceStatus.ONLINE)
    o.last_poll = kw.get("last_poll", _now())
    return o


def _row(onu_id: int, slot: int = 0, port: int = 1, **kw) -> dict:
    return {
        "id": kw.get("id", uuid.uuid4()),
        "slot": slot,
        "port": port,
        "onu_id": onu_id,
        "name": kw.get("name", f"ONU{port:02d}/{onu_id:02d}"),
        "status": kw.get("status", "online"),
        "last_seen": kw.get("last_seen", _now() - timedelta(days=2)),
        "created_at": kw.get("created_at", _now() - timedelta(days=30)),
    }


def _snap(pairs: list[tuple[int, int, int]]) -> OLTSnapshot:
    """Bangun snapshot dari daftar (slot, port, onu_id)."""
    from app.collector.base import PollingProtocol

    pons: dict[tuple[int, int], PONData] = {}
    for slot, port, onu_id in pairs:
        pons.setdefault((slot, port), PONData(slot=slot, port=port))
        pons[(slot, port)].onus.append(ONUData(onu_id=onu_id))
    return OLTSnapshot(protocol=PollingProtocol.SSH, reachable=True,
                       pons=list(pons.values()))


class TestLiveOnuKeys(unittest.TestCase):
    def test_membangun_set(self):
        snap = _snap([(0, 1, 1), (0, 1, 2), (0, 2, 1)])
        self.assertEqual(
            prune.live_onu_keys(snap), {(0, 1, 1), (0, 1, 2), (0, 2, 1)}
        )

    def test_snapshot_kosong(self):
        snap = _snap([])
        self.assertEqual(prune.live_onu_keys(snap), set())


class TestFindCandidates(unittest.TestCase):
    def setUp(self):
        self.olt_id = uuid.uuid4()
        self.now = _now()

    def _find(self, rows, live, threshold=1.0):
        return prune.find_candidates(
            rows, live, olt_id=self.olt_id, olt_name="OLT TEST",
            threshold_hours=threshold, now=self.now,
        )

    def test_hadir_di_snapshot_bukan_kandidat(self):
        rows = [_row(1), _row(2)]
        live = {(0, 1, 1), (0, 1, 2)}
        self.assertEqual(self._find(rows, live), [])

    def test_hilang_last_seen_lama_jadi_kandidat(self):
        rows = [_row(1), _row(2, last_seen=_now() - timedelta(hours=5))]
        live = {(0, 1, 1)}
        out = self._find(rows, live)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].onu_number, 2)
        self.assertEqual(out[0].pon_label, "0/1")

    def test_hilang_last_seen_baru_bukan_kandidat(self):
        # Baru hilang 10 menit lalu (< ambang 1 jam) — tunggu dulu.
        rows = [_row(2, last_seen=_now() - timedelta(minutes=10))]
        live = {(0, 1, 1)}
        self.assertEqual(self._find(rows, live), [])

    def test_hilang_last_seen_null_created_lama_jadi_kandidat(self):
        rows = [_row(29, slot=26, port=11, last_seen=None,
                     created_at=_now() - timedelta(days=10))]
        live = {(0, 1, 1)}
        out = self._find(rows, live)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].pon_label, "26/11")

    def test_hilang_last_seen_null_created_baru_bukan_kandidat(self):
        rows = [_row(5, last_seen=None, created_at=_now() - timedelta(minutes=5))]
        live = {(0, 1, 1)}
        self.assertEqual(self._find(rows, live), [])

    def test_tanpa_penanda_waktu_bukan_kandidat(self):
        rows = [_row(5, last_seen=None, created_at=None)]
        live = {(0, 1, 1)}
        self.assertEqual(self._find(rows, live), [])

    def test_pon_tidak_ada_di_snapshot(self):
        # PON 12 (slot 26) tidak ada di snapshot sama sekali — barisnya
        # kandidat (kasus nyata Bulus PON 12 ONU 1).
        rows = [_row(1, slot=26, port=12, last_seen=_now() - timedelta(days=3))]
        live = {(0, 1, 1), (0, 1, 2)}
        out = self._find(rows, live)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].pon_label, "26/12")

    def test_ambang_bisa_diubah(self):
        rows = [_row(2, last_seen=_now() - timedelta(hours=2))]
        live = {(0, 1, 1)}
        # Ambang 1 jam -> kandidat; ambang 24 jam -> belum.
        self.assertEqual(len(self._find(rows, live, threshold=1.0)), 1)
        self.assertEqual(len(self._find(rows, live, threshold=24.0)), 0)


class TestCheckEligible(unittest.TestCase):
    def test_olt_sehat_layak(self):
        self.assertIsNone(prune.check_eligible(_olt(), _now()))

    def test_sraten_ditolak(self):
        o = _olt(ip_address="10.0.1.22", name="OLT DIST SRATEN-KALIKOTES-NGINGAS")
        self.assertIn("sraten", prune.check_eligible(o, _now()))

    def test_sraten_nama_saja_ditolak(self):
        o = _olt(name="OLT DIST SRATEN-KALIKOTES-NGINGAS")
        self.assertIn("sraten", prune.check_eligible(o, _now()))

    def test_offline_ditolak(self):
        o = _olt(status=DeviceStatus.OFFLINE)
        self.assertIn("bukan online", prune.check_eligible(o, _now()))

    def test_last_poll_null_ditolak(self):
        o = _olt(last_poll=None)
        self.assertIn("last_poll NULL", prune.check_eligible(o, _now()))

    def test_last_poll_basi_ditolak(self):
        o = _olt(last_poll=_now() - timedelta(hours=2))
        self.assertIn("menit lalu", prune.check_eligible(o, _now()))

    def test_last_poll_fresh_diterima(self):
        o = _olt(last_poll=_now() - timedelta(minutes=10))
        self.assertIsNone(prune.check_eligible(o, _now()))


class TestDegenerate(unittest.TestCase):
    def test_snapshot_normal_bukan_degenerat(self):
        self.assertFalse(_is_degenerate_snapshot(4, 165, 4, 181))

    def test_snapshot_kecil_degenerat(self):
        # Gumulan 26 Nov: 1 ONU dari normal 145.
        self.assertTrue(_is_degenerate_snapshot(1, 1, 4, 145))

    def test_pon_hilang_separuh_degenerat(self):
        self.assertTrue(_is_degenerate_snapshot(1, 100, 4, 165))

    def test_olt_baru_db_kosong_bukan_degenerat(self):
        self.assertFalse(_is_degenerate_snapshot(0, 0, 0, 0))

    def test_wrapper_pruning(self):
        snap = _snap([(0, 1, i) for i in range(1, 4)])
        self.assertTrue(prune.is_degenerate(snap, 4, 165))
        snap2 = _snap([(0, p, i) for p in (1, 2, 3, 4) for i in range(1, 42)])
        self.assertFalse(prune.is_degenerate(snap2, 4, 165))


class TestBackupAndDeleteEmpty(unittest.TestCase):
    def test_tanpa_kandidat_tidak_menyentuh_db(self):
        db = mock.AsyncMock()
        import asyncio

        n, ids = asyncio.run(
            prune.backup_and_delete(
                db, run_id=uuid.uuid4(), olt_id=uuid.uuid4(), candidates=[],
                onu_backup_table="onus_prune_backup_20261203",
                alarm_backup_table="alarms_prune_backup_20261203",
                max_per_olt=20,
            )
        )
        self.assertEqual((n, ids), (0, []))
        db.execute.assert_not_called()
        db.add.assert_not_called()


class TestBackupSuffix(unittest.TestCase):
    def test_format_tanggal(self):
        dt = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)
        self.assertEqual(prune._backup_suffix(dt), "20261203")


class TestDryRunNeverDeletes(unittest.TestCase):
    """Bukti keamanan utama: dry-run tidak pernah DELETE / INSERT backup."""

    def _fake_session(self, olts, db_rows_by_olt):
        # MagicMock (sinkron) untuk session; metode async dijadikan AsyncMock.
        # `flush` mengisi id run (meniru server_default gen_random_uuid).
        from app.models import OnuPruningRun

        db = mock.MagicMock()
        executed: list[str] = []
        db._executed = executed
        added: list[object] = []

        def _add(obj):
            added.append(obj)

        async def _flush():
            for obj in added:
                if isinstance(obj, OnuPruningRun) and getattr(obj, "id", None) is None:
                    obj.id = uuid.uuid4()

        async def _commit():
            return None

        async def _rollback():
            return None

        async def _refresh(olt_):
            return None

        async def fake_execute(stmt, *args, **kwargs):
            # Catat statement apa pun yang dieksekusi (untuk audit).
            try:
                executed.append(str(stmt))
            except Exception:
                executed.append("?")
            res = mock.MagicMock()
            s = str(stmt)
            if "FROM olts" in s:
                res.scalars.return_value.all.return_value = olts
            return res

        db.add.side_effect = _add
        db.flush.side_effect = _flush
        db.commit.side_effect = _commit
        db.rollback.side_effect = _rollback
        db.refresh.side_effect = _refresh
        db.execute.side_effect = fake_execute
        return db

    def test_dry_run_tidak_delete(self):
        import asyncio

        olt = _olt(name="OLT BULUS ARAH AYAM PUTIH")
        # DB punya 3 baris; snapshot live hanya 2 -> 1 kandidat (last_seen lama).
        rows = [
            {"id": uuid.uuid4(), "slot": 0, "port": 1, "onu_id": 1,
             "name": "A", "status": "online",
             "last_seen": _now() - timedelta(minutes=2),
             "created_at": _now() - timedelta(days=30)},
            {"id": uuid.uuid4(), "slot": 0, "port": 1, "onu_id": 2,
             "name": "B", "status": "online",
             "last_seen": _now() - timedelta(minutes=2),
             "created_at": _now() - timedelta(days=30)},
            {"id": uuid.uuid4(), "slot": 0, "port": 1, "onu_id": 3,
             "name": "C", "status": "offline",
             "last_seen": _now() - timedelta(days=5),
             "created_at": _now() - timedelta(days=30)},
        ]
        snap = _snap([(0, 1, 1), (0, 1, 2)])
        db = self._fake_session([olt], {str(olt.id): rows})

        # Patch _load_db_onu_rows supaya memakai baris di atas (bypass SQL),
        # dan patch fetch_live_snapshot supaya tidak menyentuh perangkat.
        async def fake_load(db_, olt_id):
            return [
                {"id": r["id"], "slot": r["slot"], "port": r["port"],
                 "onu_id": r["onu_id"], "name": r["name"],
                 "status": r["status"], "last_seen": r["last_seen"],
                 "created_at": r["created_at"]}
                for r in rows
            ]

        async def fake_fetch(olt_):
            return snap

        with mock.patch.object(
            prune, "_load_db_onu_rows", side_effect=fake_load
        ), mock.patch.object(
            prune, "fetch_live_snapshot", side_effect=fake_fetch
        ), mock.patch.object(
            prune, "backup_and_delete",
            side_effect=AssertionError("backup_and_delete tidak boleh dipanggil di dry-run"),
        ):
            summary = asyncio.run(
                prune.run_cycle(db, dry_run=True, mode="test")
            )
        self.assertEqual(summary.total_candidates, 1)
        self.assertEqual(summary.total_deleted, 0)
        self.assertEqual(summary.per_olt[0].status, "checked")
        # Tidak ada statement DELETE / INSERT backup yang dieksekusi.
        # (Cek awal statement — bukan substring, karena kolom TOTAL_DELETED
        # mengandung kata "DELETE" padahal itu UPDATE run record.)
        stmts = [s.strip().upper() for s in db._executed]
        self.assertFalse(
            any(s.startswith("DELETE") for s in stmts),
            f"dry-run mengeksekusi DELETE: {db._executed}",
        )
        self.assertFalse(
            any("PRUNE_BACKUP" in s for s in stmts),
            f"dry-run menyentuh tabel backup: {db._executed}",
        )


class TestRunCycleMissingGreenlet(unittest.TestCase):
    """Reproduksi insiden run 76620b1d (3 Des 2026).

    Skenario: apply (dry_run=False) 2 OLT. OLT-A punya kandidat ONU yang
    menempel alarm + riwayat optik besar; DELETE-nya timeout (QueryCanceled)
    -> rollback meng-expire objek ORM `olt` yang sudah dimuat sekali di awal
    run. OLT-B kemudian mengakses `olt.name` yang sudah expired -> SQLAlchemy
    async melempar MissingGreenlet.

    KODE LAMA: baris `OltPruneResult(olt_id=olt.id, olt_name=olt.name, ...)`
    ada DI LUAR try per-OLT, jadi MissingGreenlet merambat ke outer except
    dan menggagalkan SELURUH run (4 OLT tidak terproses, status failed).

    KODE BARU: konstruksi result + akses `olt.name` DI DALAM try, dan
    except handler memakai variabel lokal `olt_name` (bukan `olt.name`).
    MissingGreenlet hanya menandai OLT-B error; run selesai dan
    `summary.error` tetap None.
    """

    def _expiring_olt(self, name, **kw):
        from sqlalchemy.exc import MissingGreenlet

        class _ExpiringOlt:
            def __init__(self, nm):
                self.id = kw.get("id", uuid.uuid4())
                self._name = nm
                self._expired = False
                self.ip_address = kw.get("ip_address", "10.0.0.1")
                self.status = kw.get("status", DeviceStatus.ONLINE)
                self.last_poll = kw.get("last_poll", _now())

            @property
            def name(self):
                if self._expired:
                    raise MissingGreenlet(
                        "greenlet_spawn has not been called; can't call "
                        "await_only() here. Was IO attempted in an "
                        "unexpected place?"
                    )
                return self._name

            @name.setter
            def name(self, value):
                self._name = value

            def expire(self):
                self._expired = True

        return _ExpiringOlt(name)

    def test_apply_tetap_selesai_setelah_timeout_dan_expired_olt(self):
        import asyncio

        # Timeout statement asyncpg dibungkus SQLAlchemy jadi OperationalError
        # (tidak ada sqlalchemy.exc.QueryCanceledError).
        from sqlalchemy.exc import OperationalError

        olt_a = self._expiring_olt("OLT-A DANGURAN", ip_address="10.2.1.2")
        olt_b = self._expiring_olt("OLT-B GANTIWARNO", ip_address="10.2.1.3")
        olts = [olt_a, olt_b]

        # Tiap OLT: DB punya 3 baris, snapshot live hanya 2 -> 1 kandidat.
        def _rows():
            return [
                _row(1, last_seen=_now() - timedelta(minutes=2)),
                _row(2, last_seen=_now() - timedelta(minutes=2)),
                _row(3, status="offline",
                     last_seen=_now() - timedelta(days=5)),
            ]

        snap = _snap([(0, 1, 1), (0, 1, 2)])
        db = mock.MagicMock()
        executed: list[str] = []
        added: list[object] = []

        async def _flush():
            from app.models import OnuPruningRun

            for obj in added:
                if isinstance(obj, OnuPruningRun) and getattr(obj, "id", None) is None:
                    obj.id = uuid.uuid4()

        async def _commit():
            return None

        async def _rollback():
            # Meniru efek rollback setelah DELETE timeout: objek ORM yang
            # sudah dimuat di-expire -> akses atribut berikutnya MissingGreenlet.
            olt_b.expire()
            return None

        async def _refresh(olt_):
            # run_cycle memanggil db.refresh(olt) di awal tiap iterasi untuk
            # menyegarkan atribut ORM pasca-rollback. Di test ini refresh
            # adalah no-op (objek _ExpiringOlt tidak benar-benar di-refresh),
            # tapi TIDAK me-reset flag expired — supaya simulasi tetap jalan.
            return None

        async def fake_execute(stmt, *args, **kwargs):
            try:
                executed.append(str(stmt))
            except Exception:
                executed.append("?")
            res = mock.MagicMock()
            s = str(stmt)
            if "FROM olts" in s:
                res.scalars.return_value.all.return_value = olts
            return res

        db.add.side_effect = lambda obj: added.append(obj)
        db.flush.side_effect = _flush
        db.commit.side_effect = _commit
        db.rollback.side_effect = _rollback
        db.refresh.side_effect = _refresh
        db.execute.side_effect = fake_execute

        async def fake_load(db_, olt_id):
            return _rows()

        async def fake_fetch(olt_):
            return snap

        async def fake_ensure(db_, suffix):
            return ("onus_prune_backup_test", "alarms_prune_backup_test")

        async def fake_delete(db_, **kw):
            # OLT-A: DELETE timeout (kasus Danguran — cascade 135 ribu baris
            # riwayat optik menabrak statement_timeout 60 dtk).
            if kw.get("olt_id") == olt_a.id:
                raise OperationalError(
                    "DELETE FROM onus WHERE onus.id IN (...)",
                    None,
                    Exception("canceling statement due to statement timeout"),
                )
            return (1, ["00000000-0000-0000-0000-000000000001"])

        with mock.patch.object(prune, "_load_db_onu_rows", side_effect=fake_load), \
                mock.patch.object(prune, "fetch_live_snapshot", side_effect=fake_fetch), \
                mock.patch.object(prune, "ensure_backup_tables", side_effect=fake_ensure), \
                mock.patch.object(prune, "backup_and_delete", side_effect=fake_delete):
            summary = asyncio.run(prune.run_cycle(db, dry_run=False, mode="test"))

        # Run TIDAK gagal total — MissingGreenlet di OLT-B ditangkap per-OLT.
        self.assertIsNone(summary.error, f"run gagal total: {summary.error}")
        # Kedua OLT tetap diproses (tidak berhenti di OLT-A).
        self.assertEqual(len(summary.per_olt), 2)
        self.assertEqual(summary.per_olt[0].status, "error")
        self.assertIn("OperationalError", summary.per_olt[0].error)
        self.assertEqual(summary.per_olt[1].status, "error")
        self.assertIn("MissingGreenlet", summary.per_olt[1].error)


if __name__ == "__main__":
    unittest.main()
