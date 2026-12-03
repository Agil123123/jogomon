"""Unit test pruning ONU otomatis (baris stale) — SEKALI JALAN (4 Des 2026).

Murni logika + mock — tidak ada akses jaringan/device/DB di sini.
Satu-satunya yang menyentuh "DB" adalah fake session (MagicMock) untuk
membuktikan dry-run TIDAK PERNAH mengeksekusi DELETE.

Kasus yang diuji:
- find_candidates (DB-based, via last_seen_live): last_seen_live lama ->
  kandidat; last_seen_live fresh -> bukan; last_seen_live NULL + created_at
  lama -> kandidat; last_seen_live NULL + created_at baru -> bukan; tanpa
  penanda waktu -> bukan (jangan tebak); ambang bisa diubah.
- last_seen_live marking (poller): _onu_conflict_set SELALU menandai
  last_seen_live (online, offline, UNKNOWN); _upsert_onu menulisnya di
  INSERT + SET clause.
- check_snapshot_health (guard degenerat DB-based): terlihat di poll
  terakhir >= 50% DB -> layak; < 50% -> skip; DB kosong -> layak;
  last_poll NULL -> skip.
- check_eligible: Sraten ditolak; OLT offline ditolak; last_poll NULL / basi
  ditolak; OLT sehat -> layak.
- Dry-run: run_cycle(dry_run=True) TIDAK PERNAH memanggil backup_and_delete
  dan TIDAK mengeksekusi DELETE / INSERT backup (fake session mencatat).
- backup_and_delete([]) -> (0, []) tanpa menyentuh DB.
- PON hantu (bug #2, 4 Des 2026): find_pon_ghosts — slot != 0 + total 0 +
  tanpa ONU -> kandidat; PON legit kosong slot 0 -> BUKAN; slot != 0 dengan
  ONU/total > 0 -> ditahan. backup_and_delete_pons([]) -> (0, []) tanpa DB;
  backup+delete+ Audit pon_ghost; dry-run melaporkan pon_candidates tanpa
  DELETE; apply menghapus + melaporkan total PON.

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

from app.collector.scheduler import _onu_conflict_set  # noqa: E402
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
        # Sekali jalan: penanda utama kandidat adalah last_seen_live.
        # Default "lama" (2 hari) supaya _row lama yang mengandalkan
        # last_seen tetap berperilaku sebagai kandidat bila last_seen_live
        # tidak di-override — test yang butuh "fresh" harus set eksplisit.
        "last_seen_live": kw.get("last_seen_live", _now() - timedelta(days=2)),
        "created_at": kw.get("created_at", _now() - timedelta(days=30)),
    }


class TestLastSeenLiveMarking(unittest.TestCase):
    """Sekali jalan (4 Des 2026): poller menandai last_seen_live untuk
    SETIAP ONU di snapshot — tanpa syarat status (online, offline, UNKNOWN).
    Kehadiran di snapshot = terlihat live."""

    def _excluded(self):
        import types

        return types.SimpleNamespace(
            status="<status>",
            rx_power="<rx_power>",
            tx_power="<tx_power>",
            olt_rx_power="<olt_rx_power>",
            olt_tx_power="<olt_tx_power>",
            distance="<distance>",
            serial_number="<serial_number>",
            name="<name>",
            traffic_in_mbps="<traffic_in>",
            traffic_out_mbps="<traffic_out>",
            last_seen="<last_seen>",
            last_seen_live="<last_seen_live>",
        )

    def _onu(self, onu_id, status, **kw):
        from app.collector.base import ONUData

        return ONUData(onu_id=onu_id, status=status, **kw)

    def test_online_menandai_last_seen_live(self):
        o = self._onu(1, DeviceStatus.ONLINE)
        s = _onu_conflict_set(o, self._excluded())
        self.assertIn("last_seen_live", s)
        self.assertEqual(s["last_seen_live"], "<last_seen_live>")

    def test_offline_menandai_last_seen_live(self):
        # ONU offline-tapi-terdaftar ADA di snapshot -> tetap ditandai.
        o = self._onu(2, DeviceStatus.OFFLINE)
        s = _onu_conflict_set(o, self._excluded())
        self.assertIn("last_seen_live", s)

    def test_unknown_menandai_last_seen_live(self):
        # UNKNOWN pun ada di snapshot (punya data optik) -> tetap ditandai.
        o = self._onu(3, DeviceStatus.UNKNOWN)
        s = _onu_conflict_set(o, self._excluded())
        self.assertIn("last_seen_live", s)
        # Tapi status UNKNOWN tetap tidak menimpa status DB (bug #1).
        self.assertNotIn("status", s)

    def test_upsert_onu_menulis_last_seen_live_di_insert_dan_set(self):
        # Inspeksi SQL ter-compile: last_seen_live ada di VALUES INSERT
        # dan di ON CONFLICT DO UPDATE SET.
        import asyncio

        from sqlalchemy.dialects import postgresql

        from app.collector.scheduler import _upsert_onu

        class _FakeSession:
            def __init__(self):
                self.statements = []

            async def execute(self, stmt, *a, **kw):
                self.statements.append(stmt)
                res = mock.MagicMock()
                res.scalar_one.return_value = uuid.uuid4()
                return res

            def add(self, obj):
                pass

        async def _run():
            db = _FakeSession()
            pon_id = uuid.uuid4()
            o = self._onu(1, DeviceStatus.ONLINE)
            await _upsert_onu(db, pon_id, o, _now())
            return db.statements[0]

        stmt = asyncio.run(_run())
        sql = str(
            stmt.compile(
                dialect=postgresql.dialect(),
                compile_kwargs={"literal_binds": True},
            )
        )
        self.assertIn("last_seen_live", sql)


class TestFindCandidates(unittest.TestCase):
    """Kandidat dari DB via last_seen_live — TANPA fetch live."""

    def setUp(self):
        self.olt_id = uuid.uuid4()
        self.now = _now()

    def _find(self, rows, threshold=1.0):
        return prune.find_candidates(
            rows, olt_id=self.olt_id, olt_name="OLT TEST",
            threshold_hours=threshold, now=self.now,
        )

    def test_last_seen_live_lama_jadi_kandidat(self):
        rows = [_row(1, last_seen_live=_now() - timedelta(hours=5))]
        out = self._find(rows)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].onu_number, 1)
        self.assertEqual(out[0].pon_label, "0/1")

    def test_last_seen_live_fresh_bukan_kandidat(self):
        # Terlihat 2 menit lalu (di snapshot poll terakhir) — bukan kandidat,
        # walau last_seen-nya (terakhir ONLINE) sudah 2 hari lalu.
        rows = [_row(1, status="offline",
                     last_seen=_now() - timedelta(days=2),
                     last_seen_live=_now() - timedelta(minutes=2))]
        self.assertEqual(self._find(rows), [])

    def test_offline_tapi_terdaftar_bukan_kandidat(self):
        # Kasus kunci: ONU offline tapi masih terdaftar ADA di snapshot
        # (sebagai offline) -> last_seen_live fresh -> TIDAK dihapus.
        rows = [_row(2, status="offline",
                     last_seen=_now() - timedelta(days=5),
                     last_seen_live=_now() - timedelta(minutes=2))]
        self.assertEqual(self._find(rows), [])

    def test_last_seen_live_baru_bukan_kandidat(self):
        # Baru hilang 10 menit lalu (< ambang 1 jam) — tunggu dulu.
        rows = [_row(2, last_seen_live=_now() - timedelta(minutes=10))]
        self.assertEqual(self._find(rows), [])

    def test_last_seen_live_null_created_lama_jadi_kandidat(self):
        rows = [_row(29, slot=26, port=11, last_seen=None, last_seen_live=None,
                     created_at=_now() - timedelta(days=10))]
        out = self._find(rows)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].pon_label, "26/11")

    def test_last_seen_live_null_created_baru_bukan_kandidat(self):
        rows = [_row(5, last_seen=None, last_seen_live=None,
                     created_at=_now() - timedelta(minutes=5))]
        self.assertEqual(self._find(rows), [])

    def test_tanpa_penanda_waktu_bukan_kandidat(self):
        rows = [_row(5, last_seen=None, last_seen_live=None, created_at=None)]
        self.assertEqual(self._find(rows), [])

    def test_ambang_bisa_diubah(self):
        # last_seen_live 90 menit lalu: kandidat di ambang 1 jam,
        # bukan kandidat di ambang 2 jam.
        rows = [_row(7, last_seen_live=_now() - timedelta(minutes=90))]
        self.assertEqual(len(self._find(rows, threshold=1.0)), 1)
        self.assertEqual(self._find(rows, threshold=2.0), [])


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


class TestSnapshotHealth(unittest.TestCase):
    """Guard degenerat DB-based (pengganti is_degenerate + fetch live).

    check_snapshot_health(db, olt_id, last_poll, now) -> (skip_atau_None,
    terlihat_terakhir, total_db). Terlihat = last_seen_live >= last_poll
    - 5 mnt. Bila terlihat < 50% total -> poller mengembalikan snapshot
    parsial -> SKIP OLT itu.
    """

    def _fake_db(self, total, recent):
        # Fake session yang menjawab dua query COUNT (total lalu recent)
        # secara berurutan. Nilai dikembalikan lewat scalar_one().
        db = mock.MagicMock()
        calls = {"n": 0}
        values = [total, recent]

        async def fake_execute(stmt, *args, **kwargs):
            res = mock.MagicMock()
            idx = calls["n"]
            calls["n"] += 1
            res.scalar_one.return_value = values[idx]
            return res

        db.execute.side_effect = fake_execute
        return db

    def _check(self, total, recent, last_poll=None):
        import asyncio

        db = self._fake_db(total, recent)
        if last_poll is None:
            last_poll = _now() - timedelta(minutes=2)
        return asyncio.run(
            prune.check_snapshot_health(db, uuid.uuid4(), last_poll, _now())
        )

    def test_sehat_tidak_dilewati(self):
        # 145/145 terlihat di poll terakhir -> layak.
        skip, recent, total = self._check(145, 145)
        self.assertIsNone(skip)
        self.assertEqual((recent, total), (145, 145))

    def test_sebagian_kecil_hilang_tidak_dilewati(self):
        # 143/145 terlihat (2 stale) -> tetap layak, rasio 98%.
        skip, _, _ = self._check(145, 143)
        self.assertIsNone(skip)

    def test_snapshot_parsial_dilewati(self):
        # Kasus Gumulan 26 Nov 2026: 1/145 terlihat -> degenerat -> SKIP.
        skip, recent, total = self._check(145, 1)
        self.assertIsNotNone(skip)
        self.assertIn("tidak sehat", skip)
        self.assertEqual((recent, total), (1, 145))

    def test_tepat_setengah_tidak_dilewati(self):
        # 50% persis bukan degenerat (ambang < 50%).
        skip, _, _ = self._check(100, 50)
        self.assertIsNone(skip)

    def test_di_bawah_setengah_dilewati(self):
        skip, _, _ = self._check(100, 49)
        self.assertIsNotNone(skip)

    def test_db_kosong_tidak_dilewati(self):
        # OLT baru (total 0) tidak pernah dianggap degenerat.
        skip, recent, total = self._check(0, 0)
        self.assertIsNone(skip)
        self.assertEqual((recent, total), (0, 0))

    def test_last_poll_null_dilewati(self):
        import asyncio

        db = self._fake_db(10, 10)
        skip, _, _ = asyncio.run(
            prune.check_snapshot_health(db, uuid.uuid4(), None, _now())
        )
        self.assertIsNotNone(skip)
        self.assertIn("last_poll NULL", skip)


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
        # DB punya 3 baris; 2 terlihat di poll terakhir (last_seen_live
        # fresh), 1 tidak terlihat 5 hari -> 1 kandidat.
        rows = [
            {"id": uuid.uuid4(), "slot": 0, "port": 1, "onu_id": 1,
             "name": "A", "status": "online",
             "last_seen": _now() - timedelta(minutes=2),
             "last_seen_live": _now() - timedelta(minutes=2),
             "created_at": _now() - timedelta(days=30)},
            {"id": uuid.uuid4(), "slot": 0, "port": 1, "onu_id": 2,
             "name": "B", "status": "online",
             "last_seen": _now() - timedelta(minutes=2),
             "last_seen_live": _now() - timedelta(minutes=2),
             "created_at": _now() - timedelta(days=30)},
            {"id": uuid.uuid4(), "slot": 0, "port": 1, "onu_id": 3,
             "name": "C", "status": "offline",
             "last_seen": _now() - timedelta(days=5),
             "last_seen_live": _now() - timedelta(days=5),
             "created_at": _now() - timedelta(days=30)},
        ]
        db = self._fake_session([olt], {str(olt.id): rows})

        # Patch _load_db_onu_rows supaya memakai baris di atas (bypass SQL),
        # dan patch check_snapshot_health supaya tidak butuh query COUNT
        # (2 dari 3 terlihat -> sehat). TIDAK ADA fetch live di jalur ini.
        async def fake_load(db_, olt_id):
            return [
                {"id": r["id"], "slot": r["slot"], "port": r["port"],
                 "onu_id": r["onu_id"], "name": r["name"],
                 "status": r["status"], "last_seen": r["last_seen"],
                 "last_seen_live": r["last_seen_live"],
                 "created_at": r["created_at"]}
                for r in rows
            ]

        async def fake_health(db_, olt_id, last_poll, now):
            return (None, 2, 3)

        with mock.patch.object(
            prune, "_load_db_onu_rows", side_effect=fake_load
        ), mock.patch.object(
            prune, "check_snapshot_health", side_effect=fake_health
        ), mock.patch.object(
            prune, "backup_and_delete",
            side_effect=AssertionError("backup_and_delete tidak boleh dipanggil di dry-run"),
        ), mock.patch.object(
            prune, "backup_and_delete_pons",
            side_effect=AssertionError("backup_and_delete_pons tidak boleh dipanggil di dry-run"),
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

        # Tiap OLT: DB punya 3 baris; 2 terlihat di poll terakhir,
        # 1 tidak terlihat 5 hari -> 1 kandidat.
        def _rows():
            return [
                _row(1, last_seen=_now() - timedelta(minutes=2),
                     last_seen_live=_now() - timedelta(minutes=2)),
                _row(2, last_seen=_now() - timedelta(minutes=2),
                     last_seen_live=_now() - timedelta(minutes=2)),
                _row(3, status="offline",
                     last_seen=_now() - timedelta(days=5),
                     last_seen_live=_now() - timedelta(days=5)),
            ]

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

        async def fake_health(db_, olt_id, last_poll, now):
            return (None, 2, 3)

        async def fake_ensure(db_, suffix):
            return (
                "onus_prune_backup_test",
                "alarms_prune_backup_test",
                "pons_prune_backup_test",
            )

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
                mock.patch.object(prune, "check_snapshot_health", side_effect=fake_health), \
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


class TestPruneLockHelpers(unittest.TestCase):
    """#4 — advisory lock: acquire/release pada session yang sama."""

    def _fake_db_for_lock(self, scalar_value):
        db = mock.MagicMock()
        executed = []

        class _Res:
            def scalar(self):
                return scalar_value

        async def fake_execute(stmt, *args, **kwargs):
            executed.append(str(stmt))
            return _Res()

        db.execute.side_effect = fake_execute
        db._executed = executed
        return db

    def test_acquire_berhasil_bila_pg_try_advisory_lock_true(self):
        import asyncio

        db = self._fake_db_for_lock(True)
        self.assertTrue(asyncio.run(prune.try_acquire_prune_lock(db)))
        self.assertTrue(
            any("pg_try_advisory_lock" in s for s in db._executed),
            f"tidak ada query lock: {db._executed}",
        )

    def test_acquire_gagal_bila_pg_try_advisory_lock_false(self):
        import asyncio

        db = self._fake_db_for_lock(False)
        self.assertFalse(asyncio.run(prune.try_acquire_prune_lock(db)))

    def test_release_memanggil_pg_advisory_unlock(self):
        import asyncio

        db = self._fake_db_for_lock(True)
        asyncio.run(prune.release_prune_lock(db))
        self.assertTrue(
            any("pg_advisory_unlock" in s for s in db._executed),
            f"tidak ada query unlock: {db._executed}",
        )


