"""Provisioning ONU — Authorization Presets (Fase 2B #6, HSGQ EPON).

Adaptasi konsep Authorization Presets SmartOLT ke Pantau. MVP = manual apply
dengan preview + persetujuan eksplisit; TIDAK ada auto-apply / cron / loop.

Sintaks CLI HSGQ EPON (terverifikasi live 2 Des 2026, Ngawen — probe
`hsgq_cli_level2/3/4_probe.py` di ~/workspace/provisioning/):
  - Masuk config mode (enable + configure), lalu
    `interface onu <PON>/<ONU>` (PON 1-4, BUKAN 0/x; `interface onu 0/1`
    -> "Error, invalid parameters").
  - `name <NAME>` — nama ONU (cap 26, UPPERCASE).
  - `description "<DESC>"` — deskripsi (pakai kutip).
  - `port-rate-limit <port> egress cir <128-1024000>` (kbps) = download.
  - `port-rate-limit <port> ingress bandwidth <128-1024000>` (kbps) = upload.
    0 = tanpa batas (terbaca di `show port-rate-limit`).
  - `port-vlan <port> mode tag <1-4094>` = set VLAN (tag mode).
  - `port-vlan <port> mode transparent` = lepas VLAN.
  - `reboot` — reboot ONU (tanpa argumen).
  - `save` (config mode, tanpa argumen) = persist config
    ("Configuration saved successfully"). `config-save` butuh argumen `task`
    (scheduled save, BUKAN ini). `write` tidak ada.
  - Verifikasi: `show onu-info` (nama/deskripsi/tipe/status) +
    `show port-rate-limit` (tabel egress cir/pir + ingress) +
    `show port-vlan` (tabel mode + default VLAN). `show running-config`
    TIDAK ada di konteks ini.
  - `ONU Service SLA : 1` di `show onu-info` — kemungkinan ID profil SLA
    (default 1); TIDAK dipakai di MVP (tidak ada setter CLI yang terpetakan).
  - GPON (G02ID) `ont modify <0-127>` ada tapi TIDAK diimplementasikan di
    MVP (riset saja, probe `g02id_ont_modify_probe.py`).

Port yang dipakai MVP = port 1 (GE utama pelanggan). Speed/VLAN hanya
diterapkan ke port 1; port lain tidak disentuh.

Safety gates (§5 DESIGN.md — ditegakkan di KODE, bukan hanya di UI):
  1. Online-only (DB + live `show onu-info` Status == Online).
  2. Unambiguous-match — apply hanya ke ONU yang ada di match set preset
     (dihitung ulang saat apply; di luar match set = skip).
  3. Max 5 ONU per batch + jeda 0.7 detik antar ONU.
  4. Sraten dikecualikan SELAMANYA (save rusak code 1013; reboot = hapus
     128 nama). Ditolak di API + di service (IP + nama).
  5. Whitelist perintah tulis: name, description, port-rate-limit,
     port-vlan, reboot, save SAJA. Perintah lain ditolak di kode sebelum
     dikirim (bukan hanya di UI).
  6. Save gagal -> batch BERHENTI seketika, sisa ONU di-skip, audit ditulis,
     warning kritis di jurnal. (Flag disable persisten = follow-up.)
  7. Verifikasi sesudah tulis — baca ulang konfigurasi; tidak sesuai ->
     `failed-verify`, TIDAK diklaim berhasil.
  8. Audit penuh — setiap apply/reboot menulis baris `onu_provisioning_audit`.
     Preview (dry-run) TIDAK menulis baris audit.
  9. Admin-only — ditegakkan di API (dependency AdminUser).
  10. Tidak ada auto-apply / loop otomatis di MVP.

Rename CLI vs web API (§6 item 5): web rename (auto-naming) -> poller CLI
membaca nama baru, jadi keduanya menulis field nama yang SAMA. MVP memakai
CLI `name`/`description` (satu channel, satu save); verifikasi sesudah tulis
(gate 7) langsung menangkap kalau nama tidak menempel.
"""

from __future__ import annotations

import asyncio
import logging
import re
import socket
import time
import uuid
from datetime import datetime, timezone

import paramiko

from app.collector.base import CollectorError
from app.models import OLT, ONU, PON, OnuProvisioningAudit, OnuProvisioningPreset
from app.services.crypto import decrypt

logger = logging.getLogger(__name__)

# --- Safety: Sraten (cermin auto_naming.py) ---
SRATEN_IP = "10.0.1.22"
SRATEN_NAME = "OLT DIST SRATEN-KALIKOTES-NGINGAS"

# --- Batas MVP ---
MAX_BATCH = 5
PACE_SECONDS = 0.7
PROVISION_PORT = 1  # Port Ethernet utama (GE) pelanggan.
RATE_MIN_KBPS = 128
RATE_MAX_KBPS = 1024000
VLAN_MIN = 1
VLAN_MAX = 4094
NAME_MAX_LEN = 26  # Cap nama HSGQ.

# Whitelist perintah tulis (gate 5) — token pertama perintah. `save` dan
# `reboot` tanpa argumen; sisanya dengan parameter yang sudah divalidasi.
WRITE_COMMANDS = frozenset(
    {"name", "description", "port-rate-limit", "port-vlan", "reboot", "save"}
)

# Whitelist perintah HAPUS (A4) — HANYA untuk jalur delete (deregister).
# `deregister` TIDAK BOLEH masuk WRITE_COMMANDS: preset (apply_preset)
# tetap tidak boleh memanggilnya (gate 5 MVP). Jalur delete memakai
# `_run_delete` (whitelist ini), bukan `_run_write`.
DELETE_COMMANDS = frozenset({"deregister", "save"})

# Variabel yang didukung naming_pattern.
NAMING_VARIABLES = ("{pppoe}", "{olt}", "{pon}", "{onu}", "{sn}")

# --- SSH ---
_CONNECT_TIMEOUT = 12
_CHANNEL_TIMEOUT = 5.0
_BANNER_IDLE = 3.0
_BANNER_DEADLINE = 15.0
_SETUP_WAIT = 4.0
_IDLE_TIMEOUT = 1.5
_MAX_CMD_WAIT = 25.0
_POLL_INTERVAL = 0.05
_RECV_BYTES = 65535
_TOTAL_BUDGET = 120.0

_ANSI_RE = re.compile(r"\x1b\[[0-9;?=]*[A-Za-z]|\x1b\][^\x07]*\x07|\x1b[()][AB012]")
_MORE_RE = re.compile(r"--\s*more\s*--|<\s*more\s*>|press any key", re.IGNORECASE)
_MORE_LINE_RE = re.compile(
    r"[ \t]*-{2,}\s*more\s*-{2,}[ \t]*|<\s*more\s*>|press any key[^\n]*",
    re.IGNORECASE,
)
_PROMPT_LINE_RE = re.compile(r"^[\w\s\-\.]+(?:\([^)]*\))?[#>$]$")


class ProvisioningError(Exception):
    """Error provisioning (ditampilkan ke NOC sebagai pesan yang jelas)."""


class SaveFailedError(ProvisioningError):
    """Save config gagal — batch harus berhenti (gate 6)."""


def is_sraten(olt: OLT) -> bool:
    """True kalau OLT ini Sraten (IP atau nama) — dikecualikan selamanya."""
    return olt.ip_address == SRATEN_IP or olt.name == SRATEN_NAME


# --------------------------------------------------------------------------
# Validasi preset (murni, tanpa I/O)
# --------------------------------------------------------------------------


