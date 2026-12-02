"""Unit test provisioning ONU (Fase 2B #6, HSGQ EPON).

Murni logika + parsing + konstruksi perintah CLI — tidak ada akses
jaringan/device di sini. Fixture `show` diambil dari probe live Ngawen
(2 Des 2026, `hsgq_cli_level3_probe.py`).

Jalankan dari /opt/jogomon/backend:
    .venv/bin/python tests/test_provisioning.py
atau:
    .venv/bin/python -m unittest tests.test_provisioning
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.models import OLT  # noqa: E402
from app.services.crypto import encrypt  # noqa: E402
from app.services.provisioning import (  # noqa: E402
    MAX_BATCH,
    ProvisioningError,
    build_commands,
    expected_after,
    is_sraten,
    onu_matches_conditions,
    parse_show_onu_info,
    parse_show_port_rate_limit,
    parse_show_port_vlan,
    resolve_naming_pattern,
    validate_conditions,
    validate_template,
    verify_after,
)

# --- Fixture: output `show` asli dari Ngawen ONU 1/1 (SRI UTOMO) ---

SHOW_ONU_INFO = """----------------------------------------------------------------------------------------------------
 PON ID                        : 1
 ONU ID                        : 1
 ONU LLID                      : 0
 ONU Name                      : SRI UTOMO
 Authrize mode                 : mac
 Authrize state                : TRUE
 Status                        : Online
 ONU type                      : 1ge3fe
 ONU RTT                       : 1183
 ONU Distance(m)               : 1782
 Mac address                   : c0:d0:ff:0e:f8:70
 LOID                          : ZXICFF0EF868
Password: <redacted>
 Upgrade Type                  :
 CTC Version                   : 3.0
 ONU description               : SRI UTOMO
 ONU Upgrade status            : 0
 ONU vendor                    : ZXIC
 ONU model                     : F663
 ONU Extend model              : F663NV3a
 ONU chipset                   : 038c(9127)
 ONU Software version          : V1.0.0P1T6
 ONU Hardware version          : V3.1
 ONU Firmware version          :
 ONU Device Type               : HGU
 ONU GE ports                  : 1
 ONU FE ports                  : 3
 ONU VoIP ports                : 1
 ONU WLAN ports                : 1
 ONU USB ports                 : 1
 ONU IPv6 Support              : 1
 ONU Power control             : 2
 ONU Service SLA               : 1
----------------------------------------------------------------------------------------------------"""

SHOW_PORT_RATE_LIMIT = """ ONU : 1:1
----------------------------------------------------------------------------------------------------
rate limit configration
 Port ID         egress bandwidth(cir pir)      ingress bandwidth
----------------------------------------------------------------------------------------------------
 port1           0              0               0
 port2           0              0               0
 port3           0              0               0
 port4           0              0               0
----------------------------------------------------------------------------------------------------"""

SHOW_PORT_RATE_LIMIT_SET = """ ONU : 1:1
----------------------------------------------------------------------------------------------------
rate limit configration
 Port ID         egress bandwidth(cir pir)      ingress bandwidth
----------------------------------------------------------------------------------------------------
 port1           10240          0               5120
 port2           0              0               0
----------------------------------------------------------------------------------------------------"""

SHOW_PORT_VLAN = """ ONU : 1:1
----------------------------------------------------------------------------------------------------
 Port ID         Mode            Default Vlan
----------------------------------------------------------------------------------------------------
 port1           transparent
 port2           transparent
 port3           transparent
 port4           transparent
----------------------------------------------------------------------------------------------------"""

SHOW_PORT_VLAN_TAG = """ ONU : 1:1
----------------------------------------------------------------------------------------------------
 Port ID         Mode            Default Vlan
----------------------------------------------------------------------------------------------------
 port1           tag             100
 port2           transparent
