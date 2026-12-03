"""Konstanta spesifik HSGQ-E04MID: perintah CLI, OID SNMP, pemetaan status.

Semua yang device-specific dikumpulkan di sini supaya `ssh.py`, `snmp.py`, dan
`parser.py` tetap generik. Kalau revisi firmware mengubah label perintah atau
urutan kolom, cukup sunting file ini.

Status verifikasi:
* OID standar (SNMPv2-MIB, IF-MIB, HOST-RESOURCES-MIB) — aman, standar lintas
  vendor. Inilah yang dipakai jalur SNMP.
* OID ONU enterprise (optik/serial per-ONU) — BELUM terkonfirmasi di E04MID,
  jadi sengaja `None`. Konsekuensinya: SNMP tidak menghasilkan data ONU dan
  snapshot-nya `is_partial`; optik pelanggan mengandalkan SSH.
* Perintah CLI — best-effort dari dialek CLI HSGQ/Realtek EPON-GPON. Beberapa
  alias disertakan karena label berbeda antar-firmware; perintah yang tidak
  dikenal hanya menghasilkan pesan error di output dan diabaikan parser.
"""

from __future__ import annotations

import re

from app.models import DeviceStatus, PortStatus

# --------------------------------------------------------------------------
# Identitas & profil perangkat
# --------------------------------------------------------------------------

VENDOR = "HSGQ"
MODEL = "HSGQ-E04MID"
# 4 port GPON (nama "E04"). Dipakai sebagai sanity-check, bukan batas keras.
# PERBAIKAN bug #2 (4 Des 2026): parser generik TIDAK LAGI menerima slot
# apa pun — kunci dengan slot != 0 ditolak di `_pon_key` / `_pon_onu_key`
# (parser.py) dan dibuang di `assemble_pons`. Perangkat HSGQ di fleet ini
# single-slot (slot 0); slot 26/77 yang dulu diterima ternyata tanggal
# ("26/11") / rasio ("77/4") yang salah parse menjadi PON hantu.
PON_PORT_COUNT = 4
# Batas ONU per PON pada GPON (splitter 1:128).
MAX_ONU_PER_PON = 128


# --------------------------------------------------------------------------
# Perintah CLI (jalur SSH)
# --------------------------------------------------------------------------

# Dikirim sekali di awal sesi supaya output tidak terpotong pager. Dialek
# berbeda antar-firmware, jadi dicoba semuanya; yang ditolak tidak berbahaya.
# `ssh.py` tetap punya penanganan `--More--` sebagai jaring pengaman.
CMD_DISABLE_PAGING: tuple[str, ...] = (
    "terminal length 0",
    "screen-length 0 temporary",
    "no page",
)

# --- Perintah pengumpul data ---
CMD_SYSTEM_INFO = "show system-info"
CMD_VERSION = "show version"
CMD_CPU = "show cpu"
CMD_MEMORY = "show memory"
CMD_PON_STATE = "show pon state"
CMD_ONU_INFO = "show onu info"
CMD_ONU_OPTICAL = "show onu optical-info"
CMD_UPLINK = "show interface brief"

# Urutan eksekusi satu siklus poll. Chassis dulu (murah & cepat memastikan sesi
# hidup), baru tabel PON/ONU yang panjang.
COLLECT_COMMANDS: tuple[str, ...] = (
    CMD_SYSTEM_INFO,
    CMD_VERSION,
    CMD_CPU,
    CMD_MEMORY,
    CMD_PON_STATE,
    CMD_ONU_INFO,
    CMD_ONU_OPTICAL,
    CMD_UPLINK,
)


# --------------------------------------------------------------------------
# Dialek EPON (HSGQ-E04MID varian EPON, mis. firmware *_IRT_*)
# --------------------------------------------------------------------------
#
# Berbeda total dari dialek GPON di atas: perintah `show` global GPON
# (`show pon state`, `show onu info`, ...) ditolak "Unknown command". EPON
# butuh masuk mode enable→config dulu, lalu memakai perintah per-port
# (`show onu-info <port> all`, `show optical-diag <port>`). Kunci ONU-nya
# dua tingkat `port/onu` (bukan `slot/port:onu` gaya GPON), jadi slot
# dipatok 0 saat dipetakan ke model (slot, port).
#
# Deteksi: `show pon-info` mengembalikan tabel PON EPON (PON01 Up 25/27);
# kalau parser EPON menghasilkan minimal satu port, jalur EPON dipakai.