def validate_conditions(conditions: dict | None) -> None:
    """Validasi conditions preset. Raise ProvisioningError kalau tidak valid.

    `onu_type` BELUM didukung di MVP — tipe ONU (mis. 1ge3fe) tidak
    tersimpan di DB (tabel `show onu-info` per-PON tidak punya kolom tipe),
    jadi kondisi itu tidak bisa dievaluasi. Ditolak tegas (fail-closed),
    BUKAN diabaikan diam-diam: mengabaikan filter berarti preset bisa
    diterapkan ke ONU yang seharusnya tidak cocok.
    """
    conditions = conditions or {}
    if conditions.get("onu_type"):
        raise ProvisioningError(
            "Kondisi onu_type belum didukung di MVP — tipe ONU belum "
            "tersimpan di database. Hapus kondisi onu_type, atau pakai pola "
            "SN / nama / PON."
        )
    pon = conditions.get("pon")
    if pon is not None:
        if not isinstance(pon, list) or not pon:
            raise ProvisioningError("conditions.pon harus berupa daftar nomor PON (mis. [1, 2]).")
        for p in pon:
            if not isinstance(p, int) or p < 1 or p > 4:
                raise ProvisioningError("conditions.pon hanya boleh berisi nomor PON 1-4.")
    for key in ("sn_pattern", "name_pattern"):
        v = conditions.get(key)
        if v is not None and (not isinstance(v, str) or not v.strip()):
            raise ProvisioningError(f"conditions.{key} harus berupa teks yang tidak kosong.")


def validate_template(template: dict | None) -> None:
    """Validasi template preset. Raise ProvisioningError kalau tidak valid."""
    template = template or {}
    down = template.get("speed_down_kbps")
    up = template.get("speed_up_kbps")
    for label, v in (("speed_down_kbps", down), ("speed_up_kbps", up)):
        if v is not None:
            if not isinstance(v, int) or isinstance(v, bool):
                raise ProvisioningError(f"template.{label} harus bilangan bulat (kbps).")
            if v < RATE_MIN_KBPS or v > RATE_MAX_KBPS:
                raise ProvisioningError(
                    f"template.{label} harus {RATE_MIN_KBPS}-{RATE_MAX_KBPS} kbps "
                    f"(dapat {v})."
                )
    vlan = template.get("vlan")
    if vlan is not None:
        if not isinstance(vlan, int) or isinstance(vlan, bool):
            raise ProvisioningError("template.vlan harus bilangan bulat.")
        if vlan < VLAN_MIN or vlan > VLAN_MAX:
            raise ProvisioningError(
                f"template.vlan harus {VLAN_MIN}-{VLAN_MAX} (dapat {vlan})."
            )
    naming = template.get("naming_pattern")
    if naming is not None:
        if not isinstance(naming, str) or not naming.strip():
            raise ProvisioningError("template.naming_pattern harus berupa teks yang tidak kosong.")
        unknown = set(re.findall(r"\{[a-z]+\}", naming)) - set(NAMING_VARIABLES)
        if unknown:
            raise ProvisioningError(
                "Variabel naming_pattern tidak dikenal: %s (yang didukung: %s)."
                % (", ".join(sorted(unknown)), ", ".join(NAMING_VARIABLES))
            )
    zone = template.get("zone")
    if zone is not None and (not isinstance(zone, str) or not zone.strip()):
        raise ProvisioningError("template.zone harus berupa teks yang tidak kosong.")


def validate_preset(preset: OnuProvisioningPreset) -> None:
    """Validasi conditions + template sebuah preset (dipakai API + service)."""
    validate_conditions(preset.conditions or {})
    validate_template(preset.template or {})


# --------------------------------------------------------------------------
# Matching (murni, tanpa I/O) — gate 2
# --------------------------------------------------------------------------


def onu_matches_conditions(
    *,
    pon_port: int,
    serial_number: str | None,
    name: str | None,
    conditions: dict | None,
) -> bool:
    """True kalau ONU cocok dengan conditions preset.

    - pon: nomor PON harus ada di daftar (NULL = semua PON).
    - sn_pattern: substring serial number, case-insensitive.
    - name_pattern: substring nama ONU, case-insensitive.
    - onu_type: tidak dievaluasi di sini (ditolak di validate_conditions).
    Semua conditions NULL = cocok ke semua ONU.
    """
    conditions = conditions or {}
    pon = conditions.get("pon")
    if pon is not None and pon_port not in pon:
        return False
    sn_pat = conditions.get("sn_pattern")
    if sn_pat:
        if not serial_number or sn_pat.lower() not in serial_number.lower():
            return False
    name_pat = conditions.get("name_pattern")
    if name_pat:
        if not name or name_pat.lower() not in name.lower():
            return False
    return True


def resolve_naming_pattern(
    pattern: str | None,
    *,
    pppoe: str | None,
    olt_name: str,
    pon: int,
    onu: int,
    sn: str | None,
) -> str | None:
    """Selesaikan naming_pattern menjadi nama ONU (cap 26, UPPERCASE).

    Mengembalikan None kalau pattern kosong ATAU {pppoe} diminta tapi
    username PPPoE tidak ditemukan (penamaan dilewati untuk ONU itu,
    BUKAN ditebak). Nama dibersihkan: strip, UPPERCASE, potong 26 karakter
    (cap HSGQ), spasi ganda dirapikan.
    """
    if not pattern:
        return None
    if "{pppoe}" in pattern and not pppoe:
        return None
    values = {
        "{pppoe}": (pppoe or "").strip(),
        "{olt}": olt_name.strip(),
        "{pon}": str(pon),
        "{onu}": str(onu),
        "{sn}": (sn or "").strip(),
    }
    out = pattern
    for var, val in values.items():
        out = out.replace(var, val)
    out = re.sub(r"\s+", " ", out).strip().upper()
    if not out:
        return None
    return out[:NAME_MAX_LEN].rstrip()


# --------------------------------------------------------------------------
# Konstruksi perintah CLI (murni, tanpa I/O) — gate 5
# --------------------------------------------------------------------------


def build_commands(
    *,
    pon: int,
    onu: int,
    template: dict | None,
    resolved_name: str | None,
) -> list[str]:
    """Bangun daftar perintah tulis untuk satu ONU (di dalam `interface onu`).

    Urutan: name -> description -> port-rate-limit (egress/down dulu,
    lalu ingress/up) -> port-vlan. Hanya field template yang terisi yang
    menghasilkan perintah. `zone` TIDAK menghasilkan perintah (disimpan
    saja — belum ada peta fiber). `save` TIDAK ada di sini (dijalankan
    sekali di config mode sesudah `exit` dari interface onu).
    Setiap perintah divalidasi terhadap WRITE_COMMANDS sebelum dikembalikan.
    """
    template = template or {}
    commands: list[str] = []
    if resolved_name:
        commands.append(f"name {resolved_name}")
        commands.append(f'description "{resolved_name}"')
    down = template.get("speed_down_kbps")
    if down is not None:
        commands.append(
            f"port-rate-limit {PROVISION_PORT} egress cir {int(down)}"
        )
    up = template.get("speed_up_kbps")
    if up is not None:
        commands.append(
            f"port-rate-limit {PROVISION_PORT} ingress bandwidth {int(up)}"
        )
    vlan = template.get("vlan")
    if vlan is not None:
        commands.append(f"port-vlan {PROVISION_PORT} mode tag {int(vlan)}")
    for cmd in commands:
        _assert_whitelisted(cmd)
    return commands


def _assert_whitelisted(command: str) -> None:
    """Tolak perintah yang token pertamanya tidak ada di WRITE_COMMANDS.

    Gate 5 ditegakkan di kode (bukan hanya di UI): perintah apa pun di luar
    whitelist tidak pernah dikirim ke perangkat.
    """
    token = command.strip().split(None, 1)[0] if command.strip() else ""
    if token not in WRITE_COMMANDS:
        raise ProvisioningError(
            f"Perintah ditolak (di luar whitelist): {command!r}"
        )


