"""Unit test polish 4 sisa (verifikasi visual 4 Des 2026, 11:04 WIB).

- #8: singkatan nama OLT di grafik "Traffic per OLT" — logikanya di
  frontend (TrafficPerOLTChart.tsx); diuji oleh skrip Node
  `verify-polish4-frontend.mjs` (workspace) terhadap sumber aslinya,
  bukan di sini. Backend tidak punya logika penamaan grafik.
- #14: decode entitas HTML terpotong di nama ONU (parser HSGQ) + cleaner
  auto-naming hsgq (target_for_customer tidak meng-unescape).
  "FINA NI&#039" (entitas tanpa ";") harus jadi "FINA NI'" — bukan
  dibuang jadi "FINA NI" (bug decodeHtmlEntities lama) dan bukan dibiarkan
  mentah "FINA NI&#039" (parser lama tanpa decode).
- #19: tooltip trafik "—" — interaksi hover, tidak bisa diuji unit di
  proyek ini (tidak ada harness frontend); diverifikasi via bundle
  (kode tooltip kustom + role="tooltip" ada di build) + verifikasi
  visual parent.
- #24: teks catatan penghapusan data trafik — 3 Des 2026 yang dihapus
  (kosong), 4 Des 2026 dihitung ulang (tidak kosong). Teks lama bilang
  "Data 3–4 Des 2026 dihapus ... tanggal itu kosong" — bertentangan
  dengan tabel PER HARI (4 Des: 773,37 GB).

Test-test ini GAGAL di kode lama dan LOLOS di kode baru — kecuali test
"sehat" yang lolos di keduanya (regresi).
"""
import unittest

from app.collector.adapters.hsgq import parser
from app.services.auto_naming import target_for_customer
from app.services.traffic import base_traffic_notes


class TestDecodeOnuName(unittest.TestCase):
    """decode_onu_name: entitas terpotong di akhir nama CLI."""

    def test_entitas_tanpa_titik_koma_jadi_apostrof(self):
        # "FINA NI&#039" — kode lengkap (039), hanya ";" yang hilang karena
        # cap tampilan CLI 12 karakter. Kode lama (tanpa decode) membiarkan
        # mentah; decodeHtmlEntities lama membuangnya jadi "FINA NI".
        self.assertEqual(parser.decode_onu_name("FINA NI&#039"), "FINA NI'")

    def test_entitas_lengkap_jadi_apostrof(self):
        self.assertEqual(parser.decode_onu_name("D&#039;LAUND"), "D'LAUND")
        self.assertEqual(parser.decode_onu_name("MUH RO&#039;IL"), "MUH RO'IL")

    def test_entitas_terpotong_di_tengah_kode_dibuang(self):
        # "FARIH NU&#03" — kodenya ikut terpotong (bisa 039 atau 034),
        # tidak bisa di-decode pasti; dibuang, nama lengkap dipulihkan
        # dari PPPoE (bukan ditebak di sini).
        self.assertEqual(parser.decode_onu_name("FARIH NU&#03"), "FARIH NU")
        self.assertEqual(parser.decode_onu_name("FINA NI&#0"), "FINA NI")

    def test_nama_tanpa_entitas_tidak_berubah(self):
        self.assertEqual(parser.decode_onu_name("MUHAMAD MARU"), "MUHAMAD MARU")
        self.assertEqual(parser.decode_onu_name("HERU WIBOWO"), "HERU WIBOWO")
        self.assertEqual(parser.decode_onu_name(""), "")
        self.assertEqual(parser.decode_onu_name(None), "")

    def test_kode_non_ascii_tidak_di_decode(self):
        # &#9999 di luar ASCII yang bisa dicetak — jangan jadi karakter aneh.
        self.assertEqual(parser.decode_onu_name("NAMA&#999"), "NAMA")


class TestParseEponOnuInfoDecodesEntities(unittest.TestCase):
    """parse_epon_onu_info: nama dari CLI ter-decode sebelum masuk snapshot."""

    HEADER = (
        " PON/ONU     Mac-Address    Status   Auth  Cfg     Reg-time            ONU-Name     ONU-Desc     \n"
    )

    def _text(self, rows: list[str]) -> str:
        return self.HEADER + "\n".join(rows) + "\n"

    def test_fina_ni_dari_cli_tambakrejo_pon3(self):
        # Baris riil Tambakrejo PON 0/3 (onu 5, serial b4:64:15:b3:db:0a):
        # nama 12 karakter "FINA NI&#039" + desc yang sama.
        text = self._text([
            " 3/5     b4:64:15:b3:db:0a Online    TRUE  TRUE  2026/12/04 10:00:00      FINA NI&#039 FINA NI&#039 ",
        ])
        result = parser.parse_epon_onu_info(3, text)
        self.assertEqual(result[5].name, "FINA NI'")
        self.assertEqual(result[5].serial_number, "b4:64:15:b3:db:0a")

    def test_farih_nu_entitas_terpotong_dibuang(self):
        # Tambakrejo PON 0/4 (onu 25, serial 4c:46:d1:82:4f:ef).
        text = self._text([
            " 4/25    4c:46:d1:82:4f:ef Online    TRUE  TRUE  2026/12/04 10:00:00      FARIH NU&#03 FARIH NU&#03 ",
        ])
        result = parser.parse_epon_onu_info(4, text)
        self.assertEqual(result[25].name, "FARIH NU")


class TestTargetForCustomerHsgqUnescapes(unittest.TestCase):
    """target_for_customer (hsgq): komentar PPPoE berentitas di-decode.

    Komentar PPPoE sendiri menyimpan apostrof sebagai "&#039;" (mis.
    "Fina Ni&#039;matun Kamilah"). Cabang hioso/vsol sudah meng-unescape;
    cabang hsgq (default) tidak — nama yang ditulis ke perangkat bisa
    membawa teks entitas. Setelah perbaikan, hsgq ikut meng-unescape.
    """

    def test_entitas_di_komentar_pppoe_jadi_apostrof(self):
        name, desc, truncated = target_for_customer("Fina Ni&#039;matun Kamilah", "hsgq")
        self.assertEqual(name, "FINA NI'MATUN KAMILAH")
        self.assertEqual(desc, "FINA NI'MATUN KAMILAH")
        self.assertFalse(truncated)

    def test_nama_tanpa_entitas_tidak_berubah(self):
        name, _, _ = target_for_customer("Farih Numan Hakim", "hsgq")
        self.assertEqual(name, "FARIH NUMAN HAKIM")


class TestTrafficDeletionNote(unittest.TestCase):
    """base_traffic_notes: catatan penghapusan akurat (polish #24 sisa)."""

    def test_hanya_3_des_yang_dihapus_4_des_dihitung_ulang(self):
        notes = base_traffic_notes()
        note = " ".join(notes)
        # Teks lama ("Data 3–4 Des 2026 dihapus ... tanggal itu kosong")
        # salah: 4 Des terakumulasi ulang pasca-perbaikan (773,37 GB).
        self.assertNotIn("3–4 Des 2026 dihapus", note)
        self.assertNotIn("3-4 Des 2026 dihapus", note)
        self.assertIn("Data 3 Des 2026 dihapus", note)
        self.assertIn("4 Des 2026", note)
        self.assertIn("tidak kosong", note)

    def test_catatan_lain_tetap_ada(self):
        notes = base_traffic_notes()
        self.assertEqual(len(notes), 4)
        self.assertIn("2 Des 2026", notes[0])


if __name__ == "__main__":
    unittest.main()
