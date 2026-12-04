"""Unit test status UNKNOWN (bug #1, 3 Des 2026).

Satu siklus poll TIDAK BOLEH menurunkan status yang sudah diketahui
(ONLINE/OFFLINE) menjadi UNKNOWN, hitungan PON tidak boleh jadi 0/0,
dan UNKNOWN tidak boleh memicu alarm LOS.

Murni logika + mock — tidak ada akses jaringan/device/DB di sini.
`_upsert_onu`/`_upsert_pon` diuji lewat fake session yang menangkap
statement SQL-nya (tanpa mengeksekusi ke DB).

Kasus yang diuji:
- _onu_conflict_set: UNKNOWN tidak menimpa status/last_seen/
  disconnect_reason; ONLINE menimpa status + last_seen + clear reason;
  OFFLINE menimpa status + reason bila diketahui.
- _effective_pon_counts: semua UNKNOWN + preserved ONLINE -> online
  penuh (kasus Bulus PON 0/3: 45/45); UNKNOWN tanpa preserved tidak
  masuk online/offline; campuran dihitung dari status yang dipertahankan.
- pon_status_from_onus: semua UNKNOWN -> ONLINE; semua OFFLINE -> OFFLINE;
  kosong -> OFFLINE.
- evaluate_onu: UNKNOWN tidak raise LOS dan tidak close alarm apa pun;
  OFFLINE raise LOS; ONLINE close LOS.
- _upsert_onu (fake session): SQL SET clause tidak memuat `status`
  saat UNKNOWN, memuatnya saat ONLINE.
- _upsert_pon (fake session): INSERT memakai hitungan dari status yang
  dipertahankan (bukan 0/0).

Jalankan dari /opt/jogomon/backend:
    .venv/bin/python -m unittest tests.test_unknown_status -v
"""
from __future__ import annotations

import re
import sys
import types
import unittest
import uuid
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy.dialects import postgresql  # noqa: E402

from app.collector.base import ONUData, PONData, pon_status_from_onus  # noqa: E402
from app.collector.scheduler import (  # noqa: E402
    _effective_pon_counts,
    _onu_conflict_set,
    _upsert_onu,
    _upsert_pon,
)
from app.models import OLT, PON, ONU, AlarmType, DeviceStatus  # noqa: E402
from app.services import alarms as alarms_mod  # noqa: E402
from app.services.alarms import evaluate_onu  # noqa: E402
from app.services.optical import DEFAULT_THRESHOLDS  # noqa: E402

UTC = timezone.utc


def _now() -> datetime:
    return datetime.now(UTC)


def _excluded() -> types.SimpleNamespace:
    """Namespace pengganti `stmt.excluded` untuk _onu_conflict_set."""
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


def _onu(onu_id: int, status: DeviceStatus, **kw) -> ONUData:
    return ONUData(onu_id=onu_id, status=status, **kw)


class _FakeSession:
    """Session palsu: menangkap statement, tidak menyentuh DB."""

    def __init__(self, pon_id=None, preserved_rows=None):
        self.statements: list = []
        self.added: list = []
        self.pon_id = pon_id
        self.preserved_rows = preserved_rows or []
        self.scalar_calls = 0

    async def scalar(self, stmt, *a, **kw):
        self.scalar_calls += 1
        return self.pon_id

    async def execute(self, stmt, *a, **kw):
        self.statements.append(stmt)
        result = mock.MagicMock()
        if getattr(stmt, "is_select", False):
            result.all.return_value = self.preserved_rows
        else:
            result.scalar_one.return_value = uuid.uuid4()
        return result

    def add(self, obj):
        self.added.append(obj)


def _set_clause(stmt) -> str:
    sql = str(stmt.compile(dialect=postgresql.dialect()))
    return sql.split("DO UPDATE SET", 1)[1].split("RETURNING", 1)[0]


def _insert_values(stmt) -> list[str]:
    """Nilai VALUES pada INSERT (literal binds), urutan sesuai .values()."""
    sql = str(
        stmt.compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
    )
    m = re.search(r"VALUES \((.*)\) ON CONFLICT", sql, re.S)
    assert m, f"VALUES tidak ketemu di SQL: {sql[:400]}"
    return [v.strip() for v in m.group(1).split(", ")]