def _check_write_output(output: str, command: str) -> None:
    """Tolak output perintah tulis yang mengandung penolakan perangkat.

    Cermin pengecekan di apply_onu_commands (gate 7): kalau perangkat
    menolak perintah (error/invalid/unknown command), raise — jangan
    biarkan pemanggil mengira perintah berhasil. Dipakai jalur reboot
    (A1) dan deregister (A4) yang sebelumnya tidak memvalidasi output.
    """
    low = (output or "").lower()
    if "error" in low or "invalid" in low or "unknown command" in low:
        raise ProvisioningError(
            f"Perintah {command!r} ditolak perangkat: {output.strip()[:200]}"
        )


# --------------------------------------------------------------------------
# Parsing output `show` (murni, tanpa I/O) — dipakai verifikasi gate 7
# --------------------------------------------------------------------------


def parse_show_onu_info(text: str) -> dict:
    """Parse `show onu-info` di dalam `interface onu`.

    Mengembalikan {name, description, onu_type, status, vendor, model}.
    Status dinormalisasi ke lowercase ("online"/"offline"/...).
    """
    out: dict = {}
    m = re.search(r"ONU Name\s*:\s*(.+)", text)
    if m:
        out["name"] = m.group(1).strip()
    m = re.search(r"ONU description\s*:\s*(.+)", text)
    if m:
        out["description"] = m.group(1).strip()
    m = re.search(r"ONU type\s*:\s*(.+)", text)
    if m:
        out["onu_type"] = m.group(1).strip()
    m = re.search(r"Status\s*:\s*(\S+)", text)
    if m:
        out["status"] = m.group(1).strip().lower()
    m = re.search(r"ONU vendor\s*:\s*(.+)", text)
    if m:
        out["vendor"] = m.group(1).strip()
    m = re.search(r"ONU model\s*:\s*(.+)", text)
    if m:
        out["model"] = m.group(1).strip()
    return out


def parse_show_port_rate_limit(text: str) -> dict[int, dict]:
    """Parse `show port-rate-limit` -> {port: {egress_cir, egress_pir, ingress}}.

    Baris tabel: `port1  0  0  0` (egress cir, egress pir, ingress).
    Nilai 0 = tanpa batas.
    """
    result: dict[int, dict] = {}
    for line in text.splitlines():
        m = re.match(
            r"\s*port(\d+)\s+(\d+)\s+(\d+)\s+(\d+)", line.strip()
        )
        if m:
            result[int(m.group(1))] = {
                "egress_cir": int(m.group(2)),
                "egress_pir": int(m.group(3)),
                "ingress": int(m.group(4)),
            }
    return result


def parse_show_port_vlan(text: str) -> dict[int, dict]:
    """Parse `show port-vlan` -> {port: {mode, default_vlan}}.

    Baris tabel: `port1  transparent` atau `port1  tag  100`.
    """
    result: dict[int, dict] = {}
    for line in text.splitlines():
        m = re.match(r"\s*port(\d+)\s+(\S+)(?:\s+(\d+))?", line.strip())
        if m:
            result[int(m.group(1))] = {
                "mode": m.group(2).strip().lower(),
                "default_vlan": int(m.group(3)) if m.group(3) else None,
            }
    return result


def expected_after(
    *,
    before: dict,
    template: dict | None,
    resolved_name: str | None,
) -> dict:
    """Hitung nilai yang DIHARAPKAN sesudah apply (untuk verifikasi gate 7).

    `before` = hasil read_onu_config (show onu-info + rate + vlan).
    Nilai template yang NULL = dipertahankan dari `before`.
    """
    template = template or {}
    after: dict = {
        "name": resolved_name if resolved_name else before.get("name"),
        "description": resolved_name if resolved_name else before.get("description"),
    }
    rate = dict(before.get("rate", {}).get(PROVISION_PORT, {}))
    if template.get("speed_down_kbps") is not None:
        rate["egress_cir"] = int(template["speed_down_kbps"])
    if template.get("speed_up_kbps") is not None:
        rate["ingress"] = int(template["speed_up_kbps"])
    after["rate"] = {PROVISION_PORT: rate} if rate else {}
    vlan = dict(before.get("vlan", {}).get(PROVISION_PORT, {}))
    if template.get("vlan") is not None:
        vlan = {"mode": "tag", "default_vlan": int(template["vlan"])}
    after["vlan"] = {PROVISION_PORT: vlan} if vlan else {}
    return after


def verify_after(
    *,
    before: dict,
    after_live: dict,
    template: dict | None,
    resolved_name: str | None,
) -> tuple[bool, list[str]]:
    """Bandingkan konfigurasi sesudah tulis dengan yang diharapkan.

    Mengembalikan (ok, daftar_mismatch). Hanya field yang diubah template
    yang diperiksa (field lain boleh berubah sendiri tanpa menggagalkan).
    """
    template = template or {}
    expected = expected_after(
        before=before, template=template, resolved_name=resolved_name
    )
    mismatches: list[str] = []
    if resolved_name:
        if (after_live.get("name") or "") != resolved_name:
            mismatches.append(
                f"nama: diharapkan {resolved_name!r}, terbaca {after_live.get('name')!r}"
            )
        if (after_live.get("description") or "") != resolved_name:
            mismatches.append(
                f"deskripsi: diharapkan {resolved_name!r}, terbaca "
                f"{after_live.get('description')!r}"
            )
    exp_rate = expected.get("rate", {}).get(PROVISION_PORT, {})
    live_rate = after_live.get("rate", {}).get(PROVISION_PORT, {})
    if template.get("speed_down_kbps") is not None:
        if live_rate.get("egress_cir") != exp_rate.get("egress_cir"):
            mismatches.append(
                "egress cir port1: diharapkan %s, terbaca %s"
                % (exp_rate.get("egress_cir"), live_rate.get("egress_cir"))
            )
    if template.get("speed_up_kbps") is not None:
        if live_rate.get("ingress") != exp_rate.get("ingress"):
            mismatches.append(
                "ingress port1: diharapkan %s, terbaca %s"
                % (exp_rate.get("ingress"), live_rate.get("ingress"))
            )
    if template.get("vlan") is not None:
        exp_vlan = expected.get("vlan", {}).get(PROVISION_PORT, {})
        live_vlan = after_live.get("vlan", {}).get(PROVISION_PORT, {})
        if live_vlan.get("mode") != exp_vlan.get("mode") or live_vlan.get(
            "default_vlan"
        ) != exp_vlan.get("default_vlan"):
            mismatches.append(
                "vlan port1: diharapkan %s, terbaca %s" % (exp_vlan, live_vlan)
            )
    return (not mismatches), mismatches


def _strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text)


def _tail_is_prompt(chunks: list[str]) -> bool:
    """True kalau baris terakhir buffer sudah berupa prompt (perintah selesai)."""
    tail = _strip_ansi("".join(chunks))[-160:]
    last_line = tail.replace("\r", "\n").rstrip("\n").split("\n")[-1].strip()
    return bool(_PROMPT_LINE_RE.match(last_line))


def _looks_like_prompt(line: str) -> bool:
    return bool(_PROMPT_LINE_RE.match(line.strip()))


def _clean_output(raw: str, command: str) -> str:
    """Bersihkan output mentah: hapus ANSI, buang echo perintah + prompt akhir.

    Diadaptasi dari app/collector/adapters/hsgq/ssh.py (pola yang sama).
    """
    text = _strip_ansi(raw).replace("\r\n", "\n").replace("\r", "\n").replace("\x08", "")
    text = _MORE_LINE_RE.sub("", text)
    lines = text.split("\n")
    cmd_norm = command.strip()
    cleaned: list[str] = []
    dropped_echo = False
    for line in lines:
        if not dropped_echo and (
            line.strip() == cmd_norm or line.rstrip().endswith(cmd_norm)
        ):
            dropped_echo = True
            continue
        cleaned.append(line)
    while cleaned and (not cleaned[-1].strip() or _looks_like_prompt(cleaned[-1])):
        cleaned.pop()
    while cleaned and not cleaned[0].strip():
        cleaned.pop(0)
    return "\n".join(cleaned)