----------------------------------------------------------------------------------------------------"""


def _olt(ip="10.0.1.6", name="OLT NGAWEN"):
    return OLT(
        ip_address=ip,
        name=name,
        vendor="HSGQ-E04MID",
        ssh_username="admin",
        ssh_password=encrypt("dummy"),
    )


class TestMatching(unittest.TestCase):
    def test_all_null_matches_everything(self):
        self.assertTrue(
            onu_matches_conditions(pon_port=3, serial_number="aa:bb", name="X", conditions={})
        )
        self.assertTrue(
            onu_matches_conditions(pon_port=1, serial_number=None, name=None, conditions=None)
        )

    def test_pon_filter(self):
        c = {"pon": [1, 2]}
        self.assertTrue(onu_matches_conditions(pon_port=1, serial_number=None, name=None, conditions=c))
        self.assertTrue(onu_matches_conditions(pon_port=2, serial_number=None, name=None, conditions=c))
        self.assertFalse(onu_matches_conditions(pon_port=3, serial_number=None, name=None, conditions=c))

    def test_sn_pattern_case_insensitive(self):
        c = {"sn_pattern": "C0:D0"}
        self.assertTrue(onu_matches_conditions(pon_port=1, serial_number="c0:d0:ff:0e:f8:70", name=None, conditions=c))
        self.assertFalse(onu_matches_conditions(pon_port=1, serial_number="aa:bb:cc:dd:ee:ff", name=None, conditions=c))
        # Serial kosong tidak cocok dengan pola SN.
        self.assertFalse(onu_matches_conditions(pon_port=1, serial_number=None, name=None, conditions=c))

    def test_name_pattern_case_insensitive(self):
        c = {"name_pattern": "sri"}
        self.assertTrue(onu_matches_conditions(pon_port=1, serial_number=None, name="SRI UTOMO", conditions=c))
        self.assertFalse(onu_matches_conditions(pon_port=1, serial_number=None, name="BUDI", conditions=c))

    def test_combined_conditions_all_must_match(self):
        c = {"pon": [1], "sn_pattern": "c0:d0", "name_pattern": "sri"}
        self.assertTrue(
            onu_matches_conditions(pon_port=1, serial_number="c0:d0:ff:0e:f8:70", name="SRI UTOMO", conditions=c)
        )
        # PON cocok tapi nama tidak -> tidak cocok.
        self.assertFalse(
            onu_matches_conditions(pon_port=1, serial_number="c0:d0:ff:0e:f8:70", name="BUDI", conditions=c)
        )


class TestValidateConditions(unittest.TestCase):
    def test_onu_type_rejected(self):
        # Gate: onu_type tidak bisa dievaluasi (tipe tidak ada di DB) ->
        # ditolak tegas, bukan diabaikan diam-diam.
        with self.assertRaises(ProvisioningError) as ctx:
            validate_conditions({"onu_type": "1ge3fe"})
        self.assertIn("onu_type", str(ctx.exception))

    def test_pon_range(self):
        validate_conditions({"pon": [1, 4]})
        with self.assertRaises(ProvisioningError):
            validate_conditions({"pon": [0]})
        with self.assertRaises(ProvisioningError):
            validate_conditions({"pon": [5]})
        with self.assertRaises(ProvisioningError):
            validate_conditions({"pon": []})
        with self.assertRaises(ProvisioningError):
            validate_conditions({"pon": "1"})

    def test_empty_pattern_rejected(self):
        with self.assertRaises(ProvisioningError):
            validate_conditions({"sn_pattern": "  "})


class TestValidateTemplate(unittest.TestCase):
    def test_rate_range(self):
        validate_template({"speed_down_kbps": 128})
        validate_template({"speed_down_kbps": 1024000})
        validate_template({"speed_up_kbps": 10240})
        with self.assertRaises(ProvisioningError):
            validate_template({"speed_down_kbps": 127})
        with self.assertRaises(ProvisioningError):
            validate_template({"speed_down_kbps": 1024001})
        with self.assertRaises(ProvisioningError):
            validate_template({"speed_up_kbps": 0})
        with self.assertRaises(ProvisioningError):
            validate_template({"speed_down_kbps": "10240"})

    def test_vlan_range(self):
        validate_template({"vlan": 1})
        validate_template({"vlan": 4094})
        with self.assertRaises(ProvisioningError):
            validate_template({"vlan": 0})
        with self.assertRaises(ProvisioningError):
            validate_template({"vlan": 4095})

    def test_naming_variables(self):
        validate_template({"naming_pattern": "{pppoe}"})
        validate_template({"naming_pattern": "PAKET-{pon}-{onu}-{sn}"})
        with self.assertRaises(ProvisioningError):
            validate_template({"naming_pattern": "{zone} {wifi}"})
        with self.assertRaises(ProvisioningError):
            validate_template({"naming_pattern": "   "})


class TestNamingPattern(unittest.TestCase):
    def test_all_variables(self):
        out = resolve_naming_pattern(
            "{pppoe}-{olt}-{pon}-{onu}-{sn}",
            pppoe="budi99", olt_name="OLT NGAWEN", pon=2, onu=5,
            sn="c0:d0:ff:0e:f8:70",
        )
        # Nama penuhnya 44 karakter -> dipotong cap HSGQ 26.
        self.assertEqual(out, "BUDI99-OLT NGAWEN-2-5-C0:D")
        self.assertEqual(len(out), 26)

    def test_pppoe_missing_returns_none(self):
        # {pppoe} diminta tapi username tidak ditemukan -> None (dilewati,
        # bukan ditebak).
        self.assertIsNone(
            resolve_naming_pattern(
                "{pppoe}", pppoe=None, olt_name="OLT NGAWEN", pon=1, onu=1, sn="aa",
            )
        )

    def test_no_pattern_returns_none(self):
        self.assertIsNone(
            resolve_naming_pattern(
                None, pppoe="x", olt_name="O", pon=1, onu=1, sn="aa",
            )
        )
        self.assertIsNone(
            resolve_naming_pattern(
                "", pppoe="x", olt_name="O", pon=1, onu=1, sn="aa",
            )
        )

    def test_uppercase_and_cap_26(self):
        out = resolve_naming_pattern(
            "{pppoe}_paket_internet_keluarga_besar",
            pppoe="sri_utomo_jonggrangan", olt_name="O", pon=1, onu=1, sn="aa",
        )
        # "SRI_UTOMO_JONGGRANGAN_PAKET..." dipotong tepat di 26 karakter.
        self.assertEqual(out, "SRI_UTOMO_JONGGRANGAN_PAKE")
        self.assertEqual(len(out), 26)


class TestBuildCommands(unittest.TestCase):
    def test_full_template_exact_strings(self):
        cmds = build_commands(
            pon=1, onu=1,
            template={
                "naming_pattern": "{pppoe}",
                "speed_down_kbps": 10240,
                "speed_up_kbps": 5120,
                "vlan": 100,
            },
            resolved_name="BUDI99",
        )
        # Urutan: name -> description -> egress(down) -> ingress(up) -> vlan.
        self.assertEqual(
            cmds,
            [
                "name BUDI99",
                'description "BUDI99"',
                "port-rate-limit 1 egress cir 10240",
                "port-rate-limit 1 ingress bandwidth 5120",
                "port-vlan 1 mode tag 100",
            ],
        )

    def test_speed_only(self):
        cmds = build_commands(
            pon=2, onu=3,
            template={"speed_down_kbps": 20480},
            resolved_name=None,
        )
        self.assertEqual(cmds, ["port-rate-limit 1 egress cir 20480"])

    def test_vlan_only(self):
        cmds = build_commands(
            pon=1, onu=1, template={"vlan": 200}, resolved_name=None,
        )
        self.assertEqual(cmds, ["port-vlan 1 mode tag 200"])

    def test_zone_produces_no_command(self):
        # zone disimpan saja — tidak ada perintah CLI untuknya di MVP.
        cmds = build_commands(
            pon=1, onu=1, template={"zone": "Zona 1"}, resolved_name=None,
        )
        self.assertEqual(cmds, [])

    def test_empty_template_no_commands(self):
        self.assertEqual(
            build_commands(pon=1, onu=1, template={}, resolved_name=None), []
        )
        self.assertEqual(
            build_commands(pon=1, onu=1, template=None, resolved_name=None), []
        )

    def test_port_is_always_1(self):
        # MVP hanya menyentuh port 1 (GE utama); PON/ONU tidak mengubah port.
        cmds = build_commands(
            pon=3, onu=12,
            template={"speed_down_kbps": 10240, "vlan": 50},
            resolved_name=None,
        )
        for c in cmds:
            self.assertIn(" 1 ", c)


class TestParsing(unittest.TestCase):
    def test_parse_show_onu_info(self):
        d = parse_show_onu_info(SHOW_ONU_INFO)
        self.assertEqual(d["name"], "SRI UTOMO")
        self.assertEqual(d["description"], "SRI UTOMO")
        self.assertEqual(d["onu_type"], "1ge3fe")
        self.assertEqual(d["status"], "online")
        self.assertEqual(d["vendor"], "ZXIC")
        self.assertEqual(d["model"], "F663")

    def test_parse_show_onu_info_offline(self):
        d = parse_show_onu_info(SHOW_ONU_INFO.replace("Status                        : Online", "Status                        : Offline"))
        self.assertEqual(d["status"], "offline")

    def test_parse_show_port_rate_limit_all_zero(self):
        d = parse_show_port_rate_limit(SHOW_PORT_RATE_LIMIT)
        self.assertEqual(d[1], {"egress_cir": 0, "egress_pir": 0, "ingress": 0})
        self.assertEqual(d[4], {"egress_cir": 0, "egress_pir": 0, "ingress": 0})

    def test_parse_show_port_rate_limit_set(self):
        d = parse_show_port_rate_limit(SHOW_PORT_RATE_LIMIT_SET)
        self.assertEqual(d[1], {"egress_cir": 10240, "egress_pir": 0, "ingress": 5120})

    def test_parse_show_port_vlan_transparent(self):
        d = parse_show_port_vlan(SHOW_PORT_VLAN)
        self.assertEqual(d[1], {"mode": "transparent", "default_vlan": None})
        self.assertEqual(d[4], {"mode": "transparent", "default_vlan": None})

    def test_parse_show_port_vlan_tag(self):
        d = parse_show_port_vlan(SHOW_PORT_VLAN_TAG)
        self.assertEqual(d[1], {"mode": "tag", "default_vlan": 100})
        self.assertEqual(d[2], {"mode": "transparent", "default_vlan": None})


class TestVerifyAfter(unittest.TestCase):
    def _before(self):
        return {
            "name": "SRI UTOMO",
            "description": "SRI UTOMO",
            "rate": parse_show_port_rate_limit(SHOW_PORT_RATE_LIMIT),
            "vlan": parse_show_port_vlan(SHOW_PORT_VLAN),
        }

    def test_verify_ok_full_template(self):
        before = self._before()
        template = {
            "speed_down_kbps": 10240,
            "speed_up_kbps": 5120,
            "vlan": 100,
        }
        after_live = {
            "name": "BUDI99",
            "description": "BUDI99",
            "rate": parse_show_port_rate_limit(SHOW_PORT_RATE_LIMIT_SET),
            "vlan": parse_show_port_vlan(SHOW_PORT_VLAN_TAG),
        }
        ok, mismatches = verify_after(
            before=before, after_live=after_live,
            template=template, resolved_name="BUDI99",
        )
        self.assertTrue(ok)
        self.assertEqual(mismatches, [])

    def test_verify_fails_on_rate_mismatch(self):
        before = self._before()
        template = {"speed_down_kbps": 10240}
        after_live = {
            "name": "SRI UTOMO",
            "description": "SRI UTOMO",
            "rate": parse_show_port_rate_limit(SHOW_PORT_RATE_LIMIT),
            "vlan": parse_show_port_vlan(SHOW_PORT_VLAN),
        }
        ok, mismatches = verify_after(
            before=before, after_live=after_live,
            template=template, resolved_name=None,
        )
        self.assertFalse(ok)
        self.assertTrue(any("egress cir" in m for m in mismatches))

    def test_verify_fails_on_vlan_mismatch(self):
        before = self._before()
        template = {"vlan": 100}
        after_live = {
            "name": "SRI UTOMO",
            "description": "SRI UTOMO",
            "rate": parse_show_port_rate_limit(SHOW_PORT_RATE_LIMIT),
            "vlan": parse_show_port_vlan(SHOW_PORT_VLAN),
        }
        ok, mismatches = verify_after(
            before=before, after_live=after_live,
            template=template, resolved_name=None,
        )
        self.assertFalse(ok)
        self.assertTrue(any("vlan" in m for m in mismatches))

    def test_verify_fails_on_name_mismatch(self):
        before = self._before()
        after_live = dict(before)
        after_live["name"] = "LAIN"
        ok, mismatches = verify_after(
            before=before, after_live=after_live,
            template={}, resolved_name="BUDI99",
        )
        self.assertFalse(ok)
        self.assertTrue(any("nama" in m for m in mismatches))

    def test_verify_ignores_unchanged_fields(self):
        # Template hanya ubah VLAN; rate/nama yang sudah benar tidak diperiksa
        # ulang sebagai kegagalan (hanya field template yang diperiksa).
        before = self._before()
        template = {"vlan": 100}
        after_live = {
            "name": "SRI UTOMO",
            "description": "SRI UTOMO",
            "rate": parse_show_port_rate_limit(SHOW_PORT_RATE_LIMIT_SET),
            "vlan": parse_show_port_vlan(SHOW_PORT_VLAN_TAG),
        }
        ok, _ = verify_after(
            before=before, after_live=after_live,
            template=template, resolved_name=None,
        )
        self.assertTrue(ok)


class TestSafetyGates(unittest.TestCase):
    def test_max_batch_is_5(self):
        self.assertEqual(MAX_BATCH, 5)

    def test_sraten_rejected_by_ip(self):
        olt = _olt(ip="10.0.1.22", name="OLT DIST SRATEN-KALIKOTES-NGINGAS")
        self.assertTrue(is_sraten(olt))

    def test_sraten_rejected_by_name(self):
        # Nama saja cukup (kalau IP berubah, nama tetap menangkapnya).
        olt = _olt(ip="10.9.9.9", name="OLT DIST SRATEN-KALIKOTES-NGINGAS")
        self.assertTrue(is_sraten(olt))

    def test_non_sraten_ok(self):
        self.assertFalse(is_sraten(_olt(ip="10.0.1.6", name="OLT NGAWEN")))
        self.assertFalse(is_sraten(_olt(ip="10.0.1.10", name="OLT GUMULAN")))

    def test_whitelist_rejects_forbidden_commands(self):
        # Gate 5: perintah di luar whitelist tidak pernah dibangun/dikirim.
        from app.services.provisioning import _assert_whitelisted

        for bad in (
            "deregister",
            "no port-rate-limit 1",
            "factory-reset",
            "delete",
            "reboot-all",
            "config-save task",
            "write memory",
            "shutdown",
        ):
            with self.assertRaises(ProvisioningError, msg=bad):
                _assert_whitelisted(bad)

    def test_whitelist_accepts_allowed_commands(self):
        from app.services.provisioning import _assert_whitelisted

        for good in (
            "name BUDI",
            'description "BUDI"',
            "port-rate-limit 1 egress cir 10240",
            "port-rate-limit 1 ingress bandwidth 5120",
            "port-vlan 1 mode tag 100",
            "port-vlan 1 mode transparent",
            "reboot",
            "save",
        ):
            _assert_whitelisted(good)


class TestExpectedAfter(unittest.TestCase):
    def test_expected_after_keeps_unset_fields(self):
        before = {
            "name": "SRI UTOMO",
            "description": "SRI UTOMO",
            "rate": parse_show_port_rate_limit(SHOW_PORT_RATE_LIMIT_SET),
            "vlan": parse_show_port_vlan(SHOW_PORT_VLAN_TAG),
        }
        after = expected_after(before=before, template={}, resolved_name=None)
        self.assertEqual(after["name"], "SRI UTOMO")
        self.assertEqual(after["rate"][1]["egress_cir"], 10240)
        self.assertEqual(after["vlan"][1]["default_vlan"], 100)

    def test_expected_after_applies_template(self):
        before = {
            "name": "SRI UTOMO",
            "description": "SRI UTOMO",
            "rate": parse_show_port_rate_limit(SHOW_PORT_RATE_LIMIT),
            "vlan": parse_show_port_vlan(SHOW_PORT_VLAN),
        }
        after = expected_after(
            before=before,
            template={"speed_down_kbps": 20480, "vlan": 200},
            resolved_name="BUDI99",
        )
        self.assertEqual(after["name"], "BUDI99")
        self.assertEqual(after["rate"][1]["egress_cir"], 20480)
        # Upload tidak diubah template -> tetap 0 (nilai before).
        self.assertEqual(after["rate"][1]["ingress"], 0)
        self.assertEqual(after["vlan"][1], {"mode": "tag", "default_vlan": 200})


if __name__ == "__main__":
    unittest.main(verbosity=2)
