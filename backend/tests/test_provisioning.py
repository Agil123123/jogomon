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

from fastapi import HTTPException  # noqa: E402
from app.api.provisioning import _check_delete_confirm  # noqa: E402
from app.models import OLT  # noqa: E402
from app.schemas import DeleteIn, RebootOut  # noqa: E402
from app.services import provisioning as prov_mod  # noqa: E402
from app.services.crypto import encrypt  # noqa: E402
from app.services.provisioning import (  # noqa: E402
    MAX_BATCH,
    HsgqProvisioningSession,
    ProvisioningError,
    SaveFailedError,
    _assert_whitelisted,
    _check_write_output,
    build_commands,
    delete_onu_blocking,
    expected_after,
    is_sraten,
    onu_matches_conditions,
    parse_show_onu_info,
    parse_show_port_rate_limit,
    parse_show_port_vlan,
    reboot_onu_blocking,
    rename_onu_manual_blocking,
    resolve_naming_pattern,
    validate_conditions,
    validate_manual_description,
    validate_manual_name,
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


class TestRebootOutputValidation(unittest.TestCase):
    """A1: output perintah `reboot` divalidasi + detail audit diisi."""

    def test_check_write_output_ok(self):
        _check_write_output("", "reboot")
        _check_write_output("Rebooting ONU...\n", "reboot")

    def test_check_write_output_rejects_device_errors(self):
        for bad in (
            "Error, invalid parameters",
            "unknown command",
            "ERROR: failed",
            "Invalid ONU id",
        ):
            with self.assertRaises(ProvisioningError, msg=bad):
                _check_write_output(bad, "reboot")

    def test_reboot_onu_rejects_device_error(self):
        sess = HsgqProvisioningSession.__new__(HsgqProvisioningSession)
        sess._run = lambda cmd, **kw: ""
        sess._run_write = lambda cmd, **kw: "Error, invalid parameters"
        with self.assertRaises(ProvisioningError):
            sess.reboot_onu(1, 8)

    def test_reboot_onu_accepts_clean_output(self):
        sess = HsgqProvisioningSession.__new__(HsgqProvisioningSession)
        sess._run = lambda cmd, **kw: ""
        sess._run_write = lambda cmd, **kw: "Rebooting ONU 1/8..."
        self.assertEqual(sess.reboot_onu(1, 8), "Rebooting ONU 1/8...")

    def test_reboot_blocking_returns_detail_with_note(self):
        fake_sess = mock.MagicMock()
        fake_sess.read_onu_config.return_value = {
            "name": "ONU01/08",
            "status": "online",
        }
        fake_sess.reboot_onu.return_value = "Rebooting ONU 1/8..."
        with mock.patch.object(prov_mod, "HsgqProvisioningSession") as MockSess:
            MockSess.return_value.__enter__.return_value = fake_sess
            out = reboot_onu_blocking(
                olt=_olt(),
                target={"pon_port": 1, "onu_index": 8},
                performed_by="admin",
            )
        self.assertEqual(out["result"], "applied")
        detail = out["detail"]
        self.assertEqual(detail["reboot_output"], "Rebooting ONU 1/8...")
        self.assertIn("sent_at", detail)
        self.assertIn("note", detail)
        self.assertIn("polling berikutnya", detail["note"])

    def test_reboot_blocking_skips_offline(self):
        fake_sess = mock.MagicMock()
        fake_sess.read_onu_config.return_value = {
            "name": "ONU01/08",
            "status": "offline",
        }
        with mock.patch.object(prov_mod, "HsgqProvisioningSession") as MockSess:
            MockSess.return_value.__enter__.return_value = fake_sess
            out = reboot_onu_blocking(
                olt=_olt(),
                target={"pon_port": 1, "onu_index": 8},
                performed_by="admin",
            )
        self.assertEqual(out["result"], "skipped")
        fake_sess.reboot_onu.assert_not_called()

    def test_reboot_out_schema_has_note(self):
        r = RebootOut(
            onu_id="9bcdedd0-d1f6-448b-a2e5-7005d4ca7569",
            pon_label="0/1",
            onu_index=8,
            onu_name="ONU01/08",
            result="applied",
            error=None,
            note="Perintah reboot terkirim — verifikasi ONU kembali online di polling berikutnya.",
        )
        self.assertIn("polling berikutnya", r.note or "")


class TestRenameManual(unittest.TestCase):
    """A2: validasi nama manual + rename (mock sesi SSH + web)."""

    def test_validate_manual_name_uppercases_and_trims(self):
        self.assertEqual(validate_manual_name("  budi santoso "), "BUDI SANTOSO")

    def test_validate_manual_name_collapses_spaces(self):
        self.assertEqual(validate_manual_name("BUDI   SANTOSO"), "BUDI SANTOSO")

    def test_validate_manual_name_rejects_empty(self):
        for bad in (None, "", "   "):
            with self.assertRaises(ProvisioningError, msg=repr(bad)):
                validate_manual_name(bad)

    def test_validate_manual_name_length_cap_26(self):
        self.assertEqual(validate_manual_name("A" * 26), "A" * 26)
        with self.assertRaises(ProvisioningError):
            validate_manual_name("A" * 27)

    def test_validate_manual_name_rejects_bad_chars(self):
        for bad in ('BU"DI', "BU\\DI"):
            with self.assertRaises(ProvisioningError, msg=bad):
                validate_manual_name(bad)

    def test_validate_manual_description(self):
        self.assertIsNone(validate_manual_description(None))
        self.assertIsNone(validate_manual_description("  "))
        self.assertEqual(
            validate_manual_description("  desc pelanggan "), "desc pelanggan"
        )
        with self.assertRaises(ProvisioningError):
            validate_manual_description("X" * 65)

    def _run_rename(self, read_status="online", rename_result="renamed",
                    rename_detail="", save_code=1, save_msg="saved"):
        fake_sess = mock.MagicMock()
        fake_sess.read_onu_config.return_value = {
            "name": "ONU01/08",
            "status": read_status,
        }
        fake_web = mock.MagicMock()
        fake_web.login.return_value = True
        patches = [
            mock.patch.object(prov_mod, "HsgqProvisioningSession"),
            mock.patch("app.services.auto_naming.HsgqWeb", return_value=fake_web),
            mock.patch(
                "app.services.auto_naming.rename_hsgq",
                return_value=(rename_result, rename_detail),
            ),
            mock.patch(
                "app.services.auto_naming.save_hsgq",
                return_value=(save_code, save_msg),
            ),
        ]
        started = [p.start() for p in patches]
        self.addCleanup(lambda: [p.stop() for p in reversed(patches)])
        started[0].return_value.__enter__.return_value = fake_sess
        return rename_onu_manual_blocking(
            olt=_olt(),
            target={"pon_port": 1, "onu_index": 8},
            new_name="BUDI SANTOSO",
            new_desc=None,
            performed_by="admin",
        )

    def test_rename_manual_applied(self):
        out = self._run_rename()
        self.assertEqual(out["result"], "applied")
        self.assertEqual(out["detail"]["old_name"], "ONU01/08")
        self.assertEqual(out["detail"]["new_name"], "BUDI SANTOSO")
        self.assertEqual(out["detail"]["save_code"], 1)

    def test_rename_manual_skips_offline(self):
        out = self._run_rename(read_status="offline")
        self.assertEqual(out["result"], "skipped")

    def test_rename_manual_already_correct_skips(self):
        out = self._run_rename(rename_result="skipped-already-correct")
        self.assertEqual(out["result"], "skipped")

    def test_rename_manual_bad_fec_skips(self):
        out = self._run_rename(
            rename_result="FAILED-bad-fec", rename_detail="fec_mode=None"
        )
        self.assertEqual(out["result"], "skipped")

    def test_rename_manual_failed_verify(self):
        out = self._run_rename(
            rename_result="FAILED-verify",
            rename_detail="after onu_name='ONU01/08'",
        )
        self.assertEqual(out["result"], "failed-verify")

    def test_rename_manual_save_1013_fails(self):
        out = self._run_rename(save_code=1013, save_msg="seg-fail")
        self.assertEqual(out["result"], "failed")
        self.assertIn("1013", out["error"])


class TestDeleteOnu(unittest.TestCase):
    """A4: whitelist delete terpisah + deregister + verifikasi 2x."""

    def test_deregister_rejected_by_write_whitelist(self):
        # Gate 5: preset/reboot TIDAK BOLEH deregister.
        with self.assertRaises(ProvisioningError):
            _assert_whitelisted("deregister")
        sess = HsgqProvisioningSession.__new__(HsgqProvisioningSession)
        with self.assertRaises(ProvisioningError):
            sess._run_write("deregister")

    def test_deregister_accepted_only_by_delete_whitelist(self):
        sess = HsgqProvisioningSession.__new__(HsgqProvisioningSession)
        sess._run = lambda cmd, **kw: "ok"
        self.assertEqual(sess._run_delete("deregister"), "ok")
        self.assertEqual(sess._run_delete("save"), "ok")
        # Perintah lain tetap ditolak di jalur delete.
        with self.assertRaises(ProvisioningError):
            sess._run_delete("reboot")
        with self.assertRaises(ProvisioningError):
            sess._run_delete('name "FOO"')

    def test_onu_exists_on_pon_parsing(self):
        sess = HsgqProvisioningSession.__new__(HsgqProvisioningSession)
        sample = (
            "ONU : 1\n"
            " 1/1   Online  c0:d0:ff:0e:f8:70\n"
            " 1/8   Online  80:f1:a8:b6:dc:b6\n"
            " 1/10  Offline aa:bb:cc:dd:ee:ff\n"
        )
        sess._run = lambda cmd, **kw: sample
        self.assertTrue(sess.onu_exists_on_pon(1, 1))
        self.assertTrue(sess.onu_exists_on_pon(1, 8))
        self.assertTrue(sess.onu_exists_on_pon(1, 10))
        self.assertFalse(sess.onu_exists_on_pon(1, 2))
        # "1/1" bukan prefix dari "1/11".
        self.assertFalse(sess.onu_exists_on_pon(1, 11))
        self.assertFalse(sess.onu_exists_on_pon(2, 1))

    def _run_delete(self, read=None, dereg_exc=None, exists_seq=(False, False)):
        """Jalankan delete_onu_blocking dengan sesi palsu.

        exists_seq = (ada_di_cek1, ada_di_cek2). `time.sleep(10)` dimock
        agar test tidak benar-benar menunggu 10 detik.
        """
        fake_sess = mock.MagicMock()
        fake_sess.read_onu_config.return_value = (
            read if read is not None else {"name": "ONU01/08", "status": "online"}
        )
        if dereg_exc is not None:
            fake_sess.deregister_onu.side_effect = dereg_exc
        else:
            fake_sess.deregister_onu.return_value = "deregister ok"
        fake_sess.onu_exists_on_pon.side_effect = list(exists_seq)
        with mock.patch.object(prov_mod, "HsgqProvisioningSession") as MockSess, \
             mock.patch.object(prov_mod.time, "sleep") as mock_sleep:
            MockSess.return_value.__enter__.return_value = fake_sess
            out = delete_onu_blocking(
                olt=_olt(),
                target={"pon_port": 1, "onu_index": 8},
                performed_by="admin",
            )
        return out, fake_sess, mock_sleep

    def test_delete_applied_stays_gone(self):
        out, _sess, mock_sleep = self._run_delete(exists_seq=(False, False))
        self.assertEqual(out["result"], "applied")
        self.assertIsNone(out["error"])
        self.assertFalse(out["detail"]["reregistered"])
        self.assertTrue(out["detail"]["verify1_gone"])
        self.assertTrue(out["detail"]["verify2_gone"])
        self.assertIn("tidak muncul kembali", out["detail"]["note"])
        mock_sleep.assert_called_once_with(10)

    def test_delete_applied_reregistered(self):
        # Hilang di cek 1, muncul lagi di cek 2 (masih tercolok).
        out, _sess, _sleep = self._run_delete(exists_seq=(False, True))
        self.assertEqual(out["result"], "applied")
        self.assertTrue(out["detail"]["reregistered"])
        self.assertIn("terdaftar ulang", out["detail"]["note"])
        self.assertIn("cabut fisik", out["detail"]["note"])

    def test_delete_not_found_skipped(self):
        out, _sess, _sleep = self._run_delete(read={})
        self.assertEqual(out["result"], "skipped")
        self.assertIn("tidak ditemukan", out["error"])

    def test_delete_failed_verify_still_present(self):
        # ONU masih ada langsung sesudah deregister.
        out, _sess, _sleep = self._run_delete(exists_seq=(True, True))
        self.assertEqual(out["result"], "failed-verify")
        self.assertIn("masih ada", out["error"])

    def test_delete_save_failed(self):
        out, _sess, _sleep = self._run_delete(
            dereg_exc=SaveFailedError("Save gagal di Ngawen: (tanpa output)"))
        self.assertEqual(out["result"], "failed")
        self.assertIn("Save gagal", out["error"])

    def test_delete_read_failed(self):
        fake_sess = mock.MagicMock()
        fake_sess.read_onu_config.side_effect = ProvisioningError("SSH putus")
        with mock.patch.object(prov_mod, "HsgqProvisioningSession") as MockSess:
            MockSess.return_value.__enter__.return_value = fake_sess
            out = delete_onu_blocking(
                olt=_olt(),
                target={"pon_port": 1, "onu_index": 8},
                performed_by="admin",
            )
        self.assertEqual(out["result"], "failed")
        self.assertIn("baca konfigurasi gagal", out["error"])


class TestDeleteConfirm(unittest.TestCase):
    """A4 revisi 2 Des 20:54 (user): confirm_name opsional — konfirmasi
    delete TIDAK perlu ketik nama. Bila diberikan, tetap divalidasi cocok
    dengan nama ONU di DB (case-insensitive); bila tidak diberikan / kosong,
    validasi dilewati."""

    def test_delete_in_without_confirm_parses(self):
        body = DeleteIn()
        self.assertIsNone(body.confirm_name)

    def test_delete_in_empty_confirm_parses(self):
        body = DeleteIn(confirm_name="")
        self.assertEqual(body.confirm_name, "")

    def test_delete_in_with_confirm_parses(self):
        body = DeleteIn(confirm_name="ONU01/08")
        self.assertEqual(body.confirm_name, "ONU01/08")

    def test_check_delete_confirm_correct_passes(self):
        # Cocok case-insensitive.
        _check_delete_confirm("ONU01/08", "onu01/08")

    def test_check_delete_confirm_none_skips(self):
        _check_delete_confirm("ONU01/08", None)

    def test_check_delete_confirm_empty_skips(self):
        _check_delete_confirm("ONU01/08", "")

    def test_check_delete_confirm_whitespace_only_skips(self):
        _check_delete_confirm("ONU01/08", "   ")

    def test_check_delete_confirm_wrong_raises_422(self):
        # Nama yang sengaja salah (tidak mungkin cocok) — guard menolak.
        with self.assertRaises(HTTPException) as ctx:
            _check_delete_confirm("ONU01/08", "NAMA-SALAH-XYZ")
        self.assertEqual(ctx.exception.status_code, 422)


if __name__ == "__main__":
    unittest.main(verbosity=2)