class HsgqProvisioningSession:
    """Satu sesi SSH HSGQ untuk provisioning (blocking, jalan di thread).

    Dipakai ulang untuk seluruh batch (max 5 ONU): satu koneksi, satu
    `enable` + `configure`, lalu per ONU masuk `interface onu`, jalankan
    perintah, `exit`, `save` (config mode). Verifikasi dengan baca ulang
    `show` di dalam `interface onu`.
    """

    def __init__(self, olt: OLT) -> None:
        self._olt = olt
        self._host = olt.ip_address
        self._port = olt.ssh_port or 22
        self._username = olt.ssh_username or ""
        self._password = decrypt(olt.ssh_password) or ""
        self._name = olt.name
        self._line_end = "\n"
        self._client: paramiko.SSHClient | None = None
        self._chan: paramiko.Channel | None = None
        self._t0: float | None = None

    def __enter__(self) -> "HsgqProvisioningSession":
        self._t0 = time.monotonic()
        if not self._username:
            raise ProvisioningError(f"{self._name}: SSH username belum diset")
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            client.connect(
                hostname=self._host,
                port=self._port,
                username=self._username,
                password=self._password,
                timeout=_CONNECT_TIMEOUT,
                banner_timeout=_CONNECT_TIMEOUT,
                auth_timeout=_CONNECT_TIMEOUT,
                allow_agent=False,
                look_for_keys=False,
            )
        except paramiko.AuthenticationException as exc:
            raise ProvisioningError(f"{self._name}: SSH auth ditolak") from exc
        except (paramiko.SSHException, OSError) as exc:
            raise ProvisioningError(
                f"{self._name}: SSH connect gagal: {exc}"
            ) from exc
        self._client = client
        chan = client.invoke_shell(width=512, height=2000)
        chan.settimeout(_CHANNEL_TIMEOUT)
        self._chan = chan
        banner = self._read_login_banner()
        low = banner.lower()
        if "username:" in low:
            # Firmware lama: login CLI sendiri, baris disubmit CR.
            self._line_end = "\r\n"
            self._send(self._username)
            pw_prompt = self._read(_BANNER_IDLE, deadline=_BANNER_DEADLINE)
            if "password:" in pw_prompt.lower():
                self._send(self._password)
                self._read(_BANNER_IDLE, deadline=_BANNER_DEADLINE)
        elif "login:" in low:
            # JL04-L3: "Login:", baris disubmit CR saja.
            self._line_end = "\r"
            self._send(self._username)
            pw_prompt = self._read(_BANNER_IDLE, deadline=_BANNER_DEADLINE)
            if "password:" in pw_prompt.lower():
                self._send(self._password)
                self._read(_BANNER_IDLE, deadline=_BANNER_DEADLINE)
        # Masuk config mode. `enable` bisa meminta password (JL04-L3).
        out = self._run("enable", wait=_SETUP_WAIT)
        if "password:" in out.lower():
            self._send(self._password)
            self._read(_BANNER_IDLE, deadline=_BANNER_DEADLINE)
        self._run("configure", wait=_SETUP_WAIT)
        # Matikan paging (perintah sama seperti kolektor).
        for cmd in ("terminal length 0", "terminal page 0"):
            try:
                self._run(cmd, wait=_SETUP_WAIT)
            except ProvisioningError:
                pass
        logger.info(
            "Provisioning SSH %s: sesi siap [%.1fs]",
            self._name, self._elapsed(),
        )
        return self

    def __exit__(self, *exc: object) -> None:
        try:
            if self._chan is not None:
                self._chan.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            if self._client is not None:
                self._client.close()
        except Exception:  # noqa: BLE001
            pass

    def _elapsed(self) -> float:
        return time.monotonic() - self._t0 if self._t0 is not None else 0.0

    def _send(self, text: str) -> None:
        assert self._chan is not None
        try:
            self._chan.sendall(text + self._line_end)
        except OSError as exc:
            raise ProvisioningError(
                f"{self._name}: koneksi SSH putus saat kirim perintah"
            ) from exc

    def _read(self, idle: float, *, deadline: float) -> str:
        assert self._chan is not None
        chan = self._chan
        chunks: list[str] = []
        start = last = time.monotonic()
        while True:
            now = time.monotonic()
            if now - start > deadline:
                break
            if chan.recv_ready():
                try:
                    data = chan.recv(_RECV_BYTES)
                except socket.timeout:
                    data = b""
                except OSError:
                    break
                if not data:
                    break
                chunks.append(data.decode("utf-8", "replace"))
                last = time.monotonic()
                if _MORE_RE.search(chunks[-1]):
                    try:
                        chan.sendall(" ")
                    except OSError:
                        break
                    continue
                if _tail_is_prompt(chunks):
                    time.sleep(_POLL_INTERVAL)
                    if not chan.recv_ready():
                        break
                continue
            if chunks and (now - last) >= idle:
                break
            if chan.closed:
                break
            time.sleep(_POLL_INTERVAL)
        return "".join(chunks)

    def _read_login_banner(self) -> str:
        start = time.monotonic()
        parts: list[str] = []
        while True:
            remaining = _BANNER_DEADLINE - (time.monotonic() - start)
            if remaining <= 0:
                break
            chunk = self._read(_BANNER_IDLE, deadline=remaining)
            if chunk:
                parts.append(chunk)
            banner = "".join(parts)
            low = banner.lower()
            if "login:" in low or "username:" in low:
                break
            if banner and _tail_is_prompt([banner]):
                break
            if not chunk:
                break
        return "".join(parts)

    def _run(
        self, command: str, *, wait: float = _MAX_CMD_WAIT, idle: float = _IDLE_TIMEOUT,
        allowed_write: frozenset | None = None,
    ) -> str:
        _assert_whitelisted_or_read(command, allowed_write or WRITE_COMMANDS)
        self._send(command)
        raw = self._read(idle, deadline=wait)
        return _clean_output(raw, command)

    def _run_write(self, command: str, *, wait: float = _MAX_CMD_WAIT) -> str:
        """Jalankan SATU perintah tulis (whitelist WRITE_COMMANDS)."""
        _assert_whitelisted(command)
        return self._run(command, wait=wait)

    def _run_delete(self, command: str, *, wait: float = _MAX_CMD_WAIT) -> str:
        """Jalankan SATU perintah hapus (whitelist DELETE_COMMANDS — A4).

        HANYA untuk jalur delete (deregister). Perintah di luar
        DELETE_COMMANDS ditolak. `deregister` TIDAK BOLEH lewat
        `_run_write` (bukan anggota WRITE_COMMANDS).
        """
        token = command.strip().split(None, 1)[0] if command.strip() else ""
        if token not in DELETE_COMMANDS:
            raise ProvisioningError(
                f"Perintah hapus ditolak (di luar whitelist delete): {command!r}"
            )
        return self._run(command, wait=wait, allowed_write=DELETE_COMMANDS)

    # -- operasi ONU ----------------------------------------------------

    def read_onu_config(self, pon: int, onu: int) -> dict:
        """Baca konfigurasi ONU saat ini (read-only).

        Masuk `interface onu <pon>/<onu>`, baca `show onu-info` +
        `show port-rate-limit` + `show port-vlan`, lalu `exit`.
        Mengembalikan {name, description, onu_type, status, rate, vlan}.
        Status "Online" di sini adalah verifikasi live (gate 1).
        """
        self._run(f"interface onu {pon}/{onu}", wait=_SETUP_WAIT)
        try:
            info = parse_show_onu_info(self._run("show onu-info", wait=_SETUP_WAIT))
            rate = parse_show_port_rate_limit(
                self._run("show port-rate-limit", wait=_SETUP_WAIT)
            )
            vlan = parse_show_port_vlan(
                self._run("show port-vlan", wait=_SETUP_WAIT)
            )
        finally:
            self._run("exit", wait=_SETUP_WAIT)
        return {**info, "rate": rate, "vlan": vlan}

    def apply_onu_commands(
        self, pon: int, onu: int, commands: list[str]
    ) -> str:
        """Jalankan perintah tulis untuk satu ONU + `save` (config mode).

        Mengembalikan output `save`. Raise SaveFailedError kalau output
        save tidak mengandung "successfully" (gate 6: pemanggil harus
        menghentikan batch).
        """
        for cmd in commands:
            _assert_whitelisted(cmd)
        self._run(f"interface onu {pon}/{onu}", wait=_SETUP_WAIT)
        try:
            for cmd in commands:
                out = self._run_write(cmd)
                low = out.lower()
                if "error" in low or "invalid" in low or "unknown command" in low:
                    raise ProvisioningError(
                        f"Perintah {cmd!r} ditolak perangkat: {out.strip()[:200]}"
                    )
        finally:
            self._run("exit", wait=_SETUP_WAIT)
        save_out = self._run_write("save", wait=_SETUP_WAIT)
        if "successfully" not in save_out.lower():
            raise SaveFailedError(
                f"Save gagal di {self._name}: {save_out.strip()[:300] or '(tanpa output)'}"
            )
        return save_out

    def reboot_onu(self, pon: int, onu: int) -> str:
        """Reboot satu ONU (tanpa save — reboot bukan perubahan config).

        A1: output perintah `reboot` divalidasi (seperti jalur apply) —
        kalau perangkat menolak, raise ProvisioningError (jangan laporkan
        "applied" palsu).
        """
        self._run(f"interface onu {pon}/{onu}", wait=_SETUP_WAIT)
        try:
            out = self._run_write("reboot", wait=_SETUP_WAIT)
            _check_write_output(out, "reboot")
        finally:
            self._run("exit", wait=_SETUP_WAIT)
        return out

    def deregister_onu(self, pon: int, onu: int) -> str:
        """Deregister satu ONU + `save` (config mode). HANYA jalur hapus (A4).

        Mengembalikan output mentah perintah `deregister`. Raise
        ProvisioningError kalau perangkat menolak `deregister`,
        SaveFailedError kalau `save` gagal. TIDAK dipakai preset
        (apply_preset memakai _run_write/WRITE_COMMANDS yang menolak
        `deregister`).
        """
        self._run(f"interface onu {pon}/{onu}", wait=_SETUP_WAIT)
        try:
            out = self._run_delete("deregister", wait=_SETUP_WAIT)
            _check_write_output(out, "deregister")
        finally:
            self._run("exit", wait=_SETUP_WAIT)
        save_out = self._run_delete("save", wait=_SETUP_WAIT)
        if "successfully" not in save_out.lower():
            raise SaveFailedError(
                f"Save gagal di {self._name}: {save_out.strip()[:300] or '(tanpa output)'}"
            )
        return out

    def onu_exists_on_pon(self, pon: int, onu: int) -> bool:
        """Cek apakah ONU masih terdaftar di PON (config mode, read-only).

        Pakai `show onu-info <pon> all` (daftar ONU per PON — pola kolektor
        EPON). Baris ONU diawali `pon/onu` (mis. `1/1`). Dipakai verifikasi
        hapus (A4): sesudah deregister, ONU harus HILANG dari daftar ini.
        Tidak masuk `interface onu` (aman dipakai sesudah deregister —
        tidak merusak mode sesi).
        """
        text = self._run(f"show onu-info {pon} all", wait=_SETUP_WAIT)
        key_re = re.compile(r"^\s*(\d{1,2})\s*/\s*(\d{1,3})\b")
        for line in text.splitlines():
            m = key_re.match(line)
            if m and int(m.group(1)) == pon and int(m.group(2)) == onu:
                return True
        return False