class TestOnuConflictSet(unittest.TestCase):
    def test_unknown_preserves_status_last_seen_reason(self):
        o = _onu(1, DeviceStatus.UNKNOWN, rx_power=-20.0, deregister_reason="dying_gasp")
        s = _onu_conflict_set(o, _excluded())
        self.assertNotIn("status", s)
        self.assertNotIn("last_seen", s)
        self.assertNotIn("disconnect_reason", s)
        # Bacaan optik segar tetap ditulis.
        self.assertEqual(s["rx_power"], "<rx_power>")

    def test_online_overwrites_status_and_clears_reason(self):
        o = _onu(1, DeviceStatus.ONLINE, rx_power=-20.0)
        s = _onu_conflict_set(o, _excluded())
        self.assertEqual(s["status"], "<status>")
        self.assertEqual(s["last_seen"], "<last_seen>")
        self.assertIn("disconnect_reason", s)
        self.assertIsNone(s["disconnect_reason"])

    def test_offline_with_reason_writes_reason(self):
        o = _onu(1, DeviceStatus.OFFLINE, deregister_reason="laser_out")
        s = _onu_conflict_set(o, _excluded())
        self.assertEqual(s["status"], "<status>")
        self.assertNotIn("last_seen", s)
        self.assertEqual(s["disconnect_reason"], "laser_out")

    def test_offline_without_reason_preserves_reason(self):
        o = _onu(1, DeviceStatus.OFFLINE)
        s = _onu_conflict_set(o, _excluded())
        self.assertEqual(s["status"], "<status>")
        self.assertNotIn("disconnect_reason", s)

    def test_serial_name_traffic_only_when_present(self):
        o = _onu(1, DeviceStatus.ONLINE, serial_number="AA:BB", name="TOKO", traffic_in_mbps=1.5)
        s = _onu_conflict_set(o, _excluded())
        self.assertEqual(s["serial_number"], "<serial_number>")
        # Blocker 6 (4 Des 2026): nama tidak lagi `excluded.name` mentah —
        # ia CASE yang mempertahankan nama DB yang lebih panjang bila nama
        # poll adalah prefix-nya (truncation CLI 12 karakter). Kunci
        # "name" tetap HANYA ada bila o.name tidak None (diuji di bawah).
        from sqlalchemy.sql.elements import Case

        self.assertIn("name", s)
        self.assertIsInstance(s["name"], Case)
        self.assertEqual(s["traffic_in_mbps"], "<traffic_in>")
        self.assertNotIn("traffic_out_mbps", s)

    def test_name_absent_when_none(self):
        # Nama None -> kunci "name" tidak ada (jangan timpa nama DB).
        o = _onu(1, DeviceStatus.ONLINE, serial_number="AA:BB", name=None)
        s = _onu_conflict_set(o, _excluded())
        self.assertNotIn("name", s)


class TestEffectivePonCounts(unittest.TestCase):
    def test_all_unknown_preserved_online_bulus_case(self):
        # Kasus Bulus PON 0/3 pagi 3 Des: 45 ONU jadi UNKNOWN sesaat,
        # semuanya sebelumnya ONLINE -> hitungan tetap 45 online, bukan 0/0.
        p = PONData(slot=0, port=3, onus=[_onu(i, DeviceStatus.UNKNOWN) for i in range(1, 46)])
        preserved = {i: "online" for i in range(1, 46)}
        self.assertEqual(_effective_pon_counts(p, preserved), (45, 45, 0))

    def test_all_unknown_no_preserved_counts_neither(self):
        # PON baru tanpa riwayat DB: tidak ada yang bisa dipertahankan.
        p = PONData(slot=0, port=3, onus=[_onu(i, DeviceStatus.UNKNOWN) for i in range(1, 4)])
        self.assertEqual(_effective_pon_counts(p, {}), (3, 0, 0))

    def test_mixed_uses_preserved_for_unknown(self):
        p = PONData(
            slot=0,
            port=1,
            onus=[
                _onu(1, DeviceStatus.ONLINE),
                _onu(2, DeviceStatus.OFFLINE),
                _onu(3, DeviceStatus.UNKNOWN),  # preserved online
                _onu(4, DeviceStatus.UNKNOWN),  # preserved offline
                _onu(5, DeviceStatus.UNKNOWN),  # preserved unknown -> neither
            ],
        )
        preserved = {3: "online", 4: "offline", 5: "unknown"}
        self.assertEqual(_effective_pon_counts(p, preserved), (5, 2, 2))

    def test_all_offline(self):
        p = PONData(slot=0, port=1, onus=[_onu(i, DeviceStatus.OFFLINE) for i in range(1, 4)])
        self.assertEqual(_effective_pon_counts(p, {}), (3, 0, 3))


