"""Unit test rekonsiliasi nama ONU dari web perangkat (4 Des 2026).

Murni logika + mock — tidak ada akses jaringan/device/DB di sini.

Kasus yang diuji:
- find_name_candidates (aturan update fail-closed):
  * nama DB prefix nama web + web lebih panjang -> kandidat
    (MOHAMAD TRIM -> MOHAMAD TRIMO; D'LAUND -> D'LAUNDRY; FINA NI ->
    FINA NI'MATUN KAMILAH; FARIH NU -> FARIH NU'MAN HAKIM).
  * nama web BUKAN prefix nama DB ("BUDI" vs "ANDI") -> skip.
  * nama web lebih pendek / sama panjang -> skip.
  * nama web placeholder (ONU01/27, ONT01/12, "NA") -> skip.
  * nama DB placeholder / kosong -> skip (bukan truncasi — ranah
    auto-naming via PPPoE).
  * prefix case-insensitive -> kandidat, nama web ditulis apa adanya.
  * ONU yang tidak ada di web -> skip (jangan tebak).
- decode_onu_name (dipakai ulang): entitas lengkap + terpotong.
- check_web_freshness (guard Ngawen): web beku (status web-vs-DB
  sepakat 0/34) -> OLT dilewati; web sehat (30/34) -> lolos; < 10 ONU
  dibandingkan -> tidak cukup bukti, lolos; > 50% panggilan base-info
  gagal -> dilewati.
- check_eligible / is_ngawen: Sraten (IP + nama) ditolak; Ngawen (IP +
  UUID + nama ber-spasi-depan) ditolak; vendor bukan HSGQ ditolak; OLT
  offline / last_poll NULL / basi ditolak; OLT HSGQ sehat -> layak.
- _fetch_web_names_blocking (fake HsgqWeb): nama di-decode, status
  ikut, ONU gagal dihitung sebagai error (bukan menggagalkan OLT).

Test ini GAGAL di kode lama (modul app.services.onu_name_reconciliation
tidak ada -> ImportError) dan LOLOS di kode baru.

Jalankan dari /opt/jogomon/backend:
    .venv/bin/python tests/test_onu_name_reconciliation.py
atau:
    .venv/bin/python -m unittest tests.test_onu_name_reconciliation
"""
from __future__ import annotations

import sys
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.collector.adapters.hsgq.parser import decode_onu_name  # noqa: E402
from app.models import OLT, DeviceStatus  # noqa: E402
from app.services import onu_name_reconciliation as recon  # noqa: E402

UTC = timezone.utc
OLT_ID = uuid.uuid4()


def _now() -> datetime:
    return datetime.now(UTC)


def _olt(**kw) -> OLT:
    o = OLT()
    o.id = kw.get("id", uuid.uuid4())
    o.name = kw.get("name", "OLT TEST")
    o.vendor = kw.get("vendor", "HSGQ-E04MID")
    o.ip_address = kw.get("ip_address", "10.0.0.1")
    o.status = kw.get("status", DeviceStatus.ONLINE)
    o.last_poll = kw.get("last_poll", _now())
    return o


def _row(onu_id: int, port: int = 1, slot: int = 0, **kw) -> dict:
    return {
        "id": kw.get("id", uuid.uuid4()),
        "slot": slot,
        "port": port,
        "onu_id": onu_id,
        "name": kw.get("name", "BUDI"),
        "status": kw.get("status", "online"),
    }


def _web(name: str, status: str = "Online") -> dict:
    return {"name": name, "status": status}