class TestRunCycleLock(unittest.TestCase):
    """#4 — run_cycle menolak run kedua saat lock dipegang run lain."""

    def _fake_session_dry_run(self, olts):
        # Pola yang sama dengan TestDryRunNeverDeletes._fake_session.
        from app.models import OnuPruningRun

        db = mock.MagicMock()
        added: list[object] = []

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
            res = mock.MagicMock()
            if "FROM olts" in str(stmt):
                res.scalars.return_value.all.return_value = olts
            return res

        db.add.side_effect = lambda obj: added.append(obj)
        db.flush.side_effect = _flush
        db.commit.side_effect = _commit
        db.rollback.side_effect = _rollback
        db.refresh.side_effect = _refresh
        db.execute.side_effect = fake_execute
        db._added = added
        return db

    def test_lock_tidak_didapat_melempar_pruning_already_running(self):
        import asyncio

        from app.models import OnuPruningRun

        db = mock.MagicMock()
        running_id = uuid.uuid4()
        with mock.patch.object(
            prune, "try_acquire_prune_lock",
            new=mock.AsyncMock(return_value=False),
        ), mock.patch.object(
            prune, "_find_running_run_id",
            new=mock.AsyncMock(return_value=running_id),
        ):
            with self.assertRaises(prune.PruningAlreadyRunning) as cm:
                asyncio.run(prune.run_cycle(db, dry_run=True, mode="test"))
        self.assertEqual(cm.exception.running_run_id, running_id)
        # TIDAK ADA run record yang dibuat untuk run yang ditolak.
        db.add.assert_not_called()
        self.assertFalse(
            any(isinstance(o, OnuPruningRun) for o in []),
        )

    def test_lock_dipegang_selama_run_dan_dilepas_setelah_selesai(self):
        import asyncio

        olt = _olt(name="OLT TEST LOCK")
        rows = [
            _row(1, last_seen=_now() - timedelta(minutes=2),
                 last_seen_live=_now() - timedelta(minutes=2)),
            _row(2, last_seen=_now() - timedelta(minutes=2),
                 last_seen_live=_now() - timedelta(minutes=2)),
            _row(3, status="offline", last_seen=_now() - timedelta(days=5),
                 last_seen_live=_now() - timedelta(days=5)),
        ]
        db = self._fake_session_dry_run([olt])

        async def fake_load(db_, olt_id):
            return rows

        async def fake_health(db_, olt_id, last_poll, now):
            return (None, 2, 3)

        with mock.patch.object(
            prune, "_load_db_onu_rows", side_effect=fake_load
        ), mock.patch.object(
            prune, "check_snapshot_health", side_effect=fake_health
        ), mock.patch.object(
            prune, "try_acquire_prune_lock",
            wraps=prune.try_acquire_prune_lock,
        ) as mock_acq, mock.patch.object(
            prune, "release_prune_lock",
            wraps=prune.release_prune_lock,
        ) as mock_rel:
            summary = asyncio.run(prune.run_cycle(db, dry_run=True, mode="test"))
        self.assertIsNone(summary.error)
        self.assertEqual(summary.total_candidates, 1)
        mock_acq.assert_awaited_once()
        mock_rel.assert_awaited_once()

    def test_gagal_melepas_lock_tidak_menutupi_hasil_run(self):
        import asyncio

        olt = _olt(name="OLT TEST LOCK RELEASE")
        rows = [
            _row(1, last_seen=_now() - timedelta(minutes=2),
                 last_seen_live=_now() - timedelta(minutes=2)),
            _row(3, status="offline", last_seen=_now() - timedelta(days=5),
                 last_seen_live=_now() - timedelta(days=5)),
        ]
        db = self._fake_session_dry_run([olt])

        async def fake_load(db_, olt_id):
            return rows

        async def fake_health(db_, olt_id, last_poll, now):
            return (None, 1, 2)

        with mock.patch.object(
            prune, "_load_db_onu_rows", side_effect=fake_load
        ), mock.patch.object(
            prune, "check_snapshot_health", side_effect=fake_health
        ), mock.patch.object(
            prune, "try_acquire_prune_lock",
            new=mock.AsyncMock(return_value=True),
        ), mock.patch.object(
            prune, "release_prune_lock",
            new=mock.AsyncMock(side_effect=RuntimeError("koneksi putus")),
        ):
            # Release gagal (best-effort) — run tetap selesai normal.
            summary = asyncio.run(prune.run_cycle(db, dry_run=True, mode="test"))
        self.assertIsNone(summary.error)
        self.assertEqual(summary.total_candidates, 1)