def _assert_whitelisted_or_read(
    command: str, allowed_write: frozenset = WRITE_COMMANDS
) -> None:
    """Perintah baca (show/interface/enable/configure/exit/terminal) boleh;
    perintah tulis harus ada di whitelist yang diberikan (gate 5).

    `allowed_write` default = WRITE_COMMANDS (jalur preset/reboot).
    Jalur delete (A4) memanggil dengan DELETE_COMMANDS agar `deregister`
    diizinkan HANYA di sana.
    """
    token = command.strip().split(None, 1)[0] if command.strip() else ""
    read_tokens = {
        "show", "interface", "enable", "configure", "exit", "end",
        "terminal", "save",
    }
    if token in read_tokens:
        return
    if token not in allowed_write:
        raise ProvisioningError(
            f"Perintah ditolak (di luar whitelist): {command!r}"
        )


# --------------------------------------------------------------------------
# Resolusi {pppoe} (read-only: web /pon_mac_table + snapshot PPPoE)
# --------------------------------------------------------------------------


def resolve_pppoe_map(olt: OLT) -> dict[tuple[int, int], str]:
    """Peta (pon, onu) -> username PPPoE untuk satu OLT HSGQ (read-only).

    WAN MAC dari web `/pon_mac_table`, username dari snapshot PPPoE
    (live `/ppp/active` dulu, lalu LCI `last-caller-id`). Kalau snapshot
    hilang/basi atau web tidak menyediakan tabel MAC, kembalikan {} —
    `{pppoe}` lalu tidak bisa diselesaikan dan penamaan dilewati
    (fail-closed, bukan ditebak). Tidak pernah raise.
    """
    try:
        from app.services.auto_naming import (
            HsgqWeb,
            build_ppp_indexes,
            fetch_wan_macs_hsgq_web,
            get_settings as get_naming_settings,
            load_ppp_snapshot,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("resolve_pppoe_map: impor auto_naming gagal: %s", exc)
        return {}
    settings = get_naming_settings()
    user = olt.ssh_username or ""
    pw = decrypt(olt.ssh_password) or ""
    web = HsgqWeb(olt.ip_address, [("db", user, pw)])
    try:
        if not web.login():
            logger.warning("resolve_pppoe_map %s: login web gagal", olt.name)
            return {}
        wan_macs, err = fetch_wan_macs_hsgq_web(web)
        if err:
            logger.warning("resolve_pppoe_map %s: %s", olt.name, err)
            return {}
    except Exception as exc:  # noqa: BLE001
        logger.warning("resolve_pppoe_map %s: %s", olt.name, exc)
        return {}
    # Snapshot PPPoE per region (nama file mengikuti konvensi fetcher).
    region = None
    try:
        from app.services.auto_naming import region_for_ip

        r = region_for_ip(olt.ip_address)
        region = r[0] if r else None
    except Exception:  # noqa: BLE001
        region = None
    candidates = []
    if region:
        candidates.append(f"pppoe-{region}.json")
    candidates.append("pppoe.json")
    data = None
    for fn in candidates:
        data, _err = load_ppp_snapshot(
            settings.ppp_dir, fn, settings.ppp_max_age_seconds
        )
        if data:
            break
    if not data:
        logger.warning(
            "resolve_pppoe_map %s: snapshot PPPoE tidak tersedia/basi", olt.name
        )
        return {}
    idx = build_ppp_indexes(data.get("secrets", []), data.get("active", []))
    act_by_mac = idx.get("act_by_mac", {})
    lci_by_mac = idx.get("lci_by_mac", {})
    out: dict[tuple[int, int], str] = {}
    for (pon, onu), macs in wan_macs.items():
        for mac in macs:
            m = mac.strip().lower()
            live = act_by_mac.get(m)
            if live:
                out[(pon, onu)] = live[0].get("name", "")
                break
            lci = lci_by_mac.get(m)
            if lci:
                out[(pon, onu)] = lci[0]
                break
    return out


# --------------------------------------------------------------------------
# Orkestrasi (dipakai API) — blocking, jalan via asyncio.to_thread
# --------------------------------------------------------------------------


def _onu_ref(row: dict) -> dict:
    return {
        "onu_id": str(row["onu_id"]),
        "pon_label": row["pon_label"],
        "onu_index": row["onu_index"],
        "onu_name": row.get("name"),
    }


def preview_preset_blocking(
    *,
    olt: OLT,
    preset: OnuProvisioningPreset,
    targets: list[dict],
) -> dict:
    """Dry-run: baca konfigurasi live tiap ONU + bangun perintah yang AKAN
    dijalankan. TIDAK ADA perintah tulis di sini (tidak ada audit row).

    `targets` = list dict dari DB: {onu_id, pon_label, pon_port, onu_index,
    serial_number, name, status}. Mengembalikan dict {onus: [...], warnings}.
    """
    validate_preset(preset)
    pppoe_map = resolve_pppoe_map(olt)
    warnings: list[str] = []
    naming_pattern = (preset.template or {}).get("naming_pattern") or ""
    if "{pppoe}" in naming_pattern and not pppoe_map:
        warnings.append(
            "Username PPPoE tidak bisa dibaca (snapshot hilang/basi atau "
            "tabel MAC tidak tersedia) — penamaan {pppoe} akan dilewati."
        )
    onus: list[dict] = []
    with HsgqProvisioningSession(olt) as sess:
        for t in targets:
            pon = t["pon_port"]
            onu = t["onu_index"]
            base = _onu_ref(t)
            try:
                before = sess.read_onu_config(pon, onu)
            except ProvisioningError as exc:
                onus.append(
                    {**base, "commands": [], "before": {}, "after": {},
                     "skipped": True, "skip_reason": f"baca konfigurasi gagal: {exc}"}
                )
                continue
            live_status = (before.get("status") or "").lower()
            if live_status != "online":
                onus.append(
                    {**base, "commands": [], "before": before, "after": before,
                     "skipped": True,
                     "skip_reason": f"ONU offline (live status: {live_status or 'tidak diketahui'})"}
                )
                continue
            pppoe = pppoe_map.get((pon, onu))
            resolved = resolve_naming_pattern(
                (preset.template or {}).get("naming_pattern"),
                pppoe=pppoe,
                olt_name=olt.name,
                pon=pon,
                onu=onu,
                sn=t.get("serial_number"),
            )
            if (preset.template or {}).get("naming_pattern") and resolved is None:
                warnings.append(
                    f"ONU {pon}/{onu}: penamaan dilewati (username PPPoE tidak ditemukan)."
                )
            commands = build_commands(
                pon=pon, onu=onu,
                template=preset.template or {}, resolved_name=resolved,
            )
            after = expected_after(
                before=before, template=preset.template or {},
                resolved_name=resolved,
            )
            onus.append(
                {**base, "commands": commands, "before": before, "after": after,
                 "skipped": False, "skip_reason": None}
            )
    return {"onus": onus, "warnings": warnings}


def apply_preset_blocking(
    *,
    olt: OLT,
    preset: OnuProvisioningPreset,
    targets: list[dict],
    performed_by: str | None,
    audit_rows: list[dict],
) -> dict:
    """Eksekusi apply preset ke target ONU (berurutan, jeda 0.7 dtk).

    Mengembalikan dict {results: [...]}. Setiap hasil (applied / failed /
    skipped / failed-verify) juga ditambahkan ke `audit_rows` (dict siap
    insert ke `onu_provisioning_audit` — pemanggil yang insert ke DB).
    Save gagal (gate 6) menghentikan batch seketika; sisa ONU = skipped.
    """
    validate_preset(preset)
    pppoe_map = resolve_pppoe_map(olt)
    results: list[dict] = []
    stop_batch = False
    with HsgqProvisioningSession(olt) as sess:
        for i, t in enumerate(targets):
            if i > 0:
                time.sleep(PACE_SECONDS)
            pon = t["pon_port"]
            onu = t["onu_index"]
            base = _onu_ref(t)
            if stop_batch:
                results.append(
                    {**base, "result": "skipped", "commands": [],
                     "error": "Batch dihentikan — save gagal di ONU sebelumnya."}
                )
                audit_rows.append(
                    {**base, "preset_id": preset.id, "olt_id": olt.id,
                     "action": "apply_preset", "detail": {"reason": "batch dihentikan (save gagal)"},
                     "result": "skipped",
                     "error": "Batch dihentikan — save gagal di ONU sebelumnya.",
                     "performed_by": performed_by}
                )
                continue
            # Gate 1 (live): baca konfigurasi + status live.
            try:
                before = sess.read_onu_config(pon, onu)
            except ProvisioningError as exc:
                results.append(
                    {**base, "result": "failed", "commands": [],
                     "error": f"baca konfigurasi gagal: {exc}"}
                )
                audit_rows.append(
                    {**base, "preset_id": preset.id, "olt_id": olt.id,
                     "action": "apply_preset", "detail": {},
                     "result": "failed", "error": f"baca konfigurasi gagal: {exc}",
                     "performed_by": performed_by}
                )
                continue
            live_status = (before.get("status") or "").lower()
            if live_status != "online":
                results.append(
                    {**base, "result": "skipped", "commands": [],
                     "error": f"ONU offline (live status: {live_status or 'tidak diketahui'})"}
                )
                audit_rows.append(
                    {**base, "preset_id": preset.id, "olt_id": olt.id,
                     "action": "apply_preset", "detail": {"before": before},
                     "result": "skipped",
                     "error": f"ONU offline (live status: {live_status or 'tidak diketahui'})",
                     "performed_by": performed_by}
                )
                continue
            pppoe = pppoe_map.get((pon, onu))
            resolved = resolve_naming_pattern(
                (preset.template or {}).get("naming_pattern"),
                pppoe=pppoe,
                olt_name=olt.name,
                pon=pon,
                onu=onu,
                sn=t.get("serial_number"),
            )
            try:
                commands = build_commands(
                    pon=pon, onu=onu,
                    template=preset.template or {}, resolved_name=resolved,
                )
            except ProvisioningError as exc:
                results.append(
                    {**base, "result": "failed", "commands": [],
                     "error": str(exc)}
                )
                audit_rows.append(
                    {**base, "preset_id": preset.id, "olt_id": olt.id,
                     "action": "apply_preset", "detail": {},
                     "result": "failed", "error": str(exc),
                     "performed_by": performed_by}
                )
                continue
            if not commands:
                results.append(
                    {**base, "result": "skipped", "commands": [],
                     "error": "Template kosong — tidak ada yang diubah."}
                )
                audit_rows.append(
                    {**base, "preset_id": preset.id, "olt_id": olt.id,
                     "action": "apply_preset", "detail": {"before": before},
                     "result": "skipped",
                     "error": "Template kosong — tidak ada yang diubah.",
                     "performed_by": performed_by}
                )
                continue
            # Tulis + save.
            try:
                sess.apply_onu_commands(pon, onu, commands)
            except SaveFailedError as exc:
                # Gate 6: berhenti, jangan lanjutkan batch.
                logger.critical(
                    "Provisioning %s: SAVE GAGAL di ONU %s/%s (%s) — batch dihentikan.",
                    olt.name, pon, onu, exc,
                )
                results.append(
                    {**base, "result": "failed", "commands": commands,
                     "error": str(exc)}
                )
                audit_rows.append(
                    {**base, "preset_id": preset.id, "olt_id": olt.id,
                     "action": "apply_preset",
                     "detail": {"commands": commands, "before": before},
                     "result": "failed", "error": str(exc),
                     "performed_by": performed_by}
                )
                stop_batch = True
                continue
            except ProvisioningError as exc:
                results.append(
                    {**base, "result": "failed", "commands": commands,
                     "error": str(exc)}
                )
                audit_rows.append(
                    {**base, "preset_id": preset.id, "olt_id": olt.id,
                     "action": "apply_preset",
                     "detail": {"commands": commands, "before": before},
                     "result": "failed", "error": str(exc),
                     "performed_by": performed_by}
                )
                continue
            # Gate 7: verifikasi sesudah tulis (baca ulang).
            try:
                after_live = sess.read_onu_config(pon, onu)
            except ProvisioningError as exc:
                results.append(
                    {**base, "result": "failed-verify", "commands": commands,
                     "error": f"baca ulang verifikasi gagal: {exc}"}
                )
                audit_rows.append(
                    {**base, "preset_id": preset.id, "olt_id": olt.id,
                     "action": "apply_preset",
                     "detail": {"commands": commands, "before": before},
                     "result": "failed-verify",
                     "error": f"baca ulang verifikasi gagal: {exc}",
                     "performed_by": performed_by}
                )
                continue
            ok, mismatches = verify_after(
                before=before, after_live=after_live,
                template=preset.template or {}, resolved_name=resolved,
            )
            if not ok:
                results.append(
                    {**base, "result": "failed-verify", "commands": commands,
                     "error": "Verifikasi gagal: " + "; ".join(mismatches)}
                )
                audit_rows.append(
                    {**base, "preset_id": preset.id, "olt_id": olt.id,
                     "action": "apply_preset",
                     "detail": {"commands": commands, "before": before,
                                "after": after_live, "mismatches": mismatches},
                     "result": "failed-verify",
                     "error": "Verifikasi gagal: " + "; ".join(mismatches),
                     "performed_by": performed_by}
                )
                continue
            results.append(
                {**base, "result": "applied", "commands": commands, "error": None}
            )
            audit_rows.append(
                {**base, "preset_id": preset.id, "olt_id": olt.id,
                 "action": "apply_preset",
                 "detail": {"commands": commands, "before": before,
                            "after": after_live},
                 "result": "applied", "error": None,
                 "performed_by": performed_by}
            )
    return {"results": results}


def reboot_onu_blocking(
    *,
    olt: OLT,
    target: dict,
    performed_by: str | None,
) -> dict:
    """Reboot satu ONU (admin-only). Verifikasi live online dulu (gate 1).

    Mengembalikan dict {result, error, detail}. TIDAK ada save (reboot bukan
    perubahan config). Audit row ditulis pemanggil dari hasil ini.

    A1 (celah 2): `detail` diisi output mentah perintah `reboot` + timestamp
    + catatan jujur. "applied" di sini artinya "perintah terkirim tanpa
    penolakan perangkat" — BUKAN konfirmasi ONU benar-benar reboot. Verifikasi
    ONU kembali online dilakukan di luar endpoint (pantau polling berikutnya).
    """
    pon = target["pon_port"]
    onu = target["onu_index"]
    with HsgqProvisioningSession(olt) as sess:
        before = sess.read_onu_config(pon, onu)
        live_status = (before.get("status") or "").lower()
        if live_status != "online":
            return {
                "result": "skipped",
                "error": f"ONU offline (live status: {live_status or 'tidak diketahui'})",
                "detail": {"before": before},
            }
        reboot_out = sess.reboot_onu(pon, onu)
        return {
            "result": "applied",
            "error": None,
            "detail": {
                "reboot_output": (reboot_out or "").strip()[:500],
                "sent_at": datetime.now(timezone.utc).isoformat(),
                "note": (
                    "Perintah reboot terkirim — verifikasi ONU kembali online "
                    "di polling berikutnya (bukan konfirmasi reboot berhasil)."
                ),
                "before": before,
            },
        }


def validate_manual_name(name: str | None) -> str:
    """Validasi + normalisasi nama ONU manual (HSGQ cap 26, UPPERCASE).

    Mengembalikan nama bersih (strip, spasi ganda dirapikan, UPPERCASE).
    Raise ProvisioningError kalau tidak valid (API mengubahnya jadi 422).
    Karakter `"` dan `\\` ditolak (bisa merusak parsing perangkat);
    karakter kontrol juga ditolak.
    """
    if name is None:
        raise ProvisioningError("Nama ONU wajib diisi.")
    cleaned = re.sub(r"\s+", " ", str(name)).strip().upper()
    if not cleaned:
        raise ProvisioningError("Nama ONU tidak boleh kosong.")
    if len(cleaned) > NAME_MAX_LEN:
        raise ProvisioningError(
            f"Nama ONU maksimal {NAME_MAX_LEN} karakter (dapat {len(cleaned)})."
        )
    if '"' in cleaned or "\\" in cleaned:
        raise ProvisioningError(
            'Nama ONU tidak boleh mengandung karakter " atau \\.'
        )
    if any(ord(c) < 32 for c in cleaned):
        raise ProvisioningError(
            "Nama ONU tidak boleh mengandung karakter kontrol."
        )
    return cleaned


def validate_manual_description(desc: str | None) -> str | None:
    """Validasi deskripsi manual (opsional, maks 64 karakter, seperti pola
    auto-naming yang memakai onu_desc = nama pelanggan, cap 64).
    Mengembalikan None kalau kosong; raise ProvisioningError kalau tidak valid.
    """
    if desc is None:
        return None
    cleaned = re.sub(r"\s+", " ", str(desc)).strip()
    if not cleaned:
        return None
    if len(cleaned) > 64:
        raise ProvisioningError(
            f"Deskripsi ONU maksimal 64 karakter (dapat {len(cleaned)})."
        )
    if '"' in cleaned or "\\" in cleaned:
        raise ProvisioningError(
            'Deskripsi ONU tidak boleh mengandung karakter " atau \\.'
        )
    if any(ord(c) < 32 for c in cleaned):
        raise ProvisioningError(
            "Deskripsi ONU tidak boleh mengandung karakter kontrol."
        )
    return cleaned


def rename_onu_manual_blocking(
    *,
    olt: OLT,
    target: dict,
    new_name: str,
    new_desc: str | None,
    performed_by: str | None,
) -> dict:
    """Rename satu ONU secara manual (nama diketik NOC, bukan dari PPPoE).

    Reuse rename_hsgq() dari auto_naming (web /onumgmt — sudah terbukti
    ratusan ONU + verify-after). Liveness dicek via SSH (gate 1, pola yang
    sama dengan reboot); tulis via web; persist via web /system_save.

    `new_name` harus sudah divalidasi validate_manual_name oleh pemanggil.
    `new_desc` None = pakai nama baru sebagai deskripsi (pola auto-naming).
    Mengembalikan dict {result, error, detail}. TIDAK ada save CLI di sini
    (save web yang dipakai — rename_hsgq menulis running config web).
    """
    pon = target["pon_port"]
    onu = target["onu_index"]
    desc = new_desc if new_desc is not None else new_name
    # Gate 1 (live, via SSH — pola sama dengan reboot_onu_blocking).
    with HsgqProvisioningSession(olt) as sess:
        before = sess.read_onu_config(pon, onu)
        live_status = (before.get("status") or "").lower()
        if live_status != "online":
            return {
                "result": "skipped",
                "error": f"ONU offline (live status: {live_status or 'tidak diketahui'})",
                "detail": {"before": before, "old_name": before.get("name")},
            }
        old_name = before.get("name")
    # Tulis via web (HsgqWeb + rename_hsgq — import lazy, cermin
    # resolve_pppoe_map, agar tidak ada risiko circular import).
    try:
        from app.services.auto_naming import HsgqWeb, rename_hsgq, save_hsgq
    except Exception as exc:  # noqa: BLE001
        return {
            "result": "failed",
            "error": f"Gagal memuat modul rename (auto_naming): {exc}",
            "detail": {"before": before, "old_name": old_name},
        }
    web = HsgqWeb(olt.ip_address, [("db", olt.ssh_username or "", decrypt(olt.ssh_password) or "")])
    if not web.login():
        return {
            "result": "failed",
            "error": "Login web OLT gagal (cek kredensial web/SSH OLT).",
            "detail": {"before": before, "old_name": old_name},
        }
    result, detail_str = rename_hsgq(web, pon, onu, new_name, desc)
    base_detail = {
        "before": before,
        "old_name": old_name,
        "new_name": new_name,
        "rename_detail": detail_str,
    }
    if result == "skipped-already-correct":
        return {
            "result": "skipped",
            "error": "Nama sudah sesuai (tidak ada yang diubah).",
            "detail": base_detail,
        }
    if result == "FAILED-bad-fec":
        # fec_mode tidak valid = ONU tidak bisa dibaca via web — paling
        # sering karena ONU offline (temuan Mirit). Perlakukan sebagai
        # skipped (bukan failed) agar NOC bisa coba lagi saat ONU online.
        return {
            "result": "skipped",
            "error": f"ONU tidak bisa dibaca via web (kemungkinan offline) — {detail_str}",
            "detail": base_detail,
        }
    if result == "FAILED-post":
        return {
            "result": "failed",
            "error": f"Rename ditolak perangkat: {detail_str}",
            "detail": base_detail,
        }
    if result == "FAILED-verify":
        return {
            "result": "failed-verify",
            "error": f"Verifikasi gagal sesudah rename: {detail_str}",
            "detail": base_detail,
        }
    if result != "renamed":
        return {
            "result": "failed",
            "error": f"Rename gagal (hasil tidak dikenal: {result} — {detail_str})",
            "detail": base_detail,
        }
    # Persist via web /system_save (pola auto-naming: sekali per batch;
    # di sini sekali per rename karena hanya 1 ONU).
    save_code, save_msg = save_hsgq(web)
    if save_code != 1:
        if save_code == 1013:
            return {
                "result": "failed",
                "error": (
                    "Rename berhasil tapi SAVE GAGAL (code 1013 — file seg-fail; "
                    "jangan retry, jangan reboot; eskalasi ke HSGQ)."
                ),
                "detail": {**base_detail, "save_code": save_code, "save_msg": save_msg},
            }
        return {
            "result": "failed",
            "error": (
                f"Rename berhasil tapi save gagal (code {save_code} — {save_msg}). "
                "Nama mungkin tidak tersimpan permanen."
            ),
            "detail": {**base_detail, "save_code": save_code, "save_msg": save_msg},
        }
    return {
        "result": "applied",
        "error": None,
        "detail": {**base_detail, "save_code": save_code},
    }


def delete_onu_blocking(
    *,
    olt: OLT,
    target: dict,
    performed_by: str | None,
) -> dict:
    """Hapus (deregister) satu ONU (admin-only). TIDAK ada gate online-only
    (ONU offline justru kasus umum: bersih-bersih ONU mati/rusak).

    Alur: baca konfigurasi (pastikan ONU ADA di perangkat) -> `deregister`
    + `save` -> verifikasi 2x (langsung sesudah deregister, dan 10 detik
    kemudian — menangkap auto-re-register). Mengembalikan dict
    {result, error, detail}. TIDAK ada save CLI di sini selain yang
    dijalankan deregister_onu. TIDAK menghapus baris DB (pruning job yang
    membersihkan; audit mencatat deregister).

    Hasil:
    - "skipped": ONU tidak ditemukan di OLT.
    - "failed": baca konfigurasi / deregister / save gagal.
    - "failed-verify": ONU masih ada langsung sesudah deregister.
    - "applied": deregister berhasil. `detail.reregistered` True kalau ONU
      muncul lagi di cek ke-2 (masih tercolok) — hapus permanen butuh cabut
      fisik dulu (dicatat di detail.note + dilaporkan UI).
    """
    pon = target["pon_port"]
    onu = target["onu_index"]
    with HsgqProvisioningSession(olt) as sess:
        # 1. Pastikan ONU ADA di perangkat (baca konfigurasi).
        try:
            before = sess.read_onu_config(pon, onu)
        except ProvisioningError as exc:
            return {
                "result": "failed",
                "error": f"baca konfigurasi gagal: {exc}",
                "detail": {},
            }
        if not (before.get("name") or before.get("status")):
            return {
                "result": "skipped",
                "error": "ONU tidak ditemukan di OLT (tidak ada nama/status dari perangkat).",
                "detail": {"before": before},
            }
        # 2. Deregister + save.
        try:
            dereg_out = sess.deregister_onu(pon, onu)
        except SaveFailedError as exc:
            return {
                "result": "failed",
                "error": str(exc),
                "detail": {"before": before},
            }
        except ProvisioningError as exc:
            return {
                "result": "failed",
                "error": str(exc),
                "detail": {"before": before},
            }
        base_detail = {
            "before": before,
            "deregister_output": (dereg_out or "").strip()[:500],
        }
        # 3. Verifikasi 1: langsung sesudah deregister.
        try:
            gone1 = not sess.onu_exists_on_pon(pon, onu)
        except ProvisioningError as exc:
            return {
                "result": "failed-verify",
                "error": f"verifikasi (cek 1) gagal: {exc}",
                "detail": base_detail,
            }
        if not gone1:
            return {
                "result": "failed-verify",
                "error": (
                    "ONU masih ada sesudah deregister — deregister tidak "
                    "berpengaruh atau terdaftar ulang sangat cepat."
                ),
                "detail": {**base_detail, "verify1_gone": False},
            }
        # 4. Verifikasi 2: 10 detik kemudian (tangkap auto-re-register).
        time.sleep(10)
        try:
            gone2 = not sess.onu_exists_on_pon(pon, onu)
        except ProvisioningError as exc:
            return {
                "result": "failed-verify",
                "error": f"verifikasi (cek 2) gagal: {exc}",
                "detail": {**base_detail, "verify1_gone": True},
            }
        reregistered = not gone2
        if reregistered:
            note = (
                "ONU hilang sesaat, lalu terdaftar ulang otomatis — "
                "cabut fisik bila ingin permanen."
            )
        else:
            note = "ONU berhasil dihapus dan tidak muncul kembali dalam 10 detik."
        return {
            "result": "applied",
            "error": None,
            "detail": {
                **base_detail,
                "verify1_gone": True,
                "verify2_gone": gone2,
                "reregistered": reregistered,
                "note": note,
            },
        }


async def run_blocking(coro_fn, *args, **kwargs):
    """Jalankan fungsi blocking di thread (budget total 120 dtk)."""
    return await asyncio.wait_for(
        asyncio.to_thread(coro_fn, *args, **kwargs), timeout=_TOTAL_BUDGET
    )


__all__ = [
    "MAX_BATCH",
    "PACE_SECONDS",
    "PROVISION_PORT",
    "DELETE_COMMANDS",
    "ProvisioningError",
    "SaveFailedError",
    "is_sraten",
    "validate_conditions",
    "validate_template",
    "validate_preset",
    "validate_manual_name",
    "validate_manual_description",
    "onu_matches_conditions",
    "resolve_naming_pattern",
    "build_commands",
    "parse_show_onu_info",
    "parse_show_port_rate_limit",
    "parse_show_port_vlan",
    "expected_after",
    "verify_after",
    "HsgqProvisioningSession",
    "resolve_pppoe_map",
    "preview_preset_blocking",
    "apply_preset_blocking",
    "reboot_onu_blocking",
    "rename_onu_manual_blocking",
    "delete_onu_blocking",
    "run_blocking",
]