class TestDecodeOnuName(unittest.TestCase):
    """decode_onu_name (dipakai ulang dari parser HSGQ)."""

    def test_entity_lengkap(self):
        self.assertEqual(decode_onu_name("D&#039;LAUNDRY"), "D'LAUNDRY")
        self.assertEqual(
            decode_onu_name("FINA NI&#039;MATUN KAMILAH"),
            "FINA NI'MATUN KAMILAH",
        )

    def test_entity_tanpa_titik_koma(self):
        # CLI motong 12 pertama: "FINA NI&#039" -> "FINA NI'".
        self.assertEqual(decode_onu_name("FINA NI&#039"), "FINA NI'")

    def test_entity_terpotong_di_tengah_kode(self):
        # "FARIH NU&#03" -> kode tidak lengkap dibuang -> "FARIH NU".
        self.assertEqual(decode_onu_name("FARIH NU&#03"), "FARIH NU")

    def test_tanpa_entity(self):
        self.assertEqual(decode_onu_name("MOHAMAD TRIMO"), "MOHAMAD TRIMO")
        self.assertEqual(decode_onu_name(None), "")


class TestFindNameCandidates(unittest.TestCase):
    def _cands(self, rows, web):
        return recon.find_name_candidates(
            rows, web, olt_id=OLT_ID, olt_name="OLT TEST"
        )

    def test_prefix_lebih_panjang_jadi_kandidat(self):
        rows = [
            _row(1, name="MOHAMAD TRIM"),
            _row(5, name="D'LAUND"),
            _row(9, name="FINA NI"),
            _row(12, name="FARIH NU"),
        ]
        web = {
            (1, 1): _web("MOHAMAD TRIMO"),
            (1, 5): _web("D'LAUNDRY"),
            (1, 9): _web("FINA NI'MATUN KAMILAH"),
            (1, 12): _web("FARIH NU'MAN HAKIM"),
        }
        cands = self._cands(rows, web)
        self.assertEqual(len(cands), 4)
        by_old = {c.old_name: c.new_name for c in cands}
        self.assertEqual(by_old["MOHAMAD TRIM"], "MOHAMAD TRIMO")
        self.assertEqual(by_old["D'LAUND"], "D'LAUNDRY")
        self.assertEqual(by_old["FINA NI"], "FINA NI'MATUN KAMILAH")
        self.assertEqual(by_old["FARIH NU"], "FARIH NU'MAN HAKIM")
        # PON label + nomor ONU ikut (buat audit).
        self.assertEqual(cands[0].pon_label, "0/1")
        self.assertEqual(cands[0].onu_number, 1)

    def test_bukan_prefix_di_skip(self):
        # DB "BUDI" vs web "ANDI" — nama beda total (perangkat diganti
        # nama / ONU ditukar): JANGAN tulis, itu ranah auto-naming.
        cands = self._cands(
            [_row(1, name="BUDI")], {(1, 1): _web("ANDI SANTOSO")}
        )
        self.assertEqual(cands, [])

    def test_web_lebih_pendek_atau_sama_di_skip(self):
        rows = [
            _row(1, name="BUDI SANTOSO"),
            _row(2, name="BUDI SANTOSO"),
        ]
        web = {(1, 1): _web("BUDI"), (1, 2): _web("BUDI SANTOSO")}
        self.assertEqual(self._cands(rows, web), [])

    def test_web_placeholder_di_skip(self):
        rows = [_row(1, name="BUDI"), _row(2, name="BUDI"), _row(3, name="BUDI")]
        web = {
            (1, 1): _web("ONU01/01"),
            (1, 2): _web("ONT01/12"),
            (1, 3): _web("NA"),
        }
        self.assertEqual(self._cands(rows, web), [])

    def test_db_placeholder_bukan_truncasi(self):
        # Nama DB placeholder tidak pernah jadi kandidat — job ini TIDAK
        # memperbaiki placeholder (itu ranah auto-naming via PPPoE).
        rows = [_row(1, name="ONU01/01"), _row(2, name="ONT01/12")]
        web = {(1, 1): _web("BUDI SANTOSO"), (1, 2): _web("ANDI SANTOSO")}
        self.assertEqual(self._cands(rows, web), [])

    def test_db_kosong_di_skip(self):
        rows = [_row(1, name=""), _row(2, name=None)]
        web = {(1, 1): _web("BUDI SANTOSO"), (1, 2): _web("ANDI SANTOSO")}
        self.assertEqual(self._cands(rows, web), [])

    def test_prefix_case_insensitive_tulis_web_apa_adanya(self):
        # Perbandingan prefix case-insensitive (robust), tapi nama web
        # ditulis VERBATIM (casing perangkat).
        cands = self._cands(
            [_row(1, name="budi sant")], {(1, 1): _web("BUDI SANTOSO")}
        )
        self.assertEqual(len(cands), 1)
        self.assertEqual(cands[0].new_name, "BUDI SANTOSO")

    def test_onu_tidak_ada_di_web_di_skip(self):
        # Web tidak mengembalikan ONU ini (stale DB / ONU hilang) —
        # jangan tebak.
        cands = self._cands([_row(1, name="BUDI")], {})
        self.assertEqual(cands, [])

    def test_web_kosong_di_skip(self):
        cands = self._cands([_row(1, name="BUDI")], {(1, 1): _web("")})
        self.assertEqual(cands, [])