class _FakeDeleteResult:
    """Hasil fake untuk DELETE ... RETURNING: scalars().all() = id terhapus."""

    def __init__(self, deleted_ids):
        self._deleted_ids = deleted_ids

    def scalars(self):
        m = mock.MagicMock()
        m.all.return_value = list(self._deleted_ids)
        return m


class TestBackupAndDeleteRowcount(unittest.TestCase):
    """#4 — backup_and_delete mengembalikan JUMLAH AKTUAL yang terhapus
    (RETURNING), bukan len(to_delete); audit hanya untuk yang terhapus."""

    def _candidate(self, onu_number, **kw):
        return prune.PruneCandidate(
            onu_uuid=kw.get("onu_uuid", uuid.uuid4()),
            olt_id=kw.get("olt_id", uuid.uuid4()),
            olt_name="OLT TEST",
            pon_label="0/1",
            onu_number=onu_number,
            onu_name=f"ONU{onu_number:02d}",
            onu_status="offline",
            last_seen=_now() - timedelta(days=5),
            created_at=_now() - timedelta(days=30),
            reason="tidak ada di snapshot live",
        )

    def _fake_db(self, actually_deleted):
        # actually_deleted: daftar UUID yang benar-benar terhapus oleh DELETE
        # (sisanya sudah tidak ada saat DELETE — mis. dihapus run lain).
        db = mock.MagicMock()
        added: list[object] = []

        async def fake_execute(stmt, *args, **kwargs):
            s = str(stmt).upper()
            if "DELETE" in s and "ONUS" in s:
                return _FakeDeleteResult(actually_deleted)
            return mock.MagicMock()

        db.add.side_effect = lambda obj: added.append(obj)
        db.execute.side_effect = fake_execute
        db._added = added
        return db

    def test_sebagian_sudah_tidak_ada_hanya_yang_terhapus_yang_dilaporkan(self):
        import asyncio

        c1 = self._candidate(1)
        c2 = self._candidate(2)
        # Hanya c1 yang benar-benar terhapus; c2 sudah tidak ada saat DELETE.
        db = self._fake_db([c1.onu_uuid])
        n, ids = asyncio.run(
            prune.backup_and_delete(
                db, run_id=uuid.uuid4(), olt_id=c1.olt_id,
                candidates=[c1, c2],
                onu_backup_table="onus_prune_backup_20261203",
                alarm_backup_table="alarms_prune_backup_20261203",
                max_per_olt=20,
            )
        )
        self.assertEqual(n, 1)
        self.assertEqual(ids, [str(c1.onu_uuid)])
        # Audit HANYA untuk c1 (bukan c2 yang tidak terhapus).
        self.assertEqual(len(db._added), 1)
        self.assertEqual(db._added[0].onu_number, 1)

    def test_semua_terhapus_laporan_sama_dengan_kandidat(self):
        import asyncio

        c1 = self._candidate(1)
        c2 = self._candidate(2)
        db = self._fake_db([c1.onu_uuid, c2.onu_uuid])
        n, ids = asyncio.run(
            prune.backup_and_delete(
                db, run_id=uuid.uuid4(), olt_id=c1.olt_id,
                candidates=[c1, c2],
                onu_backup_table="onus_prune_backup_20261203",
                alarm_backup_table="alarms_prune_backup_20261203",
                max_per_olt=20,
            )
        )
        self.assertEqual(n, 2)
        self.assertEqual(ids, [str(c1.onu_uuid), str(c2.onu_uuid)])
        self.assertEqual(len(db._added), 2)

    def test_tidak_ada_yang_terhapus_laporan_nol_tanpa_audit(self):
        import asyncio

        c1 = self._candidate(1)
        c2 = self._candidate(2)
        db = self._fake_db([])
        n, ids = asyncio.run(
            prune.backup_and_delete(
                db, run_id=uuid.uuid4(), olt_id=c1.olt_id,
                candidates=[c1, c2],
                onu_backup_table="onus_prune_backup_20261203",
                alarm_backup_table="alarms_prune_backup_20261203",
                max_per_olt=20,
            )
        )
        self.assertEqual((n, ids), (0, []))
        self.assertEqual(len(db._added), 0)