# Masuk privileged + config mode. Wajib di EPON; di firmware lain paling
# banter menghasilkan error yang tidak berbahaya.
CMD_EPON_ENTER: tuple[str, ...] = ("enable", "configure")

CMD_EPON_PON_INFO = "show pon-info"
# Riwayat event ONU (deregister + dying gasp + link up). Hanya ada di
# mode configure; dipakai untuk alasan disconnect ONU offline.
CMD_ALARM_HISTORY = "show alarm-history"
CMD_EPON_VERSION = "show version"
CMD_EPON_CPU = "show cpu-usage"
CMD_EPON_MEMORY = "show memory"

# Jumlah maksimum port EPON pada chassis (CLI: EPON port id <1-8>).
EPON_PON_PORT_MAX = 8


def cmd_epon_onu_info(port: int) -> str:
    """Daftar ONU + status untuk satu port EPON."""
    return f"show onu-info {port} all"


def cmd_epon_optical(port: int) -> str:
    """Diagnosa optik (Tx/Rx dBm) untuk satu port EPON."""
    return f"show optical-diag {port}"

# --------------------------------------------------------------------------
# Dialek JL04-L3 (platform EPON lama, mis. firmware V2.03.76R)
# --------------------------------------------------------------------------
#
# Beda total dari dialek GPON maupun EPON HSGQ-E04MID: perintah `show` global
# GPON maupun `show pon-info` / `show onu-info <port> all` ditolak. Tabel ONU
# ada di `show onu status all` (semua ONU + status + MAC + jarak + alasan
# deregister terakhir) dan diagnosa optik di `show onu opm-diag all`.
# Login CLI-nya memakai prompt "Login:" (bukan "username:") dan baris perintah
# HANYA disubmit CR (\r) — LF (\n) jadi Enter kosong dan menggagalkan login.
# Masuk mode config: "configure terminal" (bare "configure" → incomplete).
# Kunci ONU-nya "EPON0/<port>:<onu_id>" (bukan "slot/port:onu" gaya GPON),
# jadi slot dipatok 0 saat dipetakan ke model (slot, port) — sama seperti EPON.

# Masuk privileged + config mode. Wajib di JL04-L3; "configure" saja incomplete.
CMD_JL04L3_ENTER: tuple[str, ...] = ("enable", "configure terminal")

CMD_JL04L3_ONU_STATUS = "show onu status all"
CMD_JL04L3_ONU_OPM = "show onu opm-diag all"
CMD_JL04L3_VERSION = "show version"
CMD_JL04L3_ONU_AUTH_INFO = "show onu auth-info all"

# --------------------------------------------------------------------------
# Dialek G02ID (HSGQ G02ID GPON, mis. firmware V1.1.4ID — CLI Huawei-style)
# --------------------------------------------------------------------------
#
# Beda total dari dialek GPON/EPON/JL04-L3: perintah `show` global GPON maupun
# EPON (`show pon state`, `show onu info`, `show pon-info`, `show onu-info`)
# ditolak "Unknown command". Tabel ONT ada di subtree `interface gpon <port>`:
#   `show ont-info all`    (PON/ONU, Serial, State, Run State, ONT Name)
#   `show ont-optical all` (PON/ONU, ONT-SN, Temp, Voltage, Bias,
#                            Tx power, Rx power, OLT Rx, ONT-Name)
# `show ont-info` / `show ont-optical` tanpa argumen = "Command incomplete";
# butuh `all` atau ID ONT (0-127). Port kosong menjawab
# "In port N, the total of ONTs are: 0, online: 0" (ont-info) /
# "Error, not found any online ont" (ont-optical).
# Masuk mode config: bare "configure" ("configure terminal" → incomplete).
# Kunci ONU-nya "<port>/<onu>" (mis. "1/0"), jadi slot dipatok 0 saat dipetakan
# ke model (slot, port) — sama seperti EPON/JL04-L3.
# Login SSH langsung ke prompt `>` (tanpa login CLI interaktif, seperti Mirit).
# `show version` di enable mode memberi firmware (Software Version).