class TestCheckWebFreshness(unittest.TestCase):
    def _rows(self, n, status="offline"):
        return [_row(i + 1, status=status) for i in range(n)]

    def test_web_beku_ala_ngawen_dilewati(self):
        # Pola Ngawen: web bilang 34 Online, DB bilang 34 offline
        # (PON 3 = 0/34) -> kesepakatan 0/34 < 80% -> OLT dilewati.
        rows = self._rows(34, status="offline")
        web = {(1, i + 1): _web("PELANGGAN %d" % i, "Online") for i in range(34)}
        skip, agree, compared = recon.check_web_freshness(web, rows)
        self.assertIsNotNone(skip)
        self.assertIn("tidak segar", skip)
        self.assertEqual((agree, compared), (0, 34))

    def test_web_sehat_lolos(self):
        rows = self._rows(34, status="online")
        web = {(1, i + 1): _web("PELANGGAN %d" % i, "Online") for i in range(34)}
        # 4 ONU flapping (web offline, DB online) — masih 30/34 = 88%.
        for i in range(4):
            web[(1, i + 1)] = _web("PELANGGAN %d" % i, "Offline")
        skip, agree, compared = recon.check_web_freshness(web, rows)
        self.assertIsNone(skip)
        self.assertEqual((agree, compared), (30, 34))

    def test_di_bawah_10_onu_tidak_cukup_bukti(self):
        # OLT kecil: 5 ONU, semua tidak sepakat — tidak cukup bukti
        # untuk menolak (ambang minimal 10 yang dibandingkan).
        rows = self._rows(5, status="offline")
        web = {(1, i + 1): _web("PELANGGAN %d" % i, "Online") for i in range(5)}
        skip, agree, compared = recon.check_web_freshness(web, rows)
        self.assertIsNone(skip)
        self.assertEqual((agree, compared), (0, 5))

    def test_fetch_error_lebih_dari_separuh_dilewati(self):
        rows = self._rows(34, status="online")
        web = {(1, i + 1): _web("PELANGGAN %d" % i, "Online") for i in range(10)}
        skip, _agree, _compared = recon.check_web_freshness(
            web, rows, fetch_errors=24
        )
        self.assertIsNotNone(skip)
        self.assertIn("tidak bisa diandalkan", skip)


