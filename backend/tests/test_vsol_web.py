"""Unit test kolektor Web VSOL (`app.collector.adapters.vsol.web`).

Fixture: halaman `.html` mentah yang diambil dari OLT DIST WANGLU
(.42, V1600D-MINI) 1 Des 2026 — `tests/fixtures/vsol/`. Tidak ada akses
jaringan/device di sini; semua tes murni parsing + perakitan snapshot
(HTTP dimock di tes integrasi).

Jalankan dari /opt/jogomon/backend:
    .venv/bin/python tests/test_vsol_web.py
atau:
    .venv/bin/python -m unittest tests.test_vsol_web
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.collector.adapters.vsol.web import (  # noqa: E402
    CollectorError,
    VsolWebCollector,
    _find_table,
    _fnum,
    _parse_duration,
    _parse_onu_id,
    _parse_tables,
)
from app.models import DeviceStatus, OLT  # noqa: E402
from app.services.crypto import encrypt  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "vsol"


def _read(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8", errors="replace")


def _olt() -> OLT:
    # Kolektor butuh kredensial login web (ssh_username/ssh_password —
    # sama seperti Telnet/SSH). Password dummy terenkripsi (tidak pernah
    # dikirim ke perangkat di tes ini — HTTP dimock).
    return OLT(
        ip_address="10.0.1.42",
        web_port=80,
        name="OLT DIST WANGLU",
        ssh_username="admin",
        ssh_password=encrypt("dummy-test-password"),
    )


class TestHelpers(unittest.TestCase):
    def test_parse_onu_id(self):
        self.assertEqual(_parse_onu_id("EPON0/1:2"), (0, 1, 2))
        self.assertEqual(_parse_onu_id("GPON0/3:5"), (0, 3, 5))
        self.assertEqual(_parse_onu_id("EPON1/4:12"), (1, 4, 12))
        self.assertIsNone(_parse_onu_id("foo"))
        self.assertIsNone(_parse_onu_id(""))
        self.assertIsNone(_parse_onu_id("EPON0/1"))

    def test_parse_duration(self):
        self.assertEqual(_parse_duration("0 Days 3 Hours 57 Minutes 42 Seconds"), 14262)
        self.assertEqual(_parse_duration("2 Days 0 Hours 0 Minutes 5 Seconds"), 172805)
        self.assertEqual(_parse_duration("1 Hours 30 Minutes"), 5400)
        self.assertIsNone(_parse_duration(None))
        self.assertIsNone(_parse_duration(""))
        self.assertIsNone(_parse_duration("garbage"))

    def test_fnum(self):
        self.assertEqual(_fnum("-10.54"), -10.54)
        self.assertEqual(_fnum("1583"), 1583.0)
        self.assertIsNone(_fnum("--"))
        self.assertIsNone(_fnum("N/A"))
        self.assertIsNone(_fnum(""))
        self.assertIsNone(_fnum(None))
        self.assertIsNone(_fnum("abc"))


class TestLogin(unittest.TestCase):
    # Stub login: GET tanpa sesi mengembalikan halaman redirect 1311 byte
    # (persis yang dikembalikan .42 pada 1 Des ~16:45, sebelum login).
    STUB = (
        '<html><head><title>OLT Web Management Interface</title></head>'
        '<body><script type="text/javascript">'
        'window.top.location.href="login.html";</script></body></html>'
    )
    MENU = "<html><head><title>OLT Web Management Interface</title></head><body>" + (
        "x" * 12000
    ) + "</body></html>"

    def test_is_login_stub(self):
        self.assertTrue(VsolWebCollector._is_login_stub(self.STUB))
        self.assertTrue(
            VsolWebCollector._is_login_stub(
                '<script>window.top.location.href="login.html";</script>'
            )
        )
        # Halaman data asli: panjang, berisi EPON0 — bukan stub.
        self.assertFalse(
            VsolWebCollector._is_login_stub(_read("onustatusinfo_all.html"))
        )
        self.assertFalse(VsolWebCollector._is_login_stub(""))
        # Marker ada tapi halaman panjang (bukan stub) -> bukan stub.
        self.assertFalse(
            VsolWebCollector._is_login_stub(
                "window.top.location.href" + "y" * 5000
            )
        )

    def test_login_success(self):
        # Mock opener: login POST mengembalikan halaman menu (~29 KB).
        class _FakeResp:
            def __init__(self, body):
                self._body = body.encode()

            def read(self):
                return self._body

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        class _FakeOpener:
            def __init__(self, body):
                self._body = body
                self.calls = []

            def open(self, req, timeout=None):
                self.calls.append(req.full_url)
                return _FakeResp(self._body)

        c = VsolWebCollector(_olt())
        fake = _FakeOpener(self.MENU)
        c._opener = fake
        c._login()  # tidak raise
        self.assertEqual(len(fake.calls), 1)
        self.assertTrue(fake.calls[0].endswith("/action/main.html"))

    def test_login_stub_raises(self):
        class _FakeResp:
            def __init__(self, body):
                self._body = body.encode()

            def read(self):
                return self._body

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        class _FakeOpener:
            def __init__(self, body):
                self._body = body

            def open(self, req, timeout=None):
                return _FakeResp(self._body)

        c = VsolWebCollector(_olt())
        c._opener = _FakeOpener(self.STUB)
        with self.assertRaises(CollectorError):
            c._login()
        # Halaman terlalu pendek (bukan menu) juga gagal.
        c._opener = _FakeOpener("<html>ok</html>")
        with self.assertRaises(CollectorError):
            c._login()

    def test_request_relogin_once_then_retry(self):
        # _raw_request pertama mengembalikan stub (sesi kedaluwarsa),
        # _login dipanggil sekali, retry mengembalikan data.
        class _StubThenDataCollector(VsolWebCollector):
            def __init__(self, olt):
                super().__init__(olt)
                self.raw_calls = 0
                self.login_calls = 0

            def _raw_request(self, path, data=None):
                self.raw_calls += 1
                if self.raw_calls == 1:
                    return TestLogin.STUB
                return _read("onustatusinfo_all.html")

            def _login(self):
                self.login_calls += 1

        c = _StubThenDataCollector(_olt())
        page = c._request("/onustatusinfo.html")
        self.assertIn("EPON0/1:2", page)
        self.assertEqual(c.login_calls, 1)
        self.assertEqual(c.raw_calls, 2)

    def test_request_stub_after_relogin_raises(self):
        # Stub terus-menerus -> raise setelah satu re-login (jangan loop).
        class _AlwaysStubCollector(VsolWebCollector):
            def __init__(self, olt):
                super().__init__(olt)
                self.login_calls = 0

            def _raw_request(self, path, data=None):
                return TestLogin.STUB

            def _login(self):
                self.login_calls += 1

        c = _AlwaysStubCollector(_olt())
        with self.assertRaises(CollectorError):
            c._request("/onustatusinfo.html")
        self.assertEqual(c.login_calls, 1)

    def test_missing_credentials_raises(self):
        olt = OLT(ip_address="10.0.1.42", web_port=80, name="X")
        with self.assertRaises(CollectorError):
            VsolWebCollector(olt)


class TestSessionKey(unittest.TestCase):
    def test_harvest(self):
        self.assertEqual(
            VsolWebCollector._session_key(_read("onustatusinfo_all.html")), "gzxne"
        )
        self.assertEqual(
            VsolWebCollector._session_key(_read("systeminfo.html")), "lqess"
        )
        self.assertEqual(
            VsolWebCollector._session_key(_read("onumacinfo_g1u2.html")), "wgkrx"
        )

    def test_missing(self):
        self.assertIsNone(VsolWebCollector._session_key("<html></html>"))
        self.assertIsNone(VsolWebCollector._session_key(""))


class TestSysteminfo(unittest.TestCase):
    def test_parse(self):
        info = VsolWebCollector._parse_systeminfo(_read("systeminfo.html"))
        self.assertEqual(info["firmware"], "V1600D-MINI V1.01.51")
        self.assertEqual(info["model"], "V1600D-MINI")
        self.assertEqual(info["serial"], "V2502070279")
        self.assertEqual(info["mac"], "B4:64:15:10:1D:26")
        self.assertEqual(info["system_name"], "OLT-DIST-WANGLU")
        self.assertEqual(info["uptime"], 14262)
        self.assertEqual(info["cpu"], 9.0)
        self.assertEqual(info["memory"], 44.0)

    def test_nested_port_table_ignored(self):
        # systeminfo.html punya tabel ikon port BERSARANG di dalam tabel
        # deviceinfo — parser hanya mengembalikan 3 tabel top-level dan
        # _parse_systeminfo tetap menemukan semua label.
        tables = _parse_tables(_read("systeminfo.html"))
        self.assertEqual(len(tables), 3)
        info = VsolWebCollector._parse_systeminfo(_read("systeminfo.html"))
        self.assertIn("firmware", info)


class TestOnuStatus(unittest.TestCase):
    def test_post255_all(self):
        rows = VsolWebCollector._parse_onu_status(_read("onustatusinfo_all.html"))
        self.assertEqual(len(rows), 6)
        online = [r for r in rows if r["status"] == "Online"]
        offline = [r for r in rows if r["status"] == "Offline"]
        self.assertEqual(len(online), 5)
        self.assertEqual(len(offline), 1)

        first = rows[0]  # EPON0/1:1 — offline, Distance 0
        self.assertEqual((first["slot"], first["port"], first["onu_id"]), (0, 1, 1))
        self.assertEqual(first["mac"], "4C:46:D1:83:6B:9D")
        self.assertEqual(first["name"], "POS_RONDA_WANGLU")
        self.assertEqual(first["distance"], 0.0)
        self.assertEqual(first["rtt"], 0.0)

        second = rows[1]  # EPON0/1:2 — online
        self.assertEqual((second["slot"], second["port"], second["onu_id"]), (0, 1, 2))
        self.assertEqual(second["mac"], "80:F1:A8:21:8C:44")
        self.assertEqual(second["name"], "INTAN_JANI_PAK_LURAH_WANGLU")
        self.assertEqual(second["distance"], 1583.0)
        self.assertEqual(second["rtt"], 1062.0)

        last = rows[5]  # EPON0/2:3 — online
        self.assertEqual((last["slot"], last["port"], last["onu_id"]), (0, 2, 3))
        self.assertEqual(last["name"], "PAK_TRIYONO")
        self.assertEqual(last["distance"], 492.0)

    def test_get_pon1_only(self):
        # GET tanpa POST select=255 hanya mengembalikan PON1 (3 baris).
        rows = VsolWebCollector._parse_onu_status(_read("onustatusinfo.html"))
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(r["port"] == 1 for r in rows))

    def test_missing_table_raises(self):
        with self.assertRaises(CollectorError):
            VsolWebCollector._parse_onu_status("<html><body>kosong</body></html>")
        self.assertIsNone(_find_table("<html></html>", ["onu id", "status"]))


class TestOpm(unittest.TestCase):
    def test_post255_all(self):
        opm = VsolWebCollector._parse_opm(_read("onuopmdiag_all.html"))
        self.assertEqual(len(opm), 5)  # hanya ONU online
        r = opm[(0, 1, 2)]
        self.assertEqual(r["rx"], -10.54)
        self.assertEqual(r["tx"], 2.37)
        self.assertEqual(r["distance"], 1583.0)
        self.assertEqual(opm[(0, 1, 3)]["rx"], -9.97)
        self.assertEqual(opm[(0, 2, 1)]["rx"], -13.10)
        self.assertEqual(opm[(0, 2, 2)]["rx"], -15.44)
        self.assertEqual(opm[(0, 2, 3)]["rx"], -14.21)
        self.assertEqual(opm[(0, 2, 3)]["tx"], 2.42)
        # ONU offline tidak punya baris OPM.
        self.assertNotIn((0, 1, 1), opm)

    def test_missing_table_raises(self):
        with self.assertRaises(CollectorError):
            VsolWebCollector._parse_opm("<html></html>")


class TestMac(unittest.TestCase):
    def test_mac_table(self):
        rows = VsolWebCollector._parse_mac_table(_read("macinfo.html"))
        self.assertEqual(len(rows), 8)
        pon_rows = [r for r in rows if r["port"].startswith("PON")]
        self.assertEqual(len(pon_rows), 5)  # 5 ONU online
        # MAC OLT sendiri muncul sebagai GE1 — harus di-exclude pemanggil.
        own = [r for r in rows if r["mac"] == "B4:64:15:10:1D:26"]
        self.assertEqual(len(own), 1)
        self.assertEqual(own[0]["port"], "GE1")
        # WAN MAC EPON0/1:2 (reg 80:F1:A8:21:8C:44) = reg+5.
        wan = [r for r in rows if r["mac"] == "80:F1:A8:21:8C:49"]
        self.assertEqual(len(wan), 1)
        self.assertEqual(wan[0]["port"], "PON1")

    def test_reg_mac_plus_5(self):
        # Validasi aturan reg-MAC+5 == WAN MAC untuk 5 ONU online.
        status = VsolWebCollector._parse_onu_status(_read("onustatusinfo_all.html"))
        mac_rows = VsolWebCollector._parse_mac_table(_read("macinfo.html"))
        wan_macs = {r["mac"] for r in mac_rows if r["port"].startswith("PON")}

        def _plus5(mac: str) -> str:
            parts = [int(p, 16) for p in mac.split(":")]
            n = (int.from_bytes(bytes(parts), "big") + 5) & 0xFFFFFFFFFFFF
            return ":".join(f"{b:02X}" for b in n.to_bytes(6, "big"))

        for row in status:
            if row["status"] == "Online":
                self.assertIn(_plus5(row["mac"]), wan_macs, row["mac"])

    def test_onu_mac_direct(self):
        mac = VsolWebCollector._parse_onu_mac(_read("onumacinfo_g1u2.html"))
        self.assertEqual(mac, "80:F1:A8:21:8C:49")

    def test_onu_mac_missing(self):
        self.assertIsNone(VsolWebCollector._parse_onu_mac("<html></html>"))

    def test_onu_mac_lowercase_normalized(self):
        # Halaman .26 memakai MAC huruf kecil — dinormalisasi ke besar.
        page = (
            '<table border="1"><tr><td>ONU ID</td><td>VLAN ID</td>'
            "<td>MAC Address</td><td>Type</td></tr>"
            "<tr><td>EPON0/1:1</td><td>1</td><td>b4:64:15:b2:d7:9d</td>"
            "<td>Dynamic</td></tr></table>"
        )
        self.assertEqual(
            VsolWebCollector._parse_onu_mac(page), "B4:64:15:B2:D7:9D"
        )


class TestRowToOnu(unittest.TestCase):
    def test_online(self):
        row = {
            "slot": 0, "port": 1, "onu_id": 2, "status": "Online",
            "mac": "80:F1:A8:21:8C:44", "name": "INTAN_JANI_PAK_LURAH_WANGLU",
            "distance": 1583.0, "rtt": 1062.0,
        }
        onu = VsolWebCollector._row_to_onu(row)
        self.assertEqual(onu.status, DeviceStatus.ONLINE)
        self.assertEqual(onu.name, "INTAN_JANI_PAK_LURAH_WANGLU")
        self.assertEqual(onu.distance, 1583.0)
        self.assertEqual(onu.serial_number, "80:F1:A8:21:8C:44")
        self.assertIsNone(onu.rx_power)  # diisi dari OPM
        self.assertIsNone(onu.deregister_reason)

    def test_offline_distance_zero_becomes_none(self):
        row = {
            "slot": 0, "port": 1, "onu_id": 1, "status": "Offline",
            "mac": "4C:46:D1:83:6B:9D", "name": "POS_RONDA_WANGLU",
            "distance": 0.0, "rtt": 0.0,
        }
        onu = VsolWebCollector._row_to_onu(row)
        self.assertEqual(onu.status, DeviceStatus.OFFLINE)
        self.assertIsNone(onu.distance)  # 0 = tidak terukur, bukan 0 meter
        self.assertEqual(onu.name, "POS_RONDA_WANGLU")

    def test_name_empty_or_na_becomes_none(self):
        for name in ("", "NA", "na", "  "):
            row = {
                "slot": 0, "port": 1, "onu_id": 9, "status": "Online",
                "mac": "AA:BB:CC:DD:EE:FF", "name": name,
                "distance": 100.0, "rtt": 80.0,
            }
            self.assertIsNone(VsolWebCollector._row_to_onu(row).name, name)

    def test_loop_detected_is_offline(self):
        row = {
            "slot": 0, "port": 1, "onu_id": 9, "status": "LoopDetected",
            "mac": "AA:BB:CC:DD:EE:FF", "name": None,
            "distance": None, "rtt": None,
        }
        self.assertEqual(
            VsolWebCollector._row_to_onu(row).status, DeviceStatus.OFFLINE
        )

    def test_mac_normalized_uppercase(self):
        # Halaman .26 memakai MAC huruf kecil — kolektor menormalisasi ke
        # huruf besar (konsisten dengan Telnet/SSH).
        row = {
            "slot": 0, "port": 1, "onu_id": 1, "status": "Online",
            "mac": "b4:64:15:b2:d7:98", "name": "ARI_BUDIONO",
            "distance": 485.0, "rtt": 400.0,
        }
        self.assertEqual(
            VsolWebCollector._row_to_onu(row).serial_number, "B4:64:15:B2:D7:98"
        )

    def test_unknown_status(self):
        row = {
            "slot": 0, "port": 1, "onu_id": 9, "status": "Weird",
            "mac": "AA:BB:CC:DD:EE:FF", "name": None,
            "distance": None, "rtt": None,
        }
        self.assertEqual(
            VsolWebCollector._row_to_onu(row).status, DeviceStatus.UNKNOWN
        )


class _FixtureCollector(VsolWebCollector):
    """Kolektor yang HTTP-nya dimock dari fixture (tanpa device)."""

    def __init__(self, olt: OLT, pages: dict) -> None:
        super().__init__(olt)
        self._pages = pages

    def _login(self) -> None:
        pass  # mock: tidak ada device di tes ini

    def _get(self, path: str) -> str:
        return self._pages[("GET", path)]

    def _post_select_all(self, path: str) -> str:
        return self._pages[("POST", path)]


class TestSnapshotAssembly(unittest.TestCase):
    def test_collect_from_fixtures(self):
        pages = {
            ("GET", "/systeminfo.html"): _read("systeminfo.html"),
            ("POST", "/onustatusinfo.html"): _read("onustatusinfo_all.html"),
            ("POST", "/onuopmdiag.html"): _read("onuopmdiag_all.html"),
        }
        snap = _FixtureCollector(_olt(), pages)._collect_blocking()
        self.assertTrue(snap.reachable)
        self.assertEqual(snap.firmware, "V1600D-MINI V1.01.51")
        self.assertEqual(snap.uptime, 14262)
        self.assertEqual(snap.cpu_usage, 9.0)
        self.assertEqual(snap.memory_usage, 44.0)
        self.assertEqual(len(snap.pons), 2)
        self.assertEqual(snap.onu_count, 6)

        pon1 = [p for p in snap.pons if p.port == 1][0]
        pon2 = [p for p in snap.pons if p.port == 2][0]
        self.assertEqual(len(pon1.onus), 3)
        self.assertEqual(len(pon2.onus), 3)

        onu12 = [o for o in pon1.onus if o.onu_id == 2][0]
        self.assertEqual(onu12.status, DeviceStatus.ONLINE)
        self.assertEqual(onu12.name, "INTAN_JANI_PAK_LURAH_WANGLU")
        self.assertEqual(onu12.rx_power, -10.54)
        self.assertEqual(onu12.tx_power, 2.37)
        self.assertEqual(onu12.distance, 1583.0)

        onu11 = [o for o in pon1.onus if o.onu_id == 1][0]
        self.assertEqual(onu11.status, DeviceStatus.OFFLINE)
        self.assertIsNone(onu11.distance)
        self.assertIsNone(onu11.rx_power)  # offline: tidak ada baris OPM

    def test_collect_opm_failure_is_best_effort(self):
        # OPM gagal -> snapshot tetap ada, RX/TX None (status/nama/distance
        # tetap). HTTP OPM dimock gagal dengan CollectorError.
        class _OpmFailCollector(_FixtureCollector):
            def _post_select_all(self, path: str) -> str:
                if path == "/onuopmdiag.html":
                    raise CollectorError("mock OPM gagal")
                return super()._post_select_all(path)

        pages = {
            ("GET", "/systeminfo.html"): _read("systeminfo.html"),
            ("POST", "/onustatusinfo.html"): _read("onustatusinfo_all.html"),
            ("POST", "/onuopmdiag.html"): _read("onuopmdiag_all.html"),
        }
        snap = _OpmFailCollector(_olt(), pages)._collect_blocking()
        self.assertEqual(snap.onu_count, 6)
        self.assertTrue(all(o.rx_power is None for p in snap.pons for o in p.onus))


class TestPostSelectAll(unittest.TestCase):
    def test_harvests_session_key_and_posts_fields(self):
        # _post_select_all: GET dulu (harvest SessionKey), lalu POST dengan
        # select=255, who=100, SessionKey fresh.
        class _CaptureCollector(VsolWebCollector):
            def __init__(self, olt: OLT) -> None:
                super().__init__(olt)
                self.calls: list[tuple[str, bytes | None]] = []

            def _request(self, path: str, data: bytes | None = None) -> str:
                self.calls.append((path, data))
                if data is None:
                    return "<script>SessionKey.value = 'abcde';</script>"
                return _read("onustatusinfo_all.html")

        c = _CaptureCollector(_olt())
        page = c._post_select_all("/onustatusinfo.html")
        self.assertIn("EPON0/1:2", page)
        self.assertEqual(len(c.calls), 2)
        self.assertEqual(c.calls[0], ("/onustatusinfo.html", None))
        path, data = c.calls[1]
        self.assertEqual(path, "/onustatusinfo.html")
        body = (data or b"").decode()
        self.assertIn("select=255", body)
        self.assertIn("who=100", body)
        self.assertIn("SessionKey=abcde", body)

    def test_scheme_from_web_port(self):
        http_olt = OLT(
            ip_address="10.0.1.42", web_port=80, name="WANGLU",
            ssh_username="admin", ssh_password=encrypt("dummy"),
        )
        self.assertEqual(VsolWebCollector(http_olt)._base, "http://10.0.1.42:80/action")
        https_olt = OLT(
            ip_address="10.101.1.26", web_port=443, name="NGABEAN",
            ssh_username="admin", ssh_password=encrypt("dummy"),
        )
        self.assertEqual(
            VsolWebCollector(https_olt)._base, "https://10.101.1.26:443/action"
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