# Masuk privileged + config mode. Wajib di G02ID; "configure terminal" incomplete.
CMD_G02ID_ENTER: tuple[str, ...] = ("enable", "configure")
CMD_G02ID_VERSION = "show version"
CMD_G02ID_ONT_INFO = "show ont-info all"
CMD_G02ID_ONT_OPTICAL = "show ont-optical all"

# Jumlah maksimum port GPON pada chassis G02ID (model ini 2 port: gpon 1-2).
G02ID_PON_PORT_MAX = 4


def cmd_g02id_interface(port: int) -> str:
    """Masuk subtree konfigurasi satu port GPON."""
    return f"interface gpon {port}"

# --------------------------------------------------------------------------
# OID SNMP
# --------------------------------------------------------------------------

# SNMPv2-MIB — skalar.
OID_SYS_DESCR = "1.3.6.1.2.1.1.1.0"
OID_SYS_UPTIME = "1.3.6.1.2.1.1.3.0"
OID_SYS_NAME = "1.3.6.1.2.1.1.5.0"

# HOST-RESOURCES-MIB — CPU & memori (tabel, di-walk).
OID_CPU_LOAD = "1.3.6.1.2.1.25.3.3.1.2"  # hrProcessorLoad (persen per core)
OID_STORAGE_DESCR = "1.3.6.1.2.1.25.2.3.1.3"  # hrStorageDescr
OID_STORAGE_SIZE = "1.3.6.1.2.1.25.2.3.1.5"  # hrStorageSize (unit alokasi)
OID_STORAGE_USED = "1.3.6.1.2.1.25.2.3.1.6"  # hrStorageUsed (unit alokasi)

# IF-MIB — inventaris & status interface.
OID_IF_DESCR = "1.3.6.1.2.1.2.2.1.2"  # ifDescr
OID_IF_PHYS_ADDRESS = "1.3.6.1.2.1.2.2.1.6"  # ifPhysAddress (MAC interface)
OID_IF_ADMIN_STATUS = "1.3.6.1.2.1.2.2.1.7"  # ifAdminStatus
OID_IF_OPER_STATUS = "1.3.6.1.2.1.2.2.1.8"  # ifOperStatus
OID_IF_HIGH_SPEED = "1.3.6.1.2.1.31.1.1.1.15"  # ifHighSpeed (Mbps)
# Counter 64-bit. Butuh dua sampel untuk jadi rate — perhitungan delta ada di
# layer persist/scheduler, bukan di adapter.
OID_IF_HC_IN_OCTETS = "1.3.6.1.2.1.31.1.1.1.6"  # ifHCInOctets
OID_IF_HC_OUT_OCTETS = "1.3.6.1.2.1.31.1.1.1.10"  # ifHCOutOctets

# Enterprise OID ONU — BELUM terkonfirmasi di E04MID. Jangan diisi tebakan:
# walk ke subtree yang salah bikin polling lambat tanpa hasil. Isi setelah
# `snmpwalk` di perangkat nyata memastikan indeks & skala nilainya.
OID_ONU_SERIAL: str | None = None
OID_ONU_STATUS: str | None = None
OID_ONU_RX_POWER: str | None = None
OID_ONU_TX_POWER: str | None = None
OID_ONU_DISTANCE: str | None = None

# ifOperStatus (IF-MIB) → PortStatus.
IF_OPER_STATUS_MAP: dict[int, PortStatus] = {
    1: PortStatus.ONLINE,  # up
    2: PortStatus.OFFLINE,  # down
    3: PortStatus.OFFLINE,  # testing
    4: PortStatus.OFFLINE,  # unknown
    5: PortStatus.STANDBY,  # dormant
    6: PortStatus.OFFLINE,  # notPresent
    7: PortStatus.OFFLINE,  # lowerLayerDown
}


