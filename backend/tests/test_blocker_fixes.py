"""Unit test perbaikan 6 BLOCKER hasil UX audit (4 Des 2026).

Setiap test GAGAL di kode lama dan LOLOS di kode baru (kecuali yang
ditandai sebaliknya). Murni logika — tidak ada akses jaringan/device/DB.

- B1: arah trafik PON dibalik (PON.in = Σ ONU.out, PON.out = Σ ONU.in).
- B4: string error CLI ("Unknown command", "vty%") tidak jadi nama port.
- B6: nama ONU dipulihkan dari baris mentah (bukan slice 10 karakter).

Jalankan dari /opt/jogomon/backend:
    .venv/bin/python tests/test_blocker_fixes.py
atau:
    .venv/bin/python -m unittest tests.test_blocker_fixes
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.collector.adapters.hsgq import parser  # noqa: E402
from app.collector.base import ONUData  # noqa: E402
from app.collector.scheduler import _onu_conflict_set, _pon_traffic_from_onus  # noqa: E402
from app.models import ONU, DeviceStatus, PortStatus  # noqa: E402


# --------------------------------------------------------------------------
# B1 — arah trafik PON
# --------------------------------------------------------------------------
class TestPonTrafficDirection(unittest.TestCase):
    """assemble_pons: PON.in (Down) = Σ ONU.out; PON.out (Up) = Σ ONU.in.

    Trafik per-ONU diukur dari sudut ONU: `traffic_in` ONU = upload (masuk
    OLT dari ONU), `traffic_out` ONU = download (keluar OLT ke ONU).
    Field PON memakai sudut uplink internet: `in` = Down, `out` = Up.
    Bukti Bulus: Σ ONU.out 92,97 ≈ uplink-in 94,26; Σ ONU.in 10,11 ≈
    uplink-out 10,22. Penjumlahan naive in→in/out→out menukar arah.
    """

    def _onu(self, onu_id, tin, tout):
        return ONUData(
            onu_id=onu_id,
            serial_number=f"90:88:a9:00:00:{onu_id:02x}",
            name=f"ONU{onu_id}",
            status=DeviceStatus.ONLINE,
            traffic_in_mbps=tin,
            traffic_out_mbps=tout,
        )

    def test_pon_in_adalah_jumlah_onu_out(self):
        # ONU 1: upload 4,26 / download 36,83 ; ONU 2: upload 1,51 / download 15,68
        # (angka riil PON 0/1 & 0/2 Bulus, dibulatkan).
        onu_map = {
            (0, 1): {
                1: self._onu(1, 4.26, 36.83),
                2: self._onu(2, 1.51, 15.68),
            },
        }
        pons = parser.assemble_pons({(0, 1): PortStatus.ONLINE}, onu_map)
        self.assertEqual(len(pons), 1)
        # Down (PON.in) = jumlah download ONU = 36,83 + 15,68 = 52,51
        self.assertAlmostEqual(pons[0].traffic_in_mbps, 52.51, places=2)
        # Up (PON.out) = jumlah upload ONU = 4,26 + 1,51 = 5,77
        self.assertAlmostEqual(pons[0].traffic_out_mbps, 5.77, places=2)

    def test_pon_tanpa_trafik_onu_nol(self):
        onu_map = {(0, 1): {1: self._onu(1, None, None)}}
        pons = parser.assemble_pons({(0, 1): PortStatus.ONLINE}, onu_map)
        self.assertEqual(pons[0].traffic_in_mbps, 0.0)
        self.assertEqual(pons[0].traffic_out_mbps, 0.0)


# --------------------------------------------------------------------------
# B4 — string error CLI bukan nama port
# --------------------------------------------------------------------------
class TestUplinkCliErrorFiltered(unittest.TestCase):
    """parse_uplink: output error Sraten tidak menghasilkan kartu port.

    Firmware Sraten menolak `show interface brief` — outputnya:
        show interfacebrief
        vty% [VTY] vty[node:4],Unknown command: show interfacebrief
    Kode lama: _find_table cocok "interface" di baris echo, lalu baris
    error jadi nama port. Kode baru: header error dilewati + nama error
    dibuang -> tidak ada uplink (bukan kartu bernama error).
    """

    SRATEN_ERROR_OUTPUT = (
        "show interfacebrief\n"
        "vty% [VTY] vty[node:4],Unknown command: show interfacebrief\n"
    )

    def test_output_error_sraten_tidak_menghasilkan_uplink(self):
        result = parser.parse_uplink(self.SRATEN_ERROR_OUTPUT)
        self.assertEqual(result, [])

    def test_nama_error_ditolak_looks_like_cli_error(self):
        self.assertTrue(
            parser.looks_like_cli_error(
                "vty% [VTY] vty[node:4],Unknown command: show interfacebrief"
            )
        )
        self.assertTrue(parser.looks_like_cli_error("Unknown command: show foo"))
        self.assertTrue(parser.looks_like_cli_error("vty% Command incomplete."))
        # Nama port legit TIDAK ditolak.
        for legit in ("GE01", "SFP+", "XGE1", "PON1", "GE-1", "10GE1"):
            self.assertFalse(
                parser.looks_like_cli_error(legit), f"{legit} harusnya legit"
            )

    def test_tabel_uplink_legit_tetap_diparse(self):
        # Catatan: trafik dari parser CLI ini memang 0 — alias "in" cocok
        # kolom "interface" duluan (substring), jadi rate tidak terambil di
        # sini; trafik uplink riil datang dari SNMP IF-MIB. Yang diuji di
        # sini: tabel legit tetap diparse (nama port benar), bukan dibuang
        # oleh denylist.
        text = (
            "Interface   Status   Speed   In        Out\n"
            "GE01        Up       1000    43.1 Mbps 10.2 Mbps\n"
            "GE02        Down     1000    0 Mbps    0 Mbps\n"
        )
        result = parser.parse_uplink(text)
        self.assertEqual([u.name for u in result], ["GE01", "GE02"])
        self.assertEqual(result[0].speed_gbps, 1.0)


# --------------------------------------------------------------------------
# B6 — nama ONU lengkap (bukan 10 karakter)
# --------------------------------------------------------------------------
class TestEponOnuFullName(unittest.TestCase):
    """parse_epon_onu_info: nama dipulihkan dari baris mentah.

    Baris mentah Bulus PON 0/1 (riil, 4 Des 2026):
      ' 1/4  90:88:a9:0b:9a:88 Online TRUE TRUE 2026/12/01 10:54:47  HERU WIBOWO  HERU WIBOWO '
    Kolom ONU-Name di baris data bergeser ~3 karakter dari header (Reg-time
    data 19 karakter vs header 8), sehingga slice _Table memotong nama jadi
    10 karakter ("HERU WIBOW" — itulah yang tersimpan di DB). Nama lengkap
    (sampai batas tampilan CLI 12 karakter) masih ada di baris mentah,
    dipisah dari kolom ONU-Desc oleh >=2 spasi. Regex lama hanya memulihkan
    bila desc = "NO-DESCRIPTION"; desc di sini = nama itu sendiri, jadi
    nama tetap terpotong. Regex baru memulihkan apa pun isi desc-nya.
    """

    HEADER = (
        " PON/ONU     Mac-Address    Status   Auth  Cfg     Reg-time            ONU-Name     ONU-Desc     \n"
    )

    def _text(self, rows: list[str]) -> str:
        return self.HEADER + "\n".join(rows) + "\n"

    def test_heru_wibowo_penuh_11_karakter(self):
        text = self._text([
            " 1/4     90:88:a9:0b:9a:88 Online    TRUE  TRUE  2026/12/01 10:54:47      HERU WIBOWO  HERU WIBOWO ",
        ])
        result = parser.parse_epon_onu_info(1, text)
        self.assertEqual(result[4].name, "HERU WIBOWO")

    def test_nama_13_karakter_dipulihkan_sampai_batas_cli_12(self):
        # CLI sendiri memotong di 12 karakter ("AGUS WAGIANTO" tampil
        # "AGUS WAGIANT") — parser memulihkan sampai 12, bukan 10.
        text = self._text([
            " 1/5     90:88:a9:00:f4:38 Online    TRUE  TRUE  2026/12/01 10:54:45      AGUS WAGIANT AGUS WAGIANT",
            " 1/8     4c:46:d1:1f:98:b3 Online    TRUE  TRUE  2026/12/01 10:54:40      MOHAMAD IRFA MOHAMAD IRFA",
        ])
        result = parser.parse_epon_onu_info(1, text)
        self.assertEqual(result[5].name, "AGUS WAGIANT")
        self.assertEqual(result[8].name, "MOHAMAD IRFA")

    def test_desc_no_description_tetap_dipulihkan(self):
        # Kasus yang dulu ditangani regex lama — jangan regresi.
        text = self._text([
            " 1/27    e8:68:19:08:c9:29 Offline   TRUE  TRUE  2026/11/18 20:59:25      ONU01/27     NO-DESCRIPTI",
        ])
        result = parser.parse_epon_onu_info(1, text)
        self.assertEqual(result[27].name, "ONU01/27")

    def test_nama_pendek_tidak_berubah(self):
        text = self._text([
            " 1/1     74:b5:7e:cc:3e:67 Online    TRUE  TRUE  2026/12/01 10:54:41      EKA TEGUH    EKA TEGUH   ",
        ])
        result = parser.parse_epon_onu_info(1, text)
        self.assertEqual(result[1].name, "EKA TEGUH")


# --------------------------------------------------------------------------
# B1 (scheduler) — trafik PON dari trafik ONU yang sudah di-merge
# --------------------------------------------------------------------------
class TestPonTrafficFromOnus(unittest.TestCase):
    """_pon_traffic_from_onus: jumlah + arah + tanpa-data.

    Dipakai _upsert_pon — parser menghitung trafik PON terlalu dini
    (saat parse, ONU belum punya trafik karena merge SNMP baru jalan
    belakangan), jadi nilai parser selalu 0. Helper ini menghitung ulang
    dari p.onus yang sudah di-merge.
    """

    def _onu(self, onu_id, tin, tout):
        return ONUData(
            onu_id=onu_id,
            serial_number=f"90:88:a9:00:00:{onu_id:02x}",
            name=f"ONU{onu_id}",
            status=DeviceStatus.ONLINE,
            traffic_in_mbps=tin,
            traffic_out_mbps=tout,
        )

    def test_arah_dibalik_dan_dijumlah(self):
        # Angka riil Bulus PON 0/1 (4 Des): Σ ONU.out 36,83+... ; di sini
        # 2 ONU: upload 4,26+1,51=5,77 ; download 36,83+15,68=52,51.
        onus = [self._onu(1, 4.26, 36.83), self._onu(2, 1.51, 15.68)]
        pon_in, pon_out, has = _pon_traffic_from_onus(onus)
        self.assertTrue(has)
        self.assertAlmostEqual(pon_in, 52.51, places=2)   # Down = Σ download
        self.assertAlmostEqual(pon_out, 5.77, places=2)   # Up = Σ upload

    def test_tanpa_onu_bertrafik_has_false(self):
        # Vendor tanpa counter per-ONU (VSOL/HIOSO/C-Data): semua None.
        # Pemanggil JANGAN menimpa nilai lama dengan 0.
        onus = [self._onu(1, None, None), self._onu(2, None, None)]
        pon_in, pon_out, has = _pon_traffic_from_onus(onus)
        self.assertFalse(has)
        self.assertIsNone(pon_in)
        self.assertIsNone(pon_out)

    def test_onu_tanpa_trafik_diabaikan_bukan_nol(self):
        # Satu ONU bertrafik + satu tanpa trafik: yang tanpa trafik
        # diabaikan (bukan dihitung 0 yang merusak jumlah — sama saja
        # di sini, tapi has_traffic harus True).
        onus = [self._onu(1, 2.0, 10.0), self._onu(2, None, None)]
        pon_in, pon_out, has = _pon_traffic_from_onus(onus)
        self.assertTrue(has)
        self.assertAlmostEqual(pon_in, 10.0, places=2)
        self.assertAlmostEqual(pon_out, 2.0, places=2)


# --------------------------------------------------------------------------
# B6 (scheduler) — nama lengkap DB tidak ditimpa truncation poll
# --------------------------------------------------------------------------
class TestOnuNameConflictSet(unittest.TestCase):
    """_onu_conflict_set: nama poll yang merupakan prefix nama DB yang
    lebih panjang TIDAK menimpa nama DB (CASE di SET clause).

    Contoh: DB "AGUS WAGIANTO" (13, dari auto-naming) vs poll
    "AGUS WAGIANT" (12, dari `show onu-info`) — poller tidak boleh
    memotong nama lengkap. Nama baru yang lebih panjang / berbeda tetap
    ditulis. Kode lama: set_["name"] = excluded.name (selalu timpa).
    """

    def _excluded(self, name: str):
        from sqlalchemy.dialects.postgresql import insert as pg_insert

        stmt = pg_insert(ONU).values(
            pon_id="00000000-0000-0000-0000-000000000000",
            onu_id=1,
            name=name,
            status="online",
        )
        return stmt.excluded

    def test_nama_disimpan_sebagai_case_bukan_excluded_mentah(self):
        from sqlalchemy.sql.elements import Case

        o = ONUData(onu_id=1, name="AGUS WAGIANT", status=DeviceStatus.ONLINE)
        set_ = _onu_conflict_set(o, self._excluded("AGUS WAGIANT"))
        self.assertIsInstance(set_["name"], Case)

    def test_sql_case_memakai_starts_with_dan_length(self):
        from sqlalchemy.dialects import postgresql

        o = ONUData(onu_id=1, name="AGUS WAGIANT", status=DeviceStatus.ONLINE)
        set_ = _onu_conflict_set(o, self._excluded("AGUS WAGIANT"))
        sql = str(
            set_["name"].compile(
                dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
            )
        )
        self.assertIn("CASE", sql.upper())
        self.assertIn("starts_with", sql.lower())
        self.assertIn("length", sql.lower())
        # Cabang THEN mempertahankan nama DB (onus.name), ELSE memakai
        # nama baru (EXCLUDED.name).
        self.assertIn("onus.name", sql.lower())
        self.assertIn("excluded.name", sql.lower())

    def test_tanpa_nama_tidak_ada_kolom_name(self):
        o = ONUData(onu_id=1, name=None, status=DeviceStatus.ONLINE)
        set_ = _onu_conflict_set(o, self._excluded("AGUS WAGIANT"))
        self.assertNotIn("name", set_)


if __name__ == "__main__":
    unittest.main()
