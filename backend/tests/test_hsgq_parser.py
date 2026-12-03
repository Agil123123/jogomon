"""Unit test parser HSGQ generik — bug #2 (PON hantu), 4 Des 2026.

Akar masalah: regex kunci PON `N/M` yang longgar menangkap pola non-PON
dari output perangkat — tanggal "26/11/2026" (slot 26, port 11) dan rasio
"77/4" — lalu `assemble_pons` mengubahnya jadi baris PON hantu (slot 26/77)
yang menetap di DB (scheduler hanya menandai offline, tidak pernah hapus).
32 PON hantu (31 slot 26 + 1 slot 77) ditemukan di fleet 3 Des 2026.

Perbaikan: `_pon_key` / `_pon_onu_key` menolak slot != 0 (perangkat HSGQ
di fleet ini single-slot; semua kolektor mematok slot 0), dan
`assemble_pons` membuang entri slot != 0 (jaring pengaman lapis kedua).

Test-test ini GAGAL di kode lama (parser menerima slot 26/77) dan LOLOS
di kode baru.
"""
import unittest

from app.collector.adapters.hsgq import parser
from app.collector.base import ONUData
from app.models import DeviceStatus, PortStatus


class TestPonKeyRejectsNonZeroSlot(unittest.TestCase):
    """_pon_key / _pon_onu_key: tanggal & rasio bukan kunci PON."""

    def test_tanggal_ddmmyyyy_bukan_pon(self):
        # "26/11/2026" — tanggal 26 Nov: dulu jadi PON (26,11).
        self.assertIsNone(parser._pon_key("Last change 26/11/2026 10:15"))
        self.assertIsNone(parser._pon_key("26/12/2026"))
        self.assertIsNone(parser._pon_key("Config saved on 26/10/2026"))

    def test_tanggal_ddmmyy_bukan_pon_onu(self):
        # "26/11/26" (tahun 2 digit) — dulu cocok _PON_ONU_RE jadi (26,11,26).
        self.assertIsNone(parser._pon_onu_key("26/11/26"))
        self.assertIsNone(parser._pon_onu_key("Alarm 26/12/26 03:00"))

    def test_rasio_bukan_pon(self):
        # "77/4" — dulu jadi PON (77,4).
        self.assertIsNone(parser._pon_key("77/4 ports active"))
        self.assertIsNone(parser._pon_onu_key("77/4:1"))

    def test_kunci_pon_legit_slot0_diterima(self):
        self.assertEqual(parser._pon_key("0/1 Up"), (0, 1))
        self.assertEqual(parser._pon_key("PON 0/3 Down"), (0, 3))
        self.assertEqual(parser._pon_onu_key("0/1:5"), (0, 1, 5))
        self.assertEqual(parser._pon_onu_key("0/2/12"), (0, 2, 12))


class TestParsePonStateGhost(unittest.TestCase):
    """parse_pon_state: output berisi tanggal tidak menghasilkan PON hantu."""

    def test_output_dengan_tanggal_tidak_menghasilkan_pon_hantu(self):
        text = (
            "PON State\n"
            "0/1 Up\n"
            "0/2 Up\n"
            "Last configuration change: 26/11/2026 10:15:22\n"
            "System date: 26/12/2026\n"
        )
        result = parser.parse_pon_state(text)
        self.assertEqual(set(result), {(0, 1), (0, 2)})
        self.assertNotIn((26, 11), result)
        self.assertNotIn((26, 12), result)

    def test_output_pon_state_legit_tetap_dibaca(self):
        text = "0/1 Up\n0/2 Down\n0/3 Up\n0/4 Down\n"
        result = parser.parse_pon_state(text)
        self.assertEqual(set(result), {(0, 1), (0, 2), (0, 3), (0, 4)})
        self.assertEqual(result[(0, 1)], PortStatus.ONLINE)
        self.assertEqual(result[(0, 2)], PortStatus.OFFLINE)


class TestParseOnuInfoGhost(unittest.TestCase):
    """parse_onu_info: baris tanggal/rasio tidak menghasilkan ONU hantu."""

    def test_baris_tanggal_tidak_menghasilkan_onu(self):
        text = (
            "0/1:1 HWTC1234ABCD Online \"BUDI\"\n"
            "26/11/26 03:00 alarm\n"
            "77/4:1 SOMESERIAL Online\n"
        )
        result = parser.parse_onu_info(text)
        self.assertEqual(set(result), {(0, 1)})
        self.assertEqual(set(result[(0, 1)]), {1})
        self.assertNotIn((26, 11), result)
        self.assertNotIn((77, 4), result)

    def test_onu_legit_slot0_tetap_dibaca(self):
        text = (
            "0/1:1 HWTC1234ABCD Online \"BUDI\"\n"
            "0/1:2 ZTEG5678EF90 Offline \"SARI\"\n"
            "0/2:1 HWTCAAAA1111 Online\n"
        )
        result = parser.parse_onu_info(text)
        self.assertEqual(set(result), {(0, 1), (0, 2)})
        self.assertEqual(set(result[(0, 1)]), {1, 2})
        self.assertEqual(result[(0, 1)][1].name, "BUDI")


class TestAssemblePonsDropsGhostSlot(unittest.TestCase):
    """assemble_pons: jaring pengaman — entri slot != 0 dibuang."""

    def test_slot26_dan_77_dibuang(self):
        pon_states = {(0, 1): PortStatus.ONLINE, (26, 11): PortStatus.OFFLINE,
                      (77, 4): PortStatus.OFFLINE}
        onu_map = {
            (0, 1): {1: ONUData(onu_id=1, status=DeviceStatus.ONLINE)},
            (26, 11): {},
            (77, 4): {},
        }
        pons = parser.assemble_pons(pon_states, onu_map)
        self.assertEqual([(p.slot, p.port) for p in pons], [(0, 1)])

    def test_pon_legit_slot0_tetap_dirakit(self):
        pon_states = {(0, 1): PortStatus.ONLINE, (0, 2): PortStatus.OFFLINE}
        onu_map = {
            (0, 1): {1: ONUData(onu_id=1, status=DeviceStatus.ONLINE)},
            (0, 2): {},
        }
        pons = parser.assemble_pons(pon_states, onu_map)
        self.assertEqual([(p.slot, p.port) for p in pons], [(0, 1), (0, 2)])
        self.assertEqual(pons[0].status, PortStatus.ONLINE)


if __name__ == "__main__":
    unittest.main()