# --------------------------------------------------------------------------
# Pemetaan status CLI
# --------------------------------------------------------------------------

# Token status port PON. Kunci selalu lowercase.
PON_STATE_MAP: dict[str, PortStatus] = {
    "up": PortStatus.ONLINE,
    "online": PortStatus.ONLINE,
    "enable": PortStatus.ONLINE,
    "enabled": PortStatus.ONLINE,
    "active": PortStatus.ONLINE,
    "normal": PortStatus.ONLINE,
    "working": PortStatus.ONLINE,
    "down": PortStatus.OFFLINE,
    "offline": PortStatus.OFFLINE,
    "disable": PortStatus.OFFLINE,
    "disabled": PortStatus.OFFLINE,
    "shutdown": PortStatus.OFFLINE,
    "fault": PortStatus.OFFLINE,
    "los": PortStatus.OFFLINE,
    "linkdown": PortStatus.OFFLINE,
    "notpresent": PortStatus.OFFLINE,
    "absent": PortStatus.OFFLINE,
    "standby": PortStatus.STANDBY,
    "dormant": PortStatus.STANDBY,
    "inactive": PortStatus.STANDBY,
}

# Token status ONU. O5 = operational state GPON; O1–O4 masih proses aktivasi.
ONU_STATE_MAP: dict[str, DeviceStatus] = {
    "online": DeviceStatus.ONLINE,
    "up": DeviceStatus.ONLINE,
    "working": DeviceStatus.ONLINE,
    "active": DeviceStatus.ONLINE,
    "normal": DeviceStatus.ONLINE,
    "o5": DeviceStatus.ONLINE,
    "operation": DeviceStatus.ONLINE,
    "offline": DeviceStatus.OFFLINE,
    "down": DeviceStatus.OFFLINE,
    "los": DeviceStatus.OFFLINE,
    "losi": DeviceStatus.OFFLINE,
    "lofi": DeviceStatus.OFFLINE,
    "dyinggasp": DeviceStatus.OFFLINE,
    "dying-gasp": DeviceStatus.OFFLINE,
    "powerdown": DeviceStatus.OFFLINE,
    "deactive": DeviceStatus.OFFLINE,
    "disable": DeviceStatus.OFFLINE,
    "unknown": DeviceStatus.UNKNOWN,
    "init": DeviceStatus.UNKNOWN,
    "initial": DeviceStatus.UNKNOWN,
    "ranging": DeviceStatus.UNKNOWN,
    "authing": DeviceStatus.UNKNOWN,
    "auth": DeviceStatus.UNKNOWN,
    "standby": DeviceStatus.UNKNOWN,
    "o1": DeviceStatus.UNKNOWN,
    "o2": DeviceStatus.UNKNOWN,
    "o3": DeviceStatus.UNKNOWN,
    "o4": DeviceStatus.UNKNOWN,
}


def _token_priority(mapping: dict[str, object], *groups: object) -> tuple[str, ...]:
    """Susun token berdasar prioritas nilai, token terpanjang lebih dulu.

    Panjang menang supaya "linkdown" tidak keduluan "down", dan urutan grup
    menentukan pemenang saat satu baris memuat token bertentangan (mis. admin
    "up" tapi oper "down").
    """
    ordered: list[str] = []
    for group in groups:
        ordered.extend(
            sorted((t for t, v in mapping.items() if v is group), key=len, reverse=True)
        )
    return tuple(ordered)


# Fail-safe: status negatif diperiksa lebih dulu, lalu standby, baru positif.
# Baris "admin up / oper down" jadi OFFLINE — lebih baik alarm palsu daripada
# gangguan yang tidak terlihat.
_PON_TOKEN_ORDER = _token_priority(
    PON_STATE_MAP, PortStatus.OFFLINE, PortStatus.STANDBY, PortStatus.ONLINE
)
_ONU_TOKEN_ORDER = _token_priority(
    ONU_STATE_MAP, DeviceStatus.OFFLINE, DeviceStatus.UNKNOWN, DeviceStatus.ONLINE
)