class TestPonStatusFromOnus(unittest.TestCase):
    def test_all_unknown_is_online(self):
        onus = [_onu(i, DeviceStatus.UNKNOWN) for i in range(1, 4)]
        from app.models import PortStatus

        self.assertIs(pon_status_from_onus(onus), PortStatus.ONLINE)

    def test_all_offline_is_offline(self):
        onus = [_onu(i, DeviceStatus.OFFLINE) for i in range(1, 4)]
        from app.models import PortStatus

        self.assertIs(pon_status_from_onus(onus), PortStatus.OFFLINE)

    def test_empty_is_offline(self):
        from app.models import PortStatus

        self.assertIs(pon_status_from_onus([]), PortStatus.OFFLINE)

    def test_one_unknown_among_offline_is_online(self):
        onus = [_onu(1, DeviceStatus.UNKNOWN), _onu(2, DeviceStatus.OFFLINE)]
        from app.models import PortStatus

        self.assertIs(pon_status_from_onus(onus), PortStatus.ONLINE)


def _olt_obj() -> OLT:
    o = OLT()
    o.id = uuid.uuid4()
    o.name = "OLT TEST"
    o.ip_address = "10.0.0.1"
    return o


def _pon_obj() -> PON:
    p = PON()
    p.id = uuid.uuid4()
    p.slot = 0
    p.port = 3
    return p


def _onu_obj(status: DeviceStatus, rx: float | None = -20.0) -> ONU:
    o = ONU()
    o.id = uuid.uuid4()
    o.onu_id = 1
    o.name = "TOKO TEST"
    o.serial_number = "AA:BB:CC"
    o.status = status
    o.rx_power = rx
    return o


class TestEvaluateOnuUnknown(unittest.IsolatedAsyncioTestCase):
    async def test_unknown_raises_nothing_and_closes_nothing(self):
        db = mock.MagicMock()
        with mock.patch.object(alarms_mod, "raise_alarm", new=mock.AsyncMock()) as m_raise, mock.patch.object(
            alarms_mod, "_close", new=mock.AsyncMock()
        ) as m_close:
            delta = await evaluate_onu(
                db, _olt_obj(), _pon_obj(), _onu_obj(DeviceStatus.UNKNOWN), DEFAULT_THRESHOLDS
            )
        m_raise.assert_not_called()
        m_close.assert_not_called()
        self.assertTrue(delta.is_empty)

    async def test_unknown_does_not_close_existing_los(self):
        # ONU yang tadinya OFFLINE (alarm LOS aktif) lalu transient
        # UNKNOWN: alarm LOS dipertahankan, bukan ditutup.
        db = mock.MagicMock()
        with mock.patch.object(alarms_mod, "raise_alarm", new=mock.AsyncMock()) as m_raise, mock.patch.object(
            alarms_mod, "_close", new=mock.AsyncMock(return_value=mock.MagicMock())
        ) as m_close:
            delta = await evaluate_onu(
                db, _olt_obj(), _pon_obj(), _onu_obj(DeviceStatus.UNKNOWN), DEFAULT_THRESHOLDS
            )
        m_raise.assert_not_called()
        m_close.assert_not_called()
        self.assertTrue(delta.is_empty)

    async def test_offline_still_raises_los(self):
        db = mock.MagicMock()
        fake_alarm = mock.MagicMock()
        with mock.patch.object(alarms_mod, "raise_alarm", new=mock.AsyncMock(return_value=(fake_alarm, True))) as m_raise, mock.patch.object(
            alarms_mod, "_close", new=mock.AsyncMock(return_value=None)
        ):
            delta = await evaluate_onu(
                db, _olt_obj(), _pon_obj(), _onu_obj(DeviceStatus.OFFLINE), DEFAULT_THRESHOLDS
            )
        m_raise.assert_called_once()
        kwargs = m_raise.call_args.kwargs
        self.assertEqual(kwargs["alarm_type"], AlarmType.LOS)
        self.assertEqual(len(delta.raised), 1)

    async def test_online_still_closes_los(self):
        db = mock.MagicMock()
        closed = mock.MagicMock()
        with mock.patch.object(alarms_mod, "raise_alarm", new=mock.AsyncMock()) as m_raise, mock.patch.object(
            alarms_mod, "_close", new=mock.AsyncMock(return_value=closed)
        ) as m_close:
            delta = await evaluate_onu(
                db, _olt_obj(), _pon_obj(), _onu_obj(DeviceStatus.ONLINE), DEFAULT_THRESHOLDS
            )
        m_raise.assert_not_called()
        # _close dipanggil untuk LOS (dan HIGH_ATTENUATION, Rx normal).
        self.assertGreaterEqual(m_close.call_count, 1)
        self.assertIn(closed, delta.closed)