class TestPruningRunInValidation(unittest.TestCase):
    """#5 — batas validasi PruningRunIn (Pydantic -> 422 di API)."""

    def test_threshold_di_bawah_0_5_ditolak(self):
        # GAGAL di kode lama (gt=0 menerima 0,01); LOLOS (ditolak) di kode baru.
        from pydantic import ValidationError

        from app.schemas import PruningRunIn

        with self.assertRaises(ValidationError):
            PruningRunIn(dry_run=True, threshold_hours=0.01)
        with self.assertRaises(ValidationError):
            PruningRunIn(dry_run=True, threshold_hours=0.49)
        with self.assertRaises(ValidationError):
            PruningRunIn(dry_run=True, threshold_hours=0)

    def test_threshold_batas_bawah_dan_atas_diterima(self):
        from app.schemas import PruningRunIn

        self.assertEqual(PruningRunIn(dry_run=True, threshold_hours=0.5).threshold_hours, 0.5)
        self.assertEqual(PruningRunIn(dry_run=True, threshold_hours=1.0).threshold_hours, 1.0)
        self.assertEqual(PruningRunIn(dry_run=True, threshold_hours=168).threshold_hours, 168)

    def test_threshold_di_atas_168_ditolak(self):
        from pydantic import ValidationError

        from app.schemas import PruningRunIn

        with self.assertRaises(ValidationError):
            PruningRunIn(dry_run=True, threshold_hours=168.1)
        with self.assertRaises(ValidationError):
            PruningRunIn(dry_run=True, threshold_hours=1000)

    def test_max_per_olt_nol_dan_1000_ditolak(self):
        # Regresi: batas ini sudah ada sejak build awal (ge=1, le=100) —
        # test ini memastikan batas itu tidak hilang.
        from pydantic import ValidationError

        from app.schemas import PruningRunIn

        with self.assertRaises(ValidationError):
            PruningRunIn(dry_run=True, max_per_olt=0)
        with self.assertRaises(ValidationError):
            PruningRunIn(dry_run=True, max_per_olt=1000)

    def test_max_per_olt_batas_diterima(self):
        from app.schemas import PruningRunIn

        self.assertEqual(PruningRunIn(dry_run=True, max_per_olt=1).max_per_olt, 1)
        self.assertEqual(PruningRunIn(dry_run=True, max_per_olt=20).max_per_olt, 20)
        self.assertEqual(PruningRunIn(dry_run=True, max_per_olt=100).max_per_olt, 100)

    def test_default_tetap_dry_run_tanpa_override(self):
        from app.schemas import PruningRunIn

        body = PruningRunIn()
        self.assertTrue(body.dry_run)
        self.assertIsNone(body.threshold_hours)
        self.assertIsNone(body.max_per_olt)
        self.assertIsNone(body.olt_ids)