# Cache regex per token — dipanggil per baris untuk tiap ONU.
_TOKEN_RE_CACHE: dict[str, re.Pattern[str]] = {}


def _has_token(text: str, token: str) -> bool:
    """Cocokkan token utuh, bukan substring. Mencegah "up" cocok di "uplink"
    atau "backup", dan "los" cocok di "close"/"loss-of-nothing"."""
    pattern = _TOKEN_RE_CACHE.get(token)
    if pattern is None:
        pattern = re.compile(rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])")
        _TOKEN_RE_CACHE[token] = pattern
    return pattern.search(text) is not None


def map_pon_status(text: str | None) -> PortStatus:
    """Status PON dari token tunggal ATAU seluruh baris. Default OFFLINE —
    port yang tidak bisa dipastikan naik diperlakukan sebagai tidak melayani."""
    if not text:
        return PortStatus.OFFLINE
    low = text.strip().lower()
    exact = PON_STATE_MAP.get(low)
    if exact is not None:
        return exact
    for token in _PON_TOKEN_ORDER:
        if _has_token(low, token):
            return PON_STATE_MAP[token]
    return PortStatus.OFFLINE


def map_onu_status(text: str | None) -> DeviceStatus:
    """Status ONU dari token tunggal ATAU seluruh baris. Default UNKNOWN supaya
    ONU yang statusnya tak terbaca tidak memicu alarm LOS palsu."""
    if not text:
        return DeviceStatus.UNKNOWN
    low = text.strip().lower()
    exact = ONU_STATE_MAP.get(low)
    if exact is not None:
        return exact
    for token in _ONU_TOKEN_ORDER:
        if _has_token(low, token):
            return ONU_STATE_MAP[token]
    return DeviceStatus.UNKNOWN


__all__ = [
    "VENDOR",
    "MODEL",
    "PON_PORT_COUNT",
    "MAX_ONU_PER_PON",
    "CMD_DISABLE_PAGING",
    "CMD_SYSTEM_INFO",
    "CMD_VERSION",
    "CMD_CPU",
    "CMD_MEMORY",
    "CMD_PON_STATE",
    "CMD_ONU_INFO",
    "CMD_ONU_OPTICAL",
    "CMD_UPLINK",
    "COLLECT_COMMANDS",
    "OID_SYS_DESCR",
    "OID_SYS_UPTIME",
    "OID_SYS_NAME",
    "OID_CPU_LOAD",
    "OID_STORAGE_DESCR",
    "OID_STORAGE_SIZE",
    "OID_STORAGE_USED",
    "OID_IF_DESCR",
    "OID_IF_PHYS_ADDRESS",
    "OID_IF_ADMIN_STATUS",
    "OID_IF_OPER_STATUS",
    "OID_IF_HIGH_SPEED",
    "OID_IF_HC_IN_OCTETS",
    "OID_IF_HC_OUT_OCTETS",
    "OID_ONU_SERIAL",
    "OID_ONU_STATUS",
    "OID_ONU_RX_POWER",
    "OID_ONU_TX_POWER",
    "OID_ONU_DISTANCE",
    "IF_OPER_STATUS_MAP",
    "PON_STATE_MAP",
    "ONU_STATE_MAP",
    "map_pon_status",
    "map_onu_status",
    "CMD_JL04L3_ENTER",
    "CMD_JL04L3_ONU_STATUS",
    "CMD_JL04L3_ONU_OPM",
    "CMD_JL04L3_VERSION",
    "CMD_JL04L3_ONU_AUTH_INFO",
    "CMD_G02ID_ENTER",
    "CMD_G02ID_VERSION",
    "CMD_G02ID_ONT_INFO",
    "CMD_G02ID_ONT_OPTICAL",
    "G02ID_PON_PORT_MAX",
    "cmd_g02id_interface",
]
