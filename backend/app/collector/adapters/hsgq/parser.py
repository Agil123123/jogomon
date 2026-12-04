"""Parser output CLI HSGQ-E04MID → struktur polos (`base.py`).

Setiap fungsi menerima output **satu** perintah (sudah dipisah oleh collector),
sehingga tiap parser tidak perlu menebak batas antar-perintah. Pendekatannya
sengaja toleran: kombinasi regex per-baris + pembacaan tabel lebar-tetap
(fixed-width) berdasar posisi header. Antar-revisi firmware label/urutan kolom
bisa bergeser — kalau ada yang meleset, sesuaikan regex/alias di sini saja.

Semua fungsi murni (tanpa I/O) supaya bisa diuji dari fixture teks tanpa OLT.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass

from app.collector.adapters.hsgq.e04mid import (
    ONU_STATE_MAP,
    PON_STATE_MAP,
    map_onu_status,
    map_pon_status,
)
from app.collector.base import ONUData, PONData, UplinkData
from app.models import DeviceStatus, PortStatus

# --------------------------------------------------------------------------
# Regex primitif
# --------------------------------------------------------------------------

# Kunci PON+ONU gabungan, mis. "0/1:5", "0/1/5", "gpon 0/1 5".
_PON_ONU_RE = re.compile(r"(\d{1,3})\s*/\s*(\d{1,3})\s*[:/ ]\s*(\d{1,3})\b")
# Label PON saja, mis. "0/1".
_PON_RE = re.compile(r"\b(\d{1,3})\s*/\s*(\d{1,3})\b")
_FLOAT_RE = re.compile(r"-?\d+\.\d+")
_PCT_RE = re.compile(r"(-?\d+(?:\.\d+)?)\s*%")
# Serial ONU: HWTC1234ABCD / 48575443xxxx / ZTEGxxxxxxxx.
_SERIAL_RE = re.compile(r"\b([A-Z]{2,6}[0-9A-Fa-f]{6,12}|[0-9A-Fa-f]{12,16})\b")
# Baris pemisah tabel ("-----", "=====", "+----+").
_SEPARATOR_RE = re.compile(r"^[\s\-=+_|]+$")
# Rate trafik: "12.5 Mbps", "800 kbit/s", "1500000 bps".
_RATE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*([kmg]?)b(?:ps|it/s|its/sec|/s)?", re.IGNORECASE)

# Rentang daya optik yang masuk akal (dBm) untuk menyaring angka non-optik.
_OPTICAL_MIN = -60.0
_OPTICAL_MAX = 20.0


# --------------------------------------------------------------------------
# Helper umum
# --------------------------------------------------------------------------


def _norm(name: str) -> str:
    """Normalisasi nama kolom → alnum lowercase ("OLT-Rx(dBm)" → "oltrxdbm")."""
    return re.sub(r"[^a-z0-9]", "", name.lower())


# Entitas numerik terpotong di akhir nama ("FINA NI&#039" — titik-koma + sisa
# nama hilang karena cap tampilan CLI 12 karakter). 1-3 digit: "&#039"
# (kode lengkap) vs "&#03"/"&#0" (kode ikut terpotong).
_TRUNC_NUM_ENTITY_RE = re.compile(r"&#(\d{1,3})$")
# Sisa entitas yang tidak lengkap di akhir string ("FARIH NU&#03").
_INCOMPLETE_ENTITY_RE = re.compile(r"&(#\d*|#x[0-9a-fA-F]*|[a-zA-Z]*)$")


def decode_onu_name(raw: str | None) -> str:
    """Decode nama ONU dari tampilan CLI/web perangkat — polish #14 (sisa).

    Perangkat HSGQ menyimpan apostrof sebagai entitas HTML (``&#039;``) lalu
    tampilan CLI memotong nama di 12 karakter, sehingga yang tersisa di
    snapshot bisa berupa entitas utuh (``D&#039;LAUND``), entitas tanpa
    titik-koma (``FINA NI&#039``), atau entitas yang terpotong di tengah
    kode (``FARIH NU&#03``).

    Aturan (sama seperti ``decodeHtmlEntities`` di frontend ``lib/utils.ts``):
    1. Entitas numerik terpotong di akhir (tanpa ``;``) di-decode menjadi
       karakternya HANYA bila kodenya lengkap (3 digit) dan ASCII yang
       bisa dicetak (``&#039`` -> ``'``); kode yang terpotong (``&#03``,
       ``&#0``) atau di luar ASCII (``&#999``) DIBUANG — tidak bisa
       di-decode dengan pasti. Langkah ini HARUS sebelum ``html.unescape``
       karena ``unescape`` juga mendekode entitas tanpa ``;`` (``&#0`` ->
       U+FFFD, ``&#999`` -> chr(999)) — hasil yang salah untuk potongan.
    2. Sisa entitas yang tidak lengkap di akhir dibuang.
    3. Entitas lengkap (dengan ``;``) di-decode (``html.unescape``).
    """
    if not raw:
        return ""
    out = raw
    m = _TRUNC_NUM_ENTITY_RE.search(out)
    if m:
        code = int(m.group(1))
        if 32 <= code <= 126:  # hanya karakter ASCII yang bisa dicetak
            out = out[: m.start()] + chr(code)
        else:
            out = out[: m.start()]
    out = _INCOMPLETE_ENTITY_RE.sub("", out)
    return html.unescape(out)


def _clean_lines(text: str) -> list[str]:
    """Buang baris kosong, separator, dan prompt/echo perintah."""
    out: list[str] = []
    for raw in text.splitlines():
        line = raw.rstrip()
        if not line.strip():
            continue
        if _SEPARATOR_RE.match(line):
            continue
        out.append(line)
    return out


def _first_float(text: str) -> float | None:
    m = _FLOAT_RE.search(text)
    return float(m.group()) if m else None


def _pon_onu_key(line: str) -> tuple[int, int, int] | None:
    """Kunci (slot, port, onu) dari satu baris CLI.

    PERBAIKAN bug #2 (PON hantu, 4 Des 2026): kunci dengan slot != 0
    DITOLAK (return None). Perangkat HSGQ di fleet ini single-slot —
    semua kolektor HSGQ (EPON, JL04-L3, G02ID) mematok slot 0, dan TIDAK
    ADA satu pun PON legit dengan slot != 0 di DB (32 baris slot 26/77
    semuanya hantu, total 0, tanpa ONU). Regex `N/M` yang longgar
    menangkap pola non-PON dari output perangkat — mis. tanggal
    "26/11/2026" (slot 26, port 11) atau rasio "77/4" — lalu
    `assemble_pons` mengubahnya jadi baris PON hantu yang menetap di DB
    (scheduler hanya menandai offline, tidak pernah hapus). Menolak
    slot != 0 di sini membunuh hantu itu di sumbernya: baris tanggal /
    rasio / teks error tidak lagi menjadi PON. Bila suatu hari ada
    chassis HSGQ multi-slot yang legit, ia butuh kolektor sendiri (seperti
    G02ID) — jalur generik ini bukan tempatnya.
    """
    m = _PON_ONU_RE.search(line)
    if not m:
        return None
    slot = int(m.group(1))
    if slot != 0:
        return None
    return slot, int(m.group(2)), int(m.group(3))


def _pon_key(line: str) -> tuple[int, int] | None:
    """Ambil label PON dari baris yang BUKAN baris ONU (tanpa suffix :onu).

    Sama seperti `_pon_onu_key`: slot != 0 ditolak (bug #2 — tanggal
    "26/11" / "26/12" dari output perangkat pernah menjadi PON hantu
    (26,11) / (26,12) lewat parser ini).
    """
    if _PON_ONU_RE.search(line):
        return None
    m = _PON_RE.search(line)
    if not m:
        return None
    slot = int(m.group(1))
    if slot != 0:
        return None
    return slot, int(m.group(2))


def _status_token(line: str, mapping: dict[str, object]) -> str | None:
    """Cari token pada baris yang persis ada di tabel pemetaan status."""
    for tok in re.split(r"[\s,;|]+", line):
        if tok.lower() in mapping:
            return tok
    return None


# --------------------------------------------------------------------------
# Tabel lebar-tetap (fixed-width) berbasis posisi header
# --------------------------------------------------------------------------


class _Table:
    """Pembaca tabel CLI ter-align. Kolom dipisah ≥2 spasi pada baris header;
    sel data diiris memakai posisi awal tiap kolom header."""

    def __init__(self, header_line: str) -> None:
        self.columns: list[tuple[str, int, int | None]] = []
        parts = [p for p in re.split(r"\s{2,}", header_line.strip()) if p]
        spans: list[tuple[str, int]] = []
        pos = 0
        for part in parts:
            idx = header_line.find(part, pos)
            if idx < 0:
                idx = pos
            spans.append((part, idx))
            pos = idx + len(part)
        for i, (name, start) in enumerate(spans):
            end = spans[i + 1][1] if i + 1 < len(spans) else None
            self.columns.append((_norm(name), start, end))

    def cell(self, line: str, predicate) -> str:
        for name, start, end in self.columns:
            if predicate(name):
                return (line[start:end] if end is not None else line[start:]).strip()
        return ""

    def cell_alias(self, line: str, *aliases: str) -> str:
        return self.cell(line, lambda n: any(a in n for a in aliases))


# Pola string error CLI (blocker 4, 4 Des 2026): firmware Sraten menolak
# `show interface brief` ("Unknown command: show interfacebrief") dan
# `_find_table(lines, "interface")` mencocokkan baris error itu sebagai
# header tabel ("show interfacebrief" mengandung "interface"), sehingga
# baris error berikutnya diparse jadi kartu port bernama
# "vty% [VTY] vty[node:4],Unknown command: show interfacebrief".
# Nama port yang cocok pola ini JANGAN PERNAH disimpan ke snapshot/DB.
_CLI_ERROR_TOKENS = (
    "unknown command",
    "invalid command",
    "invalid input",
    "command incomplete",
    "ambiguous command",
    "vty",
    "[vty]",
    "syntax error",
    "% ",
    "show ",
)


def looks_like_cli_error(name: str, *, check_length: bool = True) -> bool:
    """True bila `name` terlihat seperti string error CLI, bukan nama port.

    Dipakai parse_uplink (sumber) dan scheduler._upsert_uplink (pertahanan
    berlapis). Nama port legit di fleet ini: GE01, SFP+, XGE, PON — pendek,
    tanpa spasi dan tanpa koma. Nama error selalu panjang (>32 karakter)
    atau mengandung token error / spasi / koma.

    `check_length=False` dipakai _find_table untuk baris header tabel:
    baris header memang panjang (>32 karakter) dan boleh berkoma — yang
    dicek hanya token error-nya ("Unknown command", "vty", "show ", ...).
    """
    if not name:
        return False
    low = name.strip().lower()
    if any(tok in low for tok in _CLI_ERROR_TOKENS):
        return True
    if not check_length:
        return False
    if len(name.strip()) > 32:
        return True
    if "," in name:
        return True
    return False


def _find_table(lines: list[str], *required: str) -> tuple[_Table, list[str]] | None:
    """Temukan baris header yang memuat semua kata kunci `required`, kembalikan
    (tabel, baris-data setelah header).

    Blocker 4: baris error CLI / echo perintah (mis. "show interfacebrief"
    atau "vty% ... Unknown command: ...") BUKAN header tabel — lewati,
    walau mengandung kata kunci yang dicari ("interface").
    """
    for i, line in enumerate(lines):
        norm = _norm(line)
        if all(req in norm for req in required):
            if looks_like_cli_error(line, check_length=False):
                continue
            return _Table(line), lines[i + 1 :]
    return None


# --------------------------------------------------------------------------
# Chassis: CPU / memori / firmware / uptime
# --------------------------------------------------------------------------


def parse_cpu_memory(text: str) -> tuple[float | None, float | None]:
    """Ekstrak persentase CPU & memori. Prioritas nilai ber-'%'."""
    cpu: float | None = None
    mem: float | None = None
    for line in text.splitlines():
        low = line.lower()
        if cpu is None and "cpu" in low:
            cpu = _percent(line)
        if mem is None and ("mem" in low or "ram" in low):
            mem = _percent(line)
    return cpu, mem


def _percent(line: str) -> float | None:
    m = _PCT_RE.search(line)
    if m:
        return _clamp_pct(float(m.group(1)))
    val = _first_float(line)
    if val is not None and 0.0 <= val <= 100.0:
        return _clamp_pct(val)
    return None


def _clamp_pct(v: float) -> float:
    return round(max(0.0, min(v, 100.0)), 2)


def parse_firmware(text: str) -> str | None:
    """Ambil string versi firmware/software dari baris versi."""
    patterns = (
        r"(?:firmware|software)\s*(?:version|ver|rev)?\s*[:=]?\s*(\S+)",
        r"version\s*[:=]?\s*(\S+)",
    )
    for pat in patterns:
        m = re.search(pat, text, re.IGNORECASE)
        if m:
            fw = m.group(1).strip().strip(",;")
            if fw and fw.lower() not in {"info", "information"}:
                return fw[:80]
    return None


def parse_uptime_seconds(text: str) -> int | None:
    """Konversi deskripsi uptime → detik. Dukung "3 days 4 hours 5 min",
    "3d 4h 5m 6s", dan "HH:MM:SS"."""
    m = re.search(r"uptime\s*[:=]?\s*(.+)", text, re.IGNORECASE)
    scope = m.group(1) if m else text

    total = 0
    matched = False
    units = (
        (r"(\d+)\s*(?:days?|d)\b", 86400),
        (r"(\d+)\s*(?:hours?|hrs?|h)\b", 3600),
        (r"(\d+)\s*(?:minutes?|mins?|m)\b", 60),
        (r"(\d+)\s*(?:seconds?|secs?|s)\b", 1),
    )
    for pat, mult in units:
        um = re.search(pat, scope, re.IGNORECASE)
        if um:
            total += int(um.group(1)) * mult
            matched = True
    if matched:
        return total

    hms = re.search(r"\b(\d+):(\d{1,2}):(\d{1,2})\b", scope)
    if hms:
        h, mi, s = (int(x) for x in hms.groups())
        return h * 3600 + mi * 60 + s
    return None


# --------------------------------------------------------------------------
# PON state
# --------------------------------------------------------------------------


def parse_pon_state(text: str) -> dict[tuple[int, int], PortStatus]:
    """Peta (slot, port) → PortStatus dari `show pon state`."""
    result: dict[tuple[int, int], PortStatus] = {}
    for line in _clean_lines(text):
        key = _pon_key(line)
        if key is None:
            continue
        token = _status_token(line, PON_STATE_MAP)
        result[key] = map_pon_status(token) if token else map_pon_status(line)
    return result


# --------------------------------------------------------------------------
# ONU info
# --------------------------------------------------------------------------


def parse_onu_info(text: str) -> dict[tuple[int, int], dict[int, ONUData]]:
    """Peta (slot, port) → {onu_id: ONUData} dari `show onu info`.

    Regex per-baris: identifikasi kunci PON+ONU, serial (pola vendor), dan token
    status. Nama diambil dari sisa teks deskriptif bila ada.
    """
    result: dict[tuple[int, int], dict[int, ONUData]] = {}
    for line in _clean_lines(text):
        key = _pon_onu_key(line)
        if key is None:
            continue
        slot, port, onu_id = key

        serial_m = _SERIAL_RE.search(line)
        serial = serial_m.group(1) if serial_m else None

        token = _status_token(line, ONU_STATE_MAP)
        status = map_onu_status(token) if token else DeviceStatus.UNKNOWN

        onu = ONUData(
            onu_id=onu_id,
            serial_number=serial,
            name=_onu_name(line, serial),
            status=status,
        )
        result.setdefault((slot, port), {})[onu_id] = onu
    return result


def _onu_name(line: str, serial: str | None) -> str | None:
    """Nama deskriptif ONU dari teks dalam kutip, kalau ada."""
    m = re.search(r'"([^"]{1,120})"', line) or re.search(r"'([^']{1,120})'", line)
    if m:
        return m.group(1).strip()
    return None


# --------------------------------------------------------------------------
# ONU optical
# --------------------------------------------------------------------------


@dataclass(slots=True)
class OpticalReading:
    rx: float | None = None
    tx: float | None = None
    olt_rx: float | None = None
    olt_tx: float | None = None
    distance: float | None = None


def parse_onu_optical(text: str) -> dict[tuple[int, int, int], OpticalReading]:
    """Peta (slot, port, onu) → OpticalReading dari `show onu optical-info`.

    Utamakan tabel lebar-tetap (peran kolom dari header). Kalau header tak
    terdeteksi, fallback posisional: float dalam rentang dBm diambil berurutan
    sebagai rx, tx, olt_rx.
    """
    lines = _clean_lines(text)
    table = _find_table(lines, "rx")
    result: dict[tuple[int, int, int], OpticalReading] = {}

    if table is not None:
        tbl, data_lines = table
        for line in data_lines:
            key = _pon_onu_key(line)
            if key is None:
                continue
            result[key] = _optical_from_table(tbl, line)
        if result:
            return result

    # Fallback posisional.
    for line in lines:
        key = _pon_onu_key(line)
        if key is None:
            continue
        result[key] = _optical_positional(line)
    return result


def _optical_from_table(tbl: _Table, line: str) -> OpticalReading:
    def has(*subs: str):
        return lambda n: all(s in n for s in subs)

    def has_rx(n: str) -> bool:
        return "rx" in n and "olt" not in n

    def has_tx(n: str) -> bool:
        return "tx" in n and "olt" not in n

    return OpticalReading(
        rx=_first_float(tbl.cell(line, has_rx)),
        tx=_first_float(tbl.cell(line, has_tx)),
        olt_rx=_first_float(tbl.cell(line, has("olt", "rx"))),
        olt_tx=_first_float(tbl.cell(line, has("olt", "tx"))),
        distance=_first_float(tbl.cell_alias(line, "dist", "range", "length")),
    )


def _optical_positional(line: str) -> OpticalReading:
    floats = [
        f for f in map(float, _FLOAT_RE.findall(line)) if _OPTICAL_MIN <= f <= _OPTICAL_MAX
    ]
    reading = OpticalReading()
    if floats:
        reading.rx = floats[0]
    if len(floats) > 1:
        reading.tx = floats[1]
    if len(floats) > 2:
        reading.olt_rx = floats[2]
    return reading


def merge_onu_optical(
    onu_map: dict[tuple[int, int], dict[int, ONUData]],
    optical: dict[tuple[int, int, int], OpticalReading],
) -> None:
    """Gabungkan pembacaan optik ke ONUData. ONU yang hanya muncul di optical
    tetap dibuat agar datanya tidak hilang. Mutasi `onu_map` di tempat."""
    for (slot, port, onu_id), reading in optical.items():
        bucket = onu_map.setdefault((slot, port), {})
        onu = bucket.get(onu_id)
        if onu is None:
            onu = ONUData(onu_id=onu_id, status=DeviceStatus.UNKNOWN)
            bucket[onu_id] = onu
        if reading.rx is not None:
            onu.rx_power = reading.rx
        if reading.tx is not None:
            onu.tx_power = reading.tx
        if reading.olt_rx is not None:
            onu.olt_rx_power = reading.olt_rx
        if reading.olt_tx is not None:
            onu.olt_tx_power = reading.olt_tx
        if reading.distance is not None:
            onu.distance = reading.distance


# --------------------------------------------------------------------------
# Assembly PON + ONU
# --------------------------------------------------------------------------


def assemble_pons(
    pon_states: dict[tuple[int, int], PortStatus],
    onu_map: dict[tuple[int, int], dict[int, ONUData]],
) -> list[PONData]:
    """Rakit list PONData dari status PON + ONU. PON yang cuma punya ONU (tanpa
    baris state eksplisit) statusnya disimpulkan dari keberadaan ONU online.

    Jaring pengaman bug #2 (4 Des 2026): entri dengan slot != 0 DIBUANG
    di sini — lapis kedua setelah `_pon_key` / `_pon_onu_key` yang sudah
    menolak slot != 0. Bila suatu parser lain (atau data lama) masih
    menyerahkan slot 26/77, rakitan ini tidak akan mengubahnya jadi PON.
    """
    pons: list[PONData] = []
    for slot, port in sorted(set(pon_states) | set(onu_map)):
        if slot != 0:
            continue
        onus_dict = onu_map.get((slot, port), {})
        onus = [onus_dict[i] for i in sorted(onus_dict)]

        status = pon_states.get((slot, port))
        if status is None:
            status = (
                PortStatus.ONLINE
                if any(o.status is DeviceStatus.ONLINE for o in onus)
                else PortStatus.OFFLINE
            )

        pon = PONData(slot=slot, port=port, status=status, onus=onus)
        # Arah trafik PON (blocker 1, 4 Des 2026): trafik per-ONU diukur
        # dari sudut ONU/OLT-PON — `traffic_in` ONU = upload (masuk OLT
        # dari ONU), `traffic_out` ONU = download (keluar OLT ke ONU).
        # Sedangkan field PON/UI memakai sudut uplink internet: `in` =
        # Down (download), `out` = Up (upload). Jadi arahnya DIBALIK:
        # PON.in (Down) = Σ ONU.out; PON.out (Up) = Σ ONU.in.
        # Bukti Bulus: Σ ONU.out 92,97 ≈ uplink-in 94,26; Σ ONU.in 10,11
        # ≈ uplink-out 10,22. Penjumlahan naive in→in/out→out (sebelum
        # ini) menukar arah dan, karena trafik ONU baru ditempel belakangan
        # oleh scheduler, nilainya 0 di sini — dihitung ulang di
        # scheduler._upsert_pon dari trafik ONU yang sudah di-merge.
        pon.traffic_in_mbps = round(sum(o.traffic_out_mbps or 0.0 for o in onus), 3)
        pon.traffic_out_mbps = round(sum(o.traffic_in_mbps or 0.0 for o in onus), 3)
        pons.append(pon)
    return pons


# --------------------------------------------------------------------------
# Dialek EPON (HSGQ-E04MID varian EPON)
# --------------------------------------------------------------------------
#
# CLI EPON memakai kunci dua tingkat `port/onu` (mis. "1/1", "1/28"), bukan
# `slot/port:onu` gaya GPON. Semua ONU EPON dipetakan ke slot 0 supaya cocok
# dengan model (slot, port). Jadi PON EPON port N → PONData(slot=0, port=N).

# Kunci ONU EPON di awal baris: "1/1", " 1/28". Angka pertama = port,
# kedua = onu id. Dibatasi di awal baris supaya tidak salah tangkap angka lain.
_EPON_ONU_KEY_RE = re.compile(r"^\s*(\d{1,2})\s*/\s*(\d{1,3})\b")
# Baris ringkasan port di `show pon-info`: "PON01   Up   25/27".
_EPON_PON_ROW_RE = re.compile(
    r"^\s*PON\s*0*(\d{1,2})\s+(\S+)\s+(\d+)\s*/\s*(\d+)", re.IGNORECASE
)


def parse_epon_pon_info(text: str) -> dict[int, PortStatus]:
    """Peta port EPON → PortStatus dari `show pon-info`.

    Baris data berbentuk "PON01   Up   25/27" (port, status, online/total).
    Hanya status port yang diambil di sini; jumlah ONU dihitung ulang dari
    daftar ONU sebenarnya di `parse_epon_onu_info`.
    """
    result: dict[int, PortStatus] = {}
    for line in text.splitlines():
        m = _EPON_PON_ROW_RE.match(line)
        if not m:
            continue
        port = int(m.group(1))
        result[port] = map_pon_status(m.group(2))
    return result


def parse_epon_onu_info(port: int, text: str) -> dict[int, ONUData]:
    """Peta onu_id → ONUData dari `show onu-info <port> all`.

    Kolom (fixed-width, dari header):
        PON/ONU  Mac-Address  Status  Auth  Cfg  Reg-time  ONU-Name  ONU-Desc
    Status "Online"/"Offline"/"Initial" dipetakan lewat ONU_STATE_MAP.
    """
    result: dict[int, ONUData] = {}
    lines = _clean_lines(text)
    table = _find_table(lines, "pon", "onu", "status")
    for line in lines:
        m = _EPON_ONU_KEY_RE.match(line)
        if not m or int(m.group(1)) != port:
            continue
        onu_id = int(m.group(2))

        mac = _mac_address(line)
        status = DeviceStatus.UNKNOWN
        name: str | None = None
        if table is not None:
            status_cell = table[0].cell_alias(line, "status", "state")
            name_cell = table[0].cell_alias(line, "onuname", "name")
            if status_cell:
                status = map_onu_status(status_cell)
            if name_cell and name_cell.upper() not in {"NO-DESCRIPTION", "NO-DESCRIPTI"}:
                name = name_cell.strip() or None
                # Fixed-width ONU-Name column can be shorter than configured label.
                # Kolom nama di baris data bergeser ~3 karakter ke kanan dari
                # posisi header (kolom Reg-time data 19 karakter vs header 8),
                # sehingga slice _Table memotong nama jadi 10 karakter
                # ("HERU WIBOWO" -> "HERU WIBOW"). Nama LENGKAP (sampai
                # batas tampilan CLI 12 karakter) masih ada di baris mentah
                # setelah Reg-time. Pemisah nama<->desc TIDAK konsisten:
                # kolom desc mulai di posisi tetap, jadi namanya 12 karakter
                # pemisahnya 1 spasi ("AGUS WAGIANT AGUS WAGIANT"), namanya
                # 11 karakter pemisahnya 2 spasi ("HERU WIBOWO  HERU WIBOWO").
                # Karena itu regex pemisah "\s{2,}" saja gagal untuk nama
                # 12 karakter. Urutan pemulihan (fleet ini desc-nya selalu
                # = nama itu sendiri, atau "NO-DESCRIPTION"):
                #   1. desc == nama (pengulangan): "NAMA NAMA" -> NAMA.
                #   2. pemisah 2+ spasi: "NAMA  DESC-LAIN" -> NAMA.
                #   3. desc NO-DESCRIPTION: "NAMA  NO-DESCRIP..." -> NAMA.
                # Batas: CLI `show onu-info` sendiri memotong nama di 12
                # karakter ("AGUS WAGIANTO" -> "AGUS WAGIANT"); nama penuh
                # 13-26 karakter tidak ada di output CLI ini (hanya di web
                # /onutable & record PPPoE) — lihat _onu_conflict_set.
                _after_regtime = re.search(
                    r"\d{4}/\d{2}/\d{2}\s+\d{2}:\d{2}:\d{2}\s+(.+?)\s*$",
                    line,
                )
                if _after_regtime:
                    _tail = _after_regtime.group(1).strip()
                    _rep = re.match(r"^(.+)\s+\1$", _tail)
                    if _rep:
                        name = _rep.group(1).strip() or name
                    else:
                        _sep2 = re.search(r"^(.+?)\s{2,}", _tail)
                        if _sep2:
                            name = _sep2.group(1).strip() or name
                        else:
                            _nodesc = re.search(
                                r"^(.+?)\s+NO-DESCRIP", _tail, re.IGNORECASE
                            )
                            if _nodesc:
                                name = _nodesc.group(1).strip() or name
        if status is DeviceStatus.UNKNOWN:
            token = _status_token(line, ONU_STATE_MAP)
            if token:
                status = map_onu_status(token)

        # Polish #14 (sisa): nama di CLI bisa membawa entitas HTML
        # ("FINA NI&#039" — apostrof ter-encode lalu terpotong cap 12).
        # Decode di sini agar snapshot (dan DB via upsert) menyimpan nama
        # yang benar ("FINA NI'"), bukan teks entitasnya.
        if name is not None:
            name = decode_onu_name(name) or None

        result[onu_id] = ONUData(
            onu_id=onu_id,
            serial_number=mac,
            name=name,
            status=status,
        )
    return result


def parse_epon_optical(port: int, text: str) -> dict[int, OpticalReading]:
    """Peta onu_id → OpticalReading dari `show optical-diag <port>`.

    Kolom: PON/ONU  ONU-Name  Mac-address  Temperature  Voltage  Bias
           Tx power  Rx power. Tx/Rx dalam dBm.

    Irisan fixed-width tidak dipakai di sini karena batas kolom bisa memotong
    tanda minus nilai Rx (mis. "-20.1773" → "0.1773"). Sebagai gantinya semua
    float dalam rentang dBm diambil; dua terakhir pada baris adalah (tx, rx)
    — Tx power positif (~+2 dBm) selalu mendahului Rx power negatif.
    """
    result: dict[int, OpticalReading] = {}
    for line in _clean_lines(text):
        m = _EPON_ONU_KEY_RE.match(line)
        if not m or int(m.group(1)) != port:
            continue
        onu_id = int(m.group(2))

        floats = [
            f
            for f in map(float, _FLOAT_RE.findall(line))
            if _OPTICAL_MIN <= f <= _OPTICAL_MAX
        ]
        tx = rx = None
        if len(floats) >= 2:
            tx, rx = floats[-2], floats[-1]
        result[onu_id] = OpticalReading(rx=rx, tx=tx)
    return result

# --------------------------------------------------------------------------
# Dialek JL04-L3
# --------------------------------------------------------------------------

_JL04L3_ONU_ROW_RE = re.compile(
    r"EPON0/(\d+):(\d+)\s+(online|offline)\s+"
    r"([0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5})\s+(\d+)\s+(\d+)",
    re.IGNORECASE,
)
_JL04L3_ONU_KEY_RE = re.compile(r"EPON0/(\d+):(\d+)\b")


def parse_jl04l3_onu_status(text: str) -> dict[int, dict[int, ONUData]]:
    """Peta port → {onu_id → ONUData} dari `show onu status all`.

    Kolom: ONU-ID (EPON0/<port>:<onu_id>)  Status  MAC  Distance(m)  RTT(TQ)
           LastRegTime  LastDeregTime  LastDeregReason  AliveTime  Upgrade.
    Alasan "Power Off" = ONU kehilangan listrik → dying_gasp (taksonomi yang
    sama dengan alasan disconnect EPON). "N/A" → alasan tidak diketahui (None).
    deregister_reason hanya dipasang untuk ONU offline (online = episode lama).
    """
    result: dict[int, dict[int, ONUData]] = {}
    for line in _clean_lines(text):
        # search (bukan match): baris data bisa diawali sisa artefak pager
        # ("--More--" + NUL + spasi) yang _clean_output tidak buang semua.
        m = _JL04L3_ONU_ROW_RE.search(line)
        if not m:
            continue
        port = int(m.group(1))
        onu_id = int(m.group(2))
        status = map_onu_status(m.group(3))
        mac = m.group(4).lower()
        distance = float(m.group(5))
        reason = None
        if status is not DeviceStatus.ONLINE and "power off" in line.lower():
            reason = "dying_gasp"
        result.setdefault(port, {})[onu_id] = ONUData(
            onu_id=onu_id,
            serial_number=mac,
            status=status,
            distance=distance,
            deregister_reason=reason,
        )
    return result


def parse_jl04l3_opm_diag(text: str) -> dict[int, dict[int, OpticalReading]]:
    """Peta port → {onu_id → OpticalReading} dari `show onu opm-diag all`.

    Kolom: ONU-ID  Temperature  Voltage  TX Bias  TX Power  RX Power.
    Dua float terakhir pada baris adalah (tx, rx) — sama seperti parser
    optik EPON. Hanya ONU online yang muncul di tabel ini.
    """
    result: dict[int, dict[int, OpticalReading]] = {}
    for line in _clean_lines(text):
        # search (bukan match): alasan sama seperti parse_jl04l3_onu_status.
        m = _JL04L3_ONU_KEY_RE.search(line)
        if not m:
            continue
        port = int(m.group(1))
        onu_id = int(m.group(2))
        floats = [
            f
            for f in map(float, _FLOAT_RE.findall(line))
            if _OPTICAL_MIN <= f <= _OPTICAL_MAX
        ]
        tx = rx = None
        if len(floats) >= 2:
            tx, rx = floats[-2], floats[-1]
        result.setdefault(port, {})[onu_id] = OpticalReading(rx=rx, tx=tx)
    return result


def parse_jl04l3_firmware(text: str) -> str | None:
    """String firmware JL04-L3 dari `show version`: "JL04-L3 <Software Version>"."""
    model = None
    version = None
    m = re.search(r"Olt Device Model:\s*(\S+)", text, re.IGNORECASE)
    if m:
        model = m.group(1).strip()
    m = re.search(r"Software Version:\s*(\S+)", text, re.IGNORECASE)
    if m:
        version = m.group(1).strip()
    if model and version:
        return f"{model} {version}"[:80]
    return version or model


# Kolom Description pada `show onu auth-info all` lebarnya tetap; nama yang
# panjang (mendekati/melebihi lebar kolom) menempel ke kolom Type berikutnya
# tanpa spasi ("CAHYANINGTIYAS_WIJAYANTI1GE+4WiFi") atau 1 spasi
# ("PEGGI_OKTAFIANA 1GE+3FE+1POTS+WiFi"). Type selalu diawali digit+GE/FE
# lalu "+", jadi potong di pola itu. "N/A" = belum dinamai -> None.
# Batasan: nama yang BERAKHIR digit lalu model "1GE" (mis. nama "AGUS2" +
# "1GE+4WiFi" = "AGUS21GE+4WiFi") kehilangan digit akhirnya. Tidak ada nama
# seperti itu di data kami; diterima.
_JL04L3_AUTH_TYPE_RE = re.compile(r"\d+(?:GE|FE)\+")


def _jl04l3_clean_description(raw: str) -> str | None:
    desc = (raw or "").strip()
    if not desc or desc.upper() == "N/A":
        return None
    m = _JL04L3_AUTH_TYPE_RE.search(desc)
    if m:
        desc = desc[: m.start()].strip()
    return desc or None


def parse_jl04l3_onu_auth_info(text: str) -> dict[int, dict[int, str]]:
    """Peta port -> {onu_id -> nama pelanggan} dari `show onu auth-info all`.

    Kolom: ONU-ID (EPON0/<port>:<onu_id>)  LLID  Status  MAC  RTT(TQ)
           Description  Type  Authflag  Exchange  Auth Mode  Loid/Pwd.
    Description = nama yang di-set lewat `onu <id> description <nama>`
    (cap 32, underscore). Hanya ONU online yang muncul di tabel ini.
    """
    result: dict[int, dict[int, str]] = {}
    for line in _clean_lines(text):
        m = _JL04L3_ONU_KEY_RE.search(line)
        if not m:
            continue
        port = int(m.group(1))
        onu_id = int(m.group(2))
        parts = re.split(r"\s{2,}", line.strip())
        if len(parts) < 6:
            continue
        name = _jl04l3_clean_description(parts[5])
        if name:
            result.setdefault(port, {})[onu_id] = name
    return result


# --------------------------------------------------------------------------
# Dialek G02ID (HSGQ G02ID GPON, CLI Huawei-style)
# --------------------------------------------------------------------------
#
# Tabel `show ont-info all` (per port, di subtree `interface gpon <port>`):
#   PON/ONU  Serial  State  Run State  Config State  Match State
#   Last Link down reason  ONT Name
# Kolom dipisah ≥2 spasi; nama ONT boleh berisi spasi tunggal
# ("MASJID AL MUKHAYAT NGANGKRUK") jadi split di \s{2,} aman. Alasan down
# biasanya kosong (7 field); kalau ada, nama jadi field ke-8.
# Status: Run State "Online" → ONLINE; State "Inactive" → OFFLINE;
# sisanya (Active tapi Initial = masih ranging/auth) → UNKNOWN.
# Nama ONT direkam apa adanya, termasuk placeholder "ONT01/002" (lapisan
# audit yang menandai placeholder, bukan parser).
#
# Tabel `show ont-optical all` (hanya ONT online):
#   PON/ONU  ONT-SN  Temp  Voltage  Bias  Tx power  Rx power  OLT Rx  ONT-Name
# Tiga float terakhir dalam rentang dBm adalah (tx, rx, olt_rx) — Temp
# bilangan bulat (tak tertangkap _FLOAT_RE), Voltage/Bias ikut tertangkap
# tapi selalu mendahului ketiganya. Sama pola dengan parser optik EPON/JL04-L3.

_G02ID_ONT_KEY_RE = re.compile(r"^\s*(\d{1,3})\s*/\s*(\d{1,3})\b")


def parse_g02id_ont_info(port: int, text: str) -> dict[int, ONUData]:
    """Peta onu_id → ONUData dari `show ont-info all` satu port GPON."""
    result: dict[int, ONUData] = {}
    for line in _clean_lines(text):
        m = _G02ID_ONT_KEY_RE.match(line)
        if not m or int(m.group(1)) != port:
            continue
        onu_id = int(m.group(2))
        parts = [p for p in re.split(r"\s{2,}", line.strip()) if p]
        if len(parts) < 7:
            continue
        serial = parts[1] if parts[1] else None
        state = parts[2]
        run_state = parts[3]
        # Field ke-7 = nama bila alasan down kosong, field ke-8 bila ada.
        name = parts[7] if len(parts) >= 8 else parts[6]
        name = name.strip() or None

        status = map_onu_status(run_state)
        if state.lower() == "inactive":
            status = DeviceStatus.OFFLINE

        result[onu_id] = ONUData(
            onu_id=onu_id,
            serial_number=serial,
            name=name,
            status=status,
        )
    return result


def parse_g02id_ont_optical(port: int, text: str) -> dict[int, OpticalReading]:
    """Peta onu_id → OpticalReading dari `show ont-optical all` satu port.

    Tiga float terakhir dalam rentang dBm = (tx, rx, olt_rx).
    """
    result: dict[int, OpticalReading] = {}
    for line in _clean_lines(text):
        m = _G02ID_ONT_KEY_RE.match(line)
        if not m or int(m.group(1)) != port:
            continue
        onu_id = int(m.group(2))
        floats = [
            f
            for f in map(float, _FLOAT_RE.findall(line))
            if _OPTICAL_MIN <= f <= _OPTICAL_MAX
        ]
        tx = rx = olt_rx = None
        if len(floats) >= 3:
            tx, rx, olt_rx = floats[-3], floats[-2], floats[-1]
        result[onu_id] = OpticalReading(rx=rx, tx=tx, olt_rx=olt_rx)
    return result


def _mac_address(line: str) -> str | None:
    m = re.search(r"\b([0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5})\b", line)
    return m.group(1).lower() if m else None


# --------------------------------------------------------------------------
# Uplink
# --------------------------------------------------------------------------


# --- Uplink (SFP+/QSFP) ----------------------------------------------------
#
# Denylist string error CLI tinggal di looks_like_cli_error (di atas,
# sebelum _find_table) — dipakai di sini dan di scheduler._upsert_uplink.
def parse_uplink(text: str) -> list[UplinkData]:
    """Parse statistik uplink. Best-effort: butuh kolom rate eksplisit.

    Counter oktet mentah tidak bisa jadi Mbps dari satu snapshot (perlu dua
    sampel), jadi jalur SNMP IF-MIB lebih diandalkan untuk trafik uplink. Di
    sini hanya baris dengan rate eksplisit (bps/kbps/Mbps) yang dihitung.
    """
    lines = _clean_lines(text)
    table = _find_table(lines, "interface") or _find_table(lines, "port")
    if table is None:
        return []

    tbl, data_lines = table
    uplinks: list[UplinkData] = []
    for line in data_lines:
        name = tbl.cell_alias(line, "interface", "port", "name")
        if not name:
            continue
        # Blocker 4: nama port mirip string error CLI -> buang baris ini.
        if looks_like_cli_error(name):
            continue
        status_cell = tbl.cell_alias(line, "status", "state", "oper", "link")
        uplinks.append(
            UplinkData(
                name=name,
                status=map_pon_status(status_cell or line),
                speed_gbps=_speed_gbps(tbl.cell_alias(line, "speed", "highspeed")),
                traffic_in_mbps=_rate_mbps(tbl.cell_alias(line, "in", "rx", "input"))
                or 0.0,
                traffic_out_mbps=_rate_mbps(tbl.cell_alias(line, "out", "tx", "output"))
                or 0.0,
            )
        )
    return uplinks


def _speed_gbps(cell: str) -> float:
    val = _first_float(cell)
    if val is None:
        m = re.search(r"(\d+)", cell)
        val = float(m.group(1)) if m else None
    if val is None:
        return 1.0
    # Heuristik: >100 dianggap Mbps → konversi ke Gbps.
    return round(val / 1000, 3) if val > 100 else val


def _rate_mbps(cell: str) -> float | None:
    m = _RATE_RE.search(cell)
    if not m:
        return None
    value = float(m.group(1))
    unit = m.group(2).lower()
    if unit == "g":
        return round(value * 1000, 3)
    if unit == "m":
        return round(value, 3)
    if unit == "k":
        return round(value / 1000, 6)
    # Tanpa prefix = bit/detik.
    return round(value / 1_000_000, 6)


# --- Alarm history (alasan disconnect) -----------------------------------
# Satu baris event, mis.:
#   1024  [2026/11/24 15:35:17]  Warning: ONU 3/2 b4:64:15:b3:1d:ef Onu deregister, Reason:Laser out
#   1023  [2026/11/24 15:35:15]  Warning: ONU 3/2 b4:64:15:b3:1d:ef ONU dying gasp
_ALARM_HISTORY_RE = re.compile(
    r"^\s*\d+\s+\[(\d{4}/\d{2}/\d{2} \d{2}:\d{2}:\d{2})\]\s+"
    r"(?:Warning|Info): ONU (\d+)/(\d+) [0-9a-fA-F:]+ (.*)$"
)


def _normalize_dereg_reason(raw: str) -> str:
    """Laser out -> laser_out, Manual Reboot -> manual_reboot, dst."""
    norm = raw.strip().lower().replace(" ", "_").replace("-", "_")
    return norm or "unknown"


def parse_alarm_history(text: str) -> dict[tuple[int, int], str]:
    """Peta (port, onu_id) -> alasan disconnect episode terakhir.

    File history diurutkan terbaru-dulu, jadi dibaca kronologis (dibalik).
    Satu episode = sejak "link up" terakhir: kalau ada event "dying gasp"
    di episode itu, alasannya dying_gasp (ONU sempat kirim sinyal mati
    sebelum putus); kalau tidak, dipakai Reason dari event deregister
    ("Laser out" / "Manual Reboot" / ...). Hanya ONU yang punya event
    deregister yang masuk peta; pemanggil hanya memakai yang offline.
    """
    events: list[tuple[str, int, int, str, str]] = []
    for line in text.splitlines():
        m = _ALARM_HISTORY_RE.match(line)
        if not m:
            continue
        ts, port, onu, detail = m.group(1), int(m.group(2)), int(m.group(3)), m.group(4).strip()
        low = detail.lower()
        if low.startswith("onu dying gasp"):
            kind = "gasp"
        elif low.startswith("onu deregister"):
            kind = "deregister"
        elif low.startswith("onu link up"):
            kind = "link_up"
        else:
            continue
        events.append((ts, port, onu, kind, detail))

    # Alasan diputuskan PADA SAAT event deregister, memakai flag gasp
    # episode itu — link up setelahnya tidak boleh mengubahnya retroaktif.
    gasp_since_linkup: set[tuple[int, int]] = set()
    result: dict[tuple[int, int], str] = {}
    for _ts, port, onu, kind, detail in reversed(events):
        key = (port, onu)
        if kind == "link_up":
            gasp_since_linkup.discard(key)
        elif kind == "gasp":
            gasp_since_linkup.add(key)
        elif kind == "deregister":
            if key in gasp_since_linkup:
                result[key] = "dying_gasp"
            else:
                m = re.search(r"Reason:(.+)$", detail, re.IGNORECASE)
                result[key] = _normalize_dereg_reason(m.group(1).strip() if m else "")
    return result


__all__ = [
    "OpticalReading",
    "parse_cpu_memory",
    "parse_firmware",
    "parse_uptime_seconds",
    "parse_pon_state",
    "parse_onu_info",
    "parse_onu_optical",
    "merge_onu_optical",
    "assemble_pons",
    "parse_uplink",
    "parse_epon_pon_info",
    "parse_epon_onu_info",
    "parse_epon_optical",
    "parse_alarm_history",
    "parse_g02id_ont_info",
    "parse_g02id_ont_optical",
]