class TestPruneLockRelease(unittest.TestCase):
    """Perbaikan 4 Des 2026 (lock advisory nyangkut — bug #4 lanjutan).

    Dua penyebab lock nyangkut:
    (a) `release_prune_lock` tidak membaca hasil SELECT unlock — di
        SQLAlchemy async, statement bisa tidak dieksekusi penuh sebelum
        session ditutup;
    (b) `run_pruning_cycle` memakai session pool biasa — habis commit
        per OLT, pool bisa memberi koneksi LAIN, sehingga release jalan
        di koneksi yang salah dan lock nyangkut di koneksi lama.
    """

    def test_release_membaca_hasil_select(self):
        # release HARUS memanggil .scalar() pada hasil SELECT unlock.
        import asyncio

        db = mock.MagicMock()
        result = mock.MagicMock()

        async def fake_execute(stmt, *args, **kwargs):
            return result

        db.execute.side_effect = fake_execute
        asyncio.run(prune.release_prune_lock(db))
        result.scalar.assert_called_once()

    def test_run_pruning_cycle_memakai_koneksi_khusus(self):
        # run_pruning_cycle HARUS membuka satu koneksi eksplisit dan
        # me-bind session ke koneksi itu (acquire + release dijamin
        # di koneksi yang sama).
        import asyncio

        fake_conn = mock.MagicMock()
        fake_conn_ctx = mock.AsyncMock()
        fake_conn_ctx.__aenter__.return_value = fake_conn
        fake_conn_ctx.__aexit__.return_value = False

        fake_db = mock.MagicMock()
        fake_db_ctx = mock.AsyncMock()
        fake_db_ctx.__aenter__.return_value = fake_db
        fake_db_ctx.__aexit__.return_value = False

        fake_summary = mock.MagicMock()
        fake_summary.to_dict.return_value = {"ok": True}

        async def fake_run_cycle(db_, **kwargs):
            return fake_summary

        with mock.patch(
            "app.database.engine"
        ) as mock_engine, mock.patch.object(
            prune, "async_session"
        ) as mock_sessionmaker, mock.patch.object(
            prune, "run_cycle", side_effect=fake_run_cycle
        ):
            mock_engine.connect.return_value = fake_conn_ctx
            mock_sessionmaker.return_value = fake_db_ctx
            out = asyncio.run(prune.run_pruning_cycle(dry_run=True, mode="test"))
        # engine.connect() dipanggil (satu koneksi khusus dibuka)...
        mock_engine.connect.assert_called_once()
        # ...dan sessionmaker dipanggil dengan bind=koneksi itu.
        mock_sessionmaker.assert_called_once()
        _, kwargs = mock_sessionmaker.call_args
        self.assertIs(kwargs.get("bind"), fake_conn)
        self.assertEqual(out, {"ok": True})