class TestUpsertOnuSql(unittest.IsolatedAsyncioTestCase):
    async def test_unknown_does_not_overwrite_status_in_sql(self):
        sess = _FakeSession()
        o = _onu(1, DeviceStatus.UNKNOWN, rx_power=-20.0, deregister_reason="dying_gasp")
        await _upsert_onu(sess, uuid.uuid4(), o, _now())
        set_sql = _set_clause(sess.statements[-1])
        self.assertIsNone(re.search(r"status\s*=", set_sql))
        self.assertNotIn("disconnect_reason", set_sql)
        self.assertIn("rx_power", set_sql)

    async def test_online_overwrites_status_in_sql(self):
        sess = _FakeSession()
        o = _onu(1, DeviceStatus.ONLINE, rx_power=-20.0)
        await _upsert_onu(sess, uuid.uuid4(), o, _now())
        set_sql = _set_clause(sess.statements[-1])
        self.assertIsNotNone(re.search(r"status\s*=", set_sql))
        self.assertIn("last_seen", set_sql)


class TestUpsertPonSql(unittest.IsolatedAsyncioTestCase):
    async def test_all_unknown_uses_preserved_status_in_insert(self):
        pon_id = uuid.uuid4()
        sess = _FakeSession(pon_id=pon_id, preserved_rows=[(i, "online") for i in range(1, 6)])
        p = PONData(
            slot=0,
            port=3,
            onus=[_onu(i, DeviceStatus.UNKNOWN, rx_power=-20.0) for i in range(1, 6)],
        )
        await _upsert_pon(sess, uuid.uuid4(), p, DEFAULT_THRESHOLDS, _now())
        # Lookup status DB dilakukan (scalar + select preserved).
        self.assertEqual(sess.scalar_calls, 1)
        vals = _insert_values(sess.statements[-1])
        # Urutan kolom INSERT: olt_id, slot, port, status, total_onu,
        # online_onu, offline_onu, low_rx_onu, traffic_in, traffic_out, last_poll.
        self.assertEqual(vals[4], "5")  # total_onu
        self.assertEqual(vals[5], "5")  # online_onu (dari preserved)
        self.assertEqual(vals[6], "0")  # offline_onu

    async def test_no_unknown_skips_preserved_lookup(self):
        sess = _FakeSession(pon_id=uuid.uuid4(), preserved_rows=[])
        p = PONData(
            slot=0,
            port=1,
            onus=[_onu(1, DeviceStatus.ONLINE), _onu(2, DeviceStatus.OFFLINE)],
        )
        await _upsert_pon(sess, uuid.uuid4(), p, DEFAULT_THRESHOLDS, _now())
        self.assertEqual(sess.scalar_calls, 0)
        vals = _insert_values(sess.statements[-1])
        self.assertEqual(vals[4], "2")
        self.assertEqual(vals[5], "1")
        self.assertEqual(vals[6], "1")


if __name__ == "__main__":
    unittest.main()
