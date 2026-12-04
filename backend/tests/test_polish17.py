"""Unit test polish 17 (UX audit 4 Des 2026) — bagian backend.

- #14: decode entitas HTML (HIOSO onutable + verify rename HSGQ). Tanpa
  unescape, nama berapostrof ("FINA NI'MAH") gagal verify (FAILED-verify
  palsu) dan tampil mentah di UI ("FINA NI&#039;...").
- #20: duplicate_of_map — baris stale duplikat serial (Sraten: 1 live +
  1 stale per serial, nomor ONU berbeda).
- #24: onu_traffic_reconciles — penjaga rekonsiliasi trafik per-ONU vs
  uplink (artefak 3 Des 2026: jumlah per-ONU 119x uplink Balongan).

Test ini GAGAL di kode lama (tanpa guard/unescape/duplicate) dan LOLOS di
kode baru — kecuali test "sehat" yang lolos di keduanya (regresi).
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.api.olts import duplicate_of_map
from app.collector.base import (
    DeviceStatus,
    OLTSnapshot,
    ONUData,
    PONData,
    PollingProtocol,
    PortStatus,
    UplinkData,
)
from app.collector.scheduler import onu_traffic_reconciles
from app.models import ONU
from app.services.auto_naming import HiosoWeb, rename_hsgq

NOW = datetime(2026, 12, 4, 10, 0, tzinfo=timezone.utc)


def _onu(onu_id, serial, name, live_hours_ago, *, status=DeviceStatus.ONLINE):
    return ONU(
        id=uuid.uuid4(),
        pon_id=uuid.uuid4(),
        onu_id=onu_id,
        serial_number=serial,
        name=name,
        status=status,
        last_seen_live=NOW - timedelta(hours=live_hours_ago),
        created_at=NOW - timedelta(days=30),
    )


def _snap(uplink_in, uplink_out, onu_rates):
    """Snapshot: uplink (in=download, out=upload) + rate per-ONU."""
    pons = [
        PONData(
            slot=0,
            port=1,
            status=PortStatus.ONLINE,
            onus=[
                ONUData(onu_id=i + 1, traffic_in_mbps=rin, traffic_out_mbps=rout)
                for i, (rin, rout) in enumerate(onu_rates)
            ],
        )
    ]
    return OLTSnapshot(
        protocol=PollingProtocol.SNMP,
        reachable=True,
        uplinks=[
            UplinkData(
                name="GE01",
                traffic_in_mbps=uplink_in,
                traffic_out_mbps=uplink_out,
            )
        ],
        pons=pons,
    )


class TestDuplicateOfMap:
    def test_live_stale_pair_sraten(self):
        # Kasus nyata Sraten PON 0/4: serial b4:64:15:b3:b1:72 di ONU 20
        # (live, "IFA (BURJO M...") dan ONU 26 (stale, "ONU04/26").
        live = _onu(20, "b4:64:15:b3:b1:72", "IFA (BURJO M", 0.1)
        stale = _onu(26, "b4:64:15:b3:b1:72", "ONU04/26", 17)
        assert duplicate_of_map([live, stale], NOW) == {stale.id: "20"}

    def test_tidak_ada_duplikat(self):
        a = _onu(1, "aa:bb:cc:dd:ee:01", "A", 0.1)
        b = _onu(2, "aa:bb:cc:dd:ee:02", "B", 0.1)
        assert duplicate_of_map([a, b], NOW) == {}

    def test_semua_stale_tidak_ditandai(self):
        # Tidak ada baris live untuk serial itu — tidak bisa menunjuk
        # "duplikat dari ONU <n>" (fail-closed: jangan menandai).
        a = _onu(18, "aa:bb:cc:dd:ee:ff", "X", 17)
        b = _onu(27, "aa:bb:cc:dd:ee:ff", "Y", 20)
        assert duplicate_of_map([a, b], NOW) == {}

    def test_stale_serial_lain_tidak_kena(self):
        live = _onu(18, "aa:bb:cc:dd:ee:ff", "HABIBI", 0.1)
        stale_other = _onu(5, "aa:bb:cc:dd:ee:99", "ONU01/05", 17)
        assert duplicate_of_map([live, stale_other], NOW) == {}

    def test_serial_kosong_diabaikan(self):
        a = _onu(1, None, "A", 0.1)
        b = _onu(2, None, "B", 17)
        assert duplicate_of_map([a, b], NOW) == {}


class TestOnuTrafficReconciles:
    def test_sehat_balongan_live(self):
        # Live 4 Des ~10:30 WIB: Σ ONU.out 184,9 ≈ uplink.in 181,8;
        # Σ ONU.in 15,1 ≈ uplink.out 14,8 (selisih <2%).
        ok, why = onu_traffic_reconciles(_snap(181.8, 14.8, [(0.08, 1.0)] * 180))
        assert ok, why

    def test_balongan_3des_upload_kembung(self):
        # 3 Des 2026: Σ ONU.in setara ~2.900 Mbps vs uplink.out 17,8 Mbps
        # (119x). Download normal (Σ ONU.out 72,5 vs uplink.in 172,7).
        ok, why = onu_traffic_reconciles(_snap(172.7, 17.8, [(20.0, 0.5)] * 145))
        assert not ok
        assert "ONU.in" in why

    def test_download_kembung(self):
        ok, why = onu_traffic_reconciles(_snap(50.0, 40.0, [(1.0, 30.0)] * 10))
        assert not ok
        assert "ONU.out" in why

    def test_tanpa_trafik(self):
        ok, _ = onu_traffic_reconciles(_snap(100.0, 10.0, [(None, None)] * 5))
        assert ok

    def test_olt_sepi_tidak_false_positive(self):
        # Uplink 0 + ONU kecil (0,05/0,1 Mbps) — ambang absolut 20 Mbps
        # melindungi dari false positive saat OLT sepi.
        ok, _ = onu_traffic_reconciles(_snap(0.0, 0.0, [(0.05, 0.1)] * 10))
        assert ok

    def test_uplink_nol_onu_ramai(self):
        # Uplink 0 tapi Σ ONU 50 Mbps = tidak mungkin (trafik ONU lewat
        # uplink) — tetap ditandai.
        ok, _ = onu_traffic_reconciles(_snap(0.0, 0.0, [(5.0, 5.0)] * 10))
        assert not ok


class TestHtmlEntityDecode:
    def test_hioso_onutable_unescape(self):
        # Halaman .asp HIOSO mengembalikan nama berapostrof sebagai entitas.
        web = HiosoWeb("10.0.0.1", 80, "admin", "x")
        row = "'0/3:1','FINA NI&#039;MAH'" + ",'x'" * 20
        row2 = "'0/3:2','BUDI'" + ",'x'" * 20
        page = "var onutable = new Array(%s,%s);" % (row, row2)
        web._req = lambda *a, **k: (200, "", page)
        names, err = web.get_onu_names()
        assert err is None
        assert names[(3, 1)] == "FINA NI'MAH"
        assert names[(3, 2)] == "BUDI"

    def test_rename_hsgq_verify_unescape(self):
        # Perangkat mengembalikan "FINA NI&#039;MAH" padahal target
        # "FINA NI'MAH" — kode lama: FAILED-verify palsu. Kode baru:
        # "renamed".
        calls = {"n": 0}

        def fake_call(method, url, body=None, timeout=20, **kw):
            calls["n"] += 1
            if "base-info" in url and calls["n"] == 1:
                return 200, {"data": {"onu_name": "ONU03/05", "onu_desc": ""}}, ""
            if "form=config" in url and method == "GET":
                return 200, {"data": {"fec_mode": 1}}, ""
            if method == "POST":
                return 200, {"code": 1}, ""
            return 200, {"data": {"onu_name": "FINA NI&#039;MAH", "onu_desc": ""}}, ""

        web = SimpleNamespace(call=fake_call)
        result, detail = rename_hsgq(web, 3, 5, "FINA NI'MAH", "")
        assert result == "renamed", detail

    def test_rename_hsgq_precheck_unescape(self):
        # Nama sudah benar di perangkat (dalam bentuk entitas) — harus
        # "skipped-already-correct", bukan rename ulang.
        def fake_call(method, url, body=None, timeout=20, **kw):
            return 200, {"data": {"onu_name": "D&#039;LAUND", "onu_desc": "x"}}, ""

        web = SimpleNamespace(call=fake_call)
        result, _ = rename_hsgq(web, 3, 12, "D'LAUND", "x")
        assert result == "skipped-already-correct"