class TestSyncBackupColumns(unittest.TestCase):
    """Perbaikan 4 Des 2026: backup `INSERT ... SELECT *` patah bila
    skema sumber berubah sesudah tabel backup dibuat (run c2f7363c:
    `onus` dapat kolom `last_seen_live`, tapi backup 20261203 tidak
    punya — INSERT gagal, DELETE 0). `_sync_backup_columns` menambah
    kolom yang hilang."""

    def _fake_db(self, src_cols, dst_cols):
        """Fake session: dua query pg_catalog pertama = kolom sumber,
        dua berikutnya = kolom backup; ALTER dicatat."""
        db = mock.MagicMock()
        alters = []
        calls = {"n": 0}

        async def fake_execute(stmt, params=None, *args, **kwargs):
            text_stmt = str(stmt)
            if "ALTER TABLE" in text_stmt:
                alters.append(text_stmt)
                res = mock.MagicMock()
                res.all.return_value = []
                return res
            idx = calls["n"]
            calls["n"] += 1
            res = mock.MagicMock()
            # Urutan pemanggilan: src (onus) lalu dst (backup).
            res.all.return_value = src_cols if idx % 2 == 0 else dst_cols
            return res

        db.execute.side_effect = fake_execute
        db._alters = alters
        return db

    def test_kolom_hilang_ditambah(self):
        import asyncio

        src = [("id", "uuid"), ("name", "character varying(64)"),
               ("last_seen_live", "timestamp with time zone")]
        dst = [("id",), ("name",)]
        db = self._fake_db(src, dst)
        asyncio.run(
            prune._sync_backup_columns(db, "onus_prune_backup_20261203", "onus")
        )
        self.assertEqual(len(db._alters), 1)
        self.assertIn("last_seen_live", db._alters[0])
        self.assertIn("timestamp with time zone", db._alters[0])

    def test_tidak_ada_kolom_hilang_tidak_alter(self):
        import asyncio

        src = [("id", "uuid"), ("name", "character varying(64)")]
        dst = [("id",), ("name",)]
        db = self._fake_db(src, dst)
        asyncio.run(
            prune._sync_backup_columns(db, "onus_prune_backup_20261203", "onus")
        )
        self.assertEqual(db._alters, [])

    def test_idempotent_dua_kali(self):
        # Panggil dua kali (seolah dua run): kali kedua tidak ada ALTER
        # karena kolom sudah ada (simulasi: dst sudah berisi kolom baru).
        import asyncio

        src = [("id", "uuid"), ("last_seen_live", "timestamp with time zone")]
        dst = [("id",)]
        db = self._fake_db(src, dst)
        asyncio.run(
            prune._sync_backup_columns(db, "onus_prune_backup_20261203", "onus")
        )
        self.assertEqual(len(db._alters), 1)
        # Kali kedua: dst sudah lengkap.
        db2 = self._fake_db(src, [("id",), ("last_seen_live",)])
        asyncio.run(
            prune._sync_backup_columns(db2, "onus_prune_backup_20261203", "onus")
        )
        self.assertEqual(db2._alters, [])