class TestEligible(unittest.TestCase):
    def test_sraten_ditolak_ip_dan_nama(self):
        self.assertIn(
            "sraten",
            recon.check_eligible(_olt(ip_address="10.0.1.22"), _now()),
        )
        self.assertIn(
            "sraten",
            recon.check_eligible(
                _olt(name="OLT DIST SRATEN-KALIKOTES-NGINGAS"), _now()
            ),
        )

    def test_ngawen_ditolak_ip_uuid_nama(self):
        self.assertIn(
            "ngawen",
            recon.check_eligible(_olt(ip_address="10.0.1.6"), _now()),
        )
        self.assertIn(
            "ngawen",
            recon.check_eligible(
                _olt(id=uuid.UUID("c49e8e44-5511-46e1-8936-cabe2f7075de")),
                _now(),
            ),
        )
        # Nama DB Ngawen punya spasi di depan — is_ngawen men-strip.
        self.assertIn(
            "ngawen",
            recon.check_eligible(
                _olt(name=" OLT-DIST-NGAWEN-JONGGRANGAN-KWAREN"), _now()
            ),
        )

    def test_is_ngawen(self):
        self.assertTrue(recon.is_ngawen(_olt(ip_address="10.0.1.6")))
        self.assertTrue(
            recon.is_ngawen(
                _olt(id=uuid.UUID("c49e8e44-5511-46e1-8936-cabe2f7075de"))
            )
        )
        self.assertTrue(
            recon.is_ngawen(_olt(name="OLT-DIST-NGAWEN-JONGGRANGAN-KWAREN"))
        )
        self.assertFalse(recon.is_ngawen(_olt(ip_address="10.0.1.14")))

    def test_vendor_bukan_hsgq_ditolak(self):
        self.assertIn(
            "bukan HSGQ",
            recon.check_eligible(_olt(vendor="VSOL"), _now()),
        )

    def test_olt_offline_ditolak(self):
        self.assertIn(
            "bukan online",
            recon.check_eligible(_olt(status=DeviceStatus.OFFLINE), _now()),
        )

    def test_last_poll_null_atau_basi_ditolak(self):
        self.assertIn(
            "belum pernah poll",
            recon.check_eligible(_olt(last_poll=None), _now()),
        )
        self.assertIn(
            "menit lalu",
            recon.check_eligible(
                _olt(last_poll=_now() - timedelta(hours=2)), _now()
            ),
        )

    def test_olt_hsgq_sehat_layak(self):
        self.assertIsNone(recon.check_eligible(_olt(), _now()))


class TestFetchWebNamesBlocking(unittest.TestCase):
    class _FakeWeb:
        def __init__(self, data):
            self.data = data  # {(port, onu): (code, dict data)}

        def call(self, method, path, timeout=20):
            import re

            m = re.search(r"port_id=(\d+)&onu_id=(\d+)", path)
            key = (int(m.group(1)), int(m.group(2)))
            code, d = self.data.get(key, (0, {}))
            return 200, {"code": code, "data": d}, ""

    def test_nama_di_decode_status_ikut(self):
        fake = self._FakeWeb(
            {
                (1, 1): (1, {"onu_name": "D&#039;LAUNDRY", "status": "Online"}),
                (1, 5): (1, {"onu_name": "ISNAINI HANDAYANI", "status": "Offline"}),
            }
        )
        names, errors = recon._fetch_web_names_blocking(fake, [(1, 1), (1, 5)])
        self.assertEqual(errors, 0)
        self.assertEqual(names[(1, 1)]["name"], "D'LAUNDRY")
        self.assertEqual(names[(1, 1)]["status"], "Online")
        self.assertEqual(names[(1, 5)]["name"], "ISNAINI HANDAYANI")
        self.assertEqual(names[(1, 5)]["status"], "Offline")

    def test_onu_gagal_dihitung_bukan_menggagalkan_olt(self):
        fake = self._FakeWeb(
            {
                (1, 1): (1, {"onu_name": "BUDI", "status": "Online"}),
                (1, 2): (0, {}),  # code != 1 (ONU stale / tidak ada)
                (1, 3): (1, {"status": "Online"}),  # tanpa onu_name
            }
        )
        names, errors = recon._fetch_web_names_blocking(
            fake, [(1, 1), (1, 2), (1, 3)]
        )
        self.assertEqual(errors, 2)
        self.assertEqual(list(names), [(1, 1)])


if __name__ == "__main__":
    unittest.main(verbosity=2)