class TestPonGhosts(unittest.TestCase):
    """Bug #2 (4 Des 2026): PON hantu (slot != 0) — kriteria, backup+delete,
    dan integrasi dry-run/apply ke siklus pruning.

    KODE LAMA (sebelum perbaikan): find_pon_ghosts / backup_and_delete_pons
    / _load_db_pon_rows TIDAK ADA — PON hantu tidak pernah terdeteksi,
    tidak pernah terhapus, dan siklus tidak melaporkan total PON. Test
    kriteria di bawah gagal di kode lama (AttributeError: tidak ada fungsi
    find_pon_ghosts).
    """

    OLT_ID = uuid.uuid4()
    OLT_NAME = "OLT TEST PON HANTU"

    def _pon_row(self, slot, port, total_onu=0, onu_count=0, **kw):
        return {
            "id": kw.get("id", uuid.uuid4()),
            "slot": slot,
            "port": port,
            "total_onu": total_onu,
            "online_onu": kw.get("online_onu", 0),
            "offline_onu": kw.get("offline_onu", 0),
            "onu_count": onu_count,
            "last_poll": kw.get("last_poll", _now() - timedelta(days=10)),
            "created_at": kw.get("created_at", _now() - timedelta(days=30)),
        }

    def _ghosts(self, rows):
        return prune.find_pon_ghosts(
            rows, olt_id=self.OLT_ID, olt_name=self.OLT_NAME
        )

    def test_slot_26_total_0_tanpa_onu_adalah_hantu(self):
        # Kasus nyata: Bulus Banjurpasar PON 26/12 (ghost row ONU 3-nya
        # sudah terhapus pruning 4 Des, kini 0 baris ONU).
        ghosts = self._ghosts([self._pon_row(26, 12, total_onu=0, onu_count=0)])
        self.assertEqual(len(ghosts), 1)
        self.assertEqual(ghosts[0].slot, 26)
        self.assertEqual(ghosts[0].port, 12)
        self.assertEqual(ghosts[0].pon_label, "26/12")

    def test_slot_77_juga_hantu(self):
        # Kaibon New slot 77 port 4 — dari rasio "77/4" di output perangkat.
        ghosts = self._ghosts([self._pon_row(77, 4, total_onu=0, onu_count=0)])
        self.assertEqual(len(ghosts), 1)

    def test_pon_legit_kosong_slot_0_bukan_hantu(self):
        # Pepe 0/4, Danguran 0/4, Sekaranom 0/4, TegalYoso 0/2 — PON beneran
        # yang memang belum dipakai; JANGAN PERNAH dihapus.
        rows = [
            self._pon_row(0, 4, total_onu=0, onu_count=0),
            self._pon_row(0, 2, total_onu=0, onu_count=0),
            self._pon_row(0, 1, total_onu=0, onu_count=0),
        ]
        self.assertEqual(self._ghosts(rows), [])

    def test_slot_bukan_nol_dengan_onu_ditahan(self):
        # Bila ada baris ONU yang merujuk (onu_count > 0) ATAU total_onu
        # snapshot > 0, PON itu TIDAK dihapus — ditahan untuk keputusan
        # manusia, bukan ditebak.
        rows = [
            self._pon_row(26, 5, total_onu=0, onu_count=3),
            self._pon_row(26, 6, total_onu=2, onu_count=0),
        ]
        self.assertEqual(self._ghosts(rows), [])

    def test_slot_0_dengan_onu_bukan_hantu(self):
        rows = [self._pon_row(0, 1, total_onu=5, onu_count=5)]
        self.assertEqual(self._ghosts(rows), [])

    def test_backup_and_delete_pons_kosong_tanpa_db(self):
        import asyncio

        db = mock.MagicMock()
        n, ids = asyncio.run(
            prune.backup_and_delete_pons(
                db,
                run_id=uuid.uuid4(),
                olt_id=uuid.uuid4(),
                pon_candidates=[],
                pon_backup_table="pons_prune_backup_test",
                alarm_backup_table="alarms_prune_backup_test",
                max_per_olt=20,
            )
        )
        self.assertEqual((n, ids), (0, []))
        db.execute.assert_not_called()

    def test_backup_and_delete_pons_menghapus_dan_mengaudit(self):
        import asyncio

        db = mock.MagicMock()
        executed: list[str] = []
        added: list[object] = []
        ghost = self._ghosts([self._pon_row(26, 12, total_onu=0, onu_count=0)])[0]

        async def fake_execute(stmt, *args, **kwargs):
            executed.append(str(stmt))
            res = mock.MagicMock()
            # DELETE PON (RETURNING id) mengembalikan id hantu; sisanya
            # (SET LOCAL, INSERT backup) tidak butuh hasil.
            if "DELETE FROM PONS" in str(stmt).upper():
                res.scalars.return_value.all.return_value = [ghost.pon_id]
            return res

        db.execute.side_effect = fake_execute
        db.add.side_effect = lambda obj: added.append(obj)
        n, ids = asyncio.run(
            prune.backup_and_delete_pons(
                db,
                run_id=uuid.uuid4(),
                olt_id=uuid.uuid4(),
                pon_candidates=[ghost],
                pon_backup_table="pons_prune_backup_test",
                alarm_backup_table="alarms_prune_backup_test",
                max_per_olt=20,
            )
        )
        self.assertEqual(n, 1)
        self.assertEqual(ids, [str(ghost.pon_id)])
        # Backup PON dulu (INSERT ... SELECT), baru DELETE.
        stmts = [s.upper() for s in executed]
        self.assertTrue(any("PONS_PRUNE_BACKUP_TEST" in s for s in stmts))
        self.assertTrue(any(s.strip().startswith("DELETE FROM PONS") for s in stmts))
        # Satu baris audit dengan penanda pon_ghost.
        self.assertEqual(len(added), 1)
        self.assertEqual(added[0].onu_status, "pon_ghost")
        self.assertEqual(added[0].backup_table, "pons_prune_backup_test")
        self.assertEqual(added[0].pon_label, "26/12")

    def test_dry_run_melaporkan_hantu_tanpa_menghapus(self):
        import asyncio

        olt = _olt(name="OLT BULUS BANJURPASAR")
        ghost_row = self._pon_row(26, 12, total_onu=0, onu_count=0)
        legit_row = self._pon_row(0, 1, total_onu=5, onu_count=5)
        db = TestDryRunNeverDeletes()._fake_session([olt], {})

        async def fake_load_onu(db_, olt_id):
            return []

        async def fake_load_pon(db_, olt_id):
            return [ghost_row, legit_row]

        async def fake_health(db_, olt_id, last_poll, now):
            return (None, 0, 0)

        with mock.patch.object(prune, "_load_db_onu_rows", side_effect=fake_load_onu), \
                mock.patch.object(prune, "_load_db_pon_rows", side_effect=fake_load_pon), \
                mock.patch.object(prune, "check_snapshot_health", side_effect=fake_health), \
                mock.patch.object(
                    prune, "backup_and_delete_pons",
                    side_effect=AssertionError("dry-run tidak boleh hapus PON"),
                ):
            summary = asyncio.run(prune.run_cycle(db, dry_run=True, mode="test"))
        self.assertEqual(summary.total_pon_candidates, 1)
        self.assertEqual(summary.total_pon_deleted, 0)
        # OltPruneResult.pon_candidates adalah LIST dataclass.
        self.assertEqual(len(summary.per_olt[0].pon_candidates), 1)
        self.assertEqual(summary.per_olt[0].pon_candidates[0].slot, 26)
        # Tidak ada DELETE / sentuhan tabel backup PON di dry-run.
        stmts = [s.strip().upper() for s in db._executed]
        self.assertFalse(any(s.startswith("DELETE") for s in stmts))
        self.assertFalse(any("PONS_PRUNE_BACKUP" in s for s in stmts))

    def test_apply_menghapus_hantu_dan_melaporkan_total(self):
        import asyncio

        olt = _olt(name="OLT KAIBON NEW")
        ghost_row = self._pon_row(77, 4, total_onu=0, onu_count=0)
        db = TestDryRunNeverDeletes()._fake_session([olt], {})

        async def fake_load_onu(db_, olt_id):
            return []

        async def fake_load_pon(db_, olt_id):
            return [ghost_row]

        async def fake_health(db_, olt_id, last_poll, now):
            return (None, 0, 0)

        async def fake_delete_pons(db_, **kw):
            ghost = kw["pon_candidates"][0]
            return (1, [str(ghost.pon_id)])

        with mock.patch.object(prune, "_load_db_onu_rows", side_effect=fake_load_onu), \
                mock.patch.object(prune, "_load_db_pon_rows", side_effect=fake_load_pon), \
                mock.patch.object(prune, "check_snapshot_health", side_effect=fake_health), \
                mock.patch.object(prune, "backup_and_delete_pons", side_effect=fake_delete_pons):
            summary = asyncio.run(prune.run_cycle(db, dry_run=False, mode="test"))
        self.assertEqual(summary.total_pon_candidates, 1)
        self.assertEqual(summary.total_pon_deleted, 1)
        self.assertEqual(summary.per_olt[0].pon_deleted, 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
