"""Collector Telnet JL04-L3 (platform EPON lama tanpa SSH, mis. V1600D-MINI).

Dipakai kalau OLT tidak punya SSH sama sekali (firmware mini tidak
menyediakan toggle SSH di web maupun CLI) tapi Telnet-nya hidup. Jalur
datanya identik dengan dialek JL04-L3 di `ssh.py` — `show onu status all` +
`show onu opm-diag all` + `show onu auth-info all` di config mode — hanya
transportnya Telnet (raw socket) bukan SSH (paramiko).

Kenapa raw socket, bukan `telnetlib`: `telnetlib` menegosiasikan IAC
(WILL/WONT/DO/DONT) dan dihapus dari Python 3.13; pendekatan raw socket +
buang sekuens IAC tanpa membalas sudah terbukti bekerja melawan perangkat
ini (probe Telnet .42) dan tidak bergantung pada modul yang akan dihapus.
Baris perintah dikirim CRLF (`\\r\\n`) — Telnet server JL04-L3 menerimanya,
berbeda dengan SSH invoke_shell yang butuh CR-only.
"""

from __future__ import annotations

import asyncio
import logging
import re
import socket
import time

from app.collector.adapters.hsgq import e04mid as k
from app.collector.adapters.hsgq import parser
from app.collector.base import CollectorError, OLTSnapshot, PONData
from app.models import OLT, DeviceStatus, PollingProtocol, PortStatus
from app.services.crypto import decrypt

logger = logging.getLogger(__name__)

# Batas waktu total satu sesi Telnet (connect + semua perintah).
_TOTAL_BUDGET = 60.0
_CONNECT_TIMEOUT = 10
# Baca banner login setelah koneksi dibuka.
_BANNER_IDLE = 3.0
_BANNER_DEADLINE = 15.0
# Perintah setup (enable/paging) balasannya pendek.
_SETUP_WAIT = 4.0
# Diam selama _IDLE_TIMEOUT detik setelah byte terakhir = perintah selesai.
_IDLE_TIMEOUT = 1.5
# Idle lebih longgar untuk perintah per-tabel: firmware meng-echo perintah
# lebih dulu, lalu berpikir sebelum mengirim blok data.
_TABLE_CMD_IDLE = 3.0
# Batas keras per perintah (safety net kalau ada yang menggantung).
_MAX_CMD_WAIT = 25.0
_POLL_INTERVAL = 0.05
_RECV_BYTES = 4096

# --- Regex pembersih terminal (sama seperti ssh.py) ---
_ANSI_RE = re.compile(r"\x1b\[[0-9;?=]*[A-Za-z]|\x1b\][^\x07]*\x07|\x1b[()][AB012]")
_MORE_RE = re.compile(r"--\s*more\s*--|<\s*more\s*>|press any key", re.IGNORECASE)
_MORE_LINE_RE = re.compile(
    r"[ \t]*-{2,}\s*more\s*-{2,}[ \t]*|<\s*more\s*>|press any key[^\n]*", re.IGNORECASE
)
# Baris prompt: satu token diakhiri #, > atau $ (mis. "OLT#", "OLT(config)#").
_PROMPT_LINE_RE = re.compile(r"^[\w\s\-\.]+(?:\([^)]*\))?[#>$]$")

_IAC = 255


def _strip_iac(data: bytes) -> bytes:
    """Buang sekuens negosiasi Telnet (IAC ...) tanpa membalasnya.

    Server tetap mengirim data walau tidak ada balasan negosiasi — terbukti
    pada probe Telnet .42. Menelan IAC apa adanya lebih aman daripada
    `telnetlib` yang membalas DO/DONT dan bisa mengubah mode terminal.
    """
    out = bytearray()
    i = 0
    while i < len(data):
        b = data[i]
        if b == _IAC:
            if i + 1 >= len(data):
                break
            cmd = data[i + 1]
            if cmd in (251, 252, 253, 254):  # WILL/WONT/DO/DONT + option byte
                i += 3
            elif cmd == 250:  # SB ... SE
                j = data.find(bytes([_IAC, 240]), i + 2)
                i = len(data) if j < 0 else j + 2
            else:
                i += 2
        else:
            out.append(b)
            i += 1
    return bytes(out)


class _TelnetSession:
    """Sesi Telnet raw socket: expect / read_idle / send (CRLF).

    Dipakai sekali per siklus poll; `close()` menutup socket.
    """

    def __init__(self, host: str, port: int, *, connect_timeout: int = _CONNECT_TIMEOUT) -> None:
        self._sock = socket.create_connection((host, port), timeout=connect_timeout)
        self._sock.settimeout(0.5)
        self._buf = b""

    def _fill(self) -> bool:
        """Isi buffer dari socket. True kalau masih terhubung (walau timeout)."""
        try:
            data = self._sock.recv(_RECV_BYTES)
        except socket.timeout:
            return True
        except OSError:
            return False
        if not data:
            return False
        self._buf += _strip_iac(data)
        return True

    def expect(self, needles: list[bytes], timeout: float = 10.0) -> bytes | None:
        """Baca sampai salah satu needle muncul (case-insensitive).

        Mengembalikan buffer yang terkumpul (termasuk needle) atau None kalau
        timeout tanpa ada byte sama sekali. Buffer dikosongkan.
        """
        needles = [n.lower() for n in needles]
        start = time.monotonic()
        while time.monotonic() - start < timeout:
            if any(n in self._buf.lower() for n in needles):
                txt, self._buf = self._buf, b""
                return txt
            if not self._fill():
                break
        txt, self._buf = self._buf, b""
        return txt if txt else None

    def read_idle(self, idle: float, *, deadline: float) -> str:
        """Baca sampai (a) prompt muncul di ekor, (b) diam >= `idle`, atau
        (c) `deadline` terlewat. Menjawab `--More--` dengan spasi."""
        chunks: list[str] = []
        start = last = time.monotonic()
        while True:
            now = time.monotonic()
            if now - start > deadline:
                break
            if self._fill():
                if self._buf:
                    chunks.append(self._buf.decode("utf-8", "replace"))
                    self._buf = b""
                    last = time.monotonic()
                    if _MORE_RE.search(chunks[-1]):
                        try:
                            self._sock.sendall(b" ")
                        except OSError:
                            break
                        continue
                    if _tail_is_prompt(chunks):
                        time.sleep(_POLL_INTERVAL)
                        if not self._fill() or not self._buf:
                            break
                        continue
                continue
            else:
                break
            if chunks and (now - last) >= idle:
                break
            time.sleep(_POLL_INTERVAL)
        return "".join(chunks)

    def send(self, line: str) -> None:
        try:
            self._sock.sendall(line.encode() + b"\r\n")
        except OSError as exc:
            raise CollectorError(f"Telnet putus saat kirim perintah: {exc}") from exc

    def close(self) -> None:
        try:
            self._sock.close()
        except OSError:
            pass


class JL04L3TelnetCollector:
    """Poll satu OLT JL04-L3 via Telnet. Sekali pakai per siklus."""

    protocol = PollingProtocol.TELNET

    def __init__(self, olt: OLT, *, connect_timeout: int = _CONNECT_TIMEOUT) -> None:
        self._host = olt.ip_address
        self._port = olt.telnet_port or 23
        # Telnet memakai kredensial yang sama dengan SSH.
        self._username = olt.ssh_username or ""
        self._password = decrypt(olt.ssh_password) or ""
        self._connect_timeout = connect_timeout
        self._name = olt.name

    async def collect(self) -> OLTSnapshot:
        if not self._username:
            raise CollectorError(f"{self._name}: Telnet username belum diset")
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(self._collect_blocking), timeout=_TOTAL_BUDGET
            )
        except asyncio.TimeoutError as exc:
            raise CollectorError(f"{self._name}: Telnet timeout (>{_TOTAL_BUDGET:.0f}s)") from exc
        except CollectorError:
            raise
        except Exception as exc:  # noqa: BLE001 — dinormalkan jadi CollectorError
            raise CollectorError(f"{self._name}: Telnet error tak terduga: {exc}") from exc

    def _collect_blocking(self) -> OLTSnapshot:
        try:
            sess = _TelnetSession(
                self._host, self._port, connect_timeout=self._connect_timeout
            )
        except (OSError, socket.timeout) as exc:
            raise CollectorError(f"{self._name}: Telnet connect gagal: {exc}") from exc
        try:
            # Banner + prompt "Login:" (JL04-L3). Kalau prompt langsung `>`
            # (sudah login), lewati login.
            banner = sess.expect([b"Login:", b">", b"#"], timeout=_BANNER_DEADLINE)
            if banner is not None and b"login:" in banner.lower():
                sess.send(self._username)
                pw_prompt = sess.expect([b"Password:"], timeout=_BANNER_DEADLINE)
                if pw_prompt is None or b"password:" not in pw_prompt.lower():
                    raise CollectorError(f"{self._name}: Telnet login ditolak (no password prompt)")
                sess.send(self._password)
                prompt = sess.expect([b">", b"#"], timeout=_BANNER_DEADLINE)
                if prompt is None:
                    raise CollectorError(f"{self._name}: Telnet login ditolak (no prompt)")
                if b"incorrect" in prompt.lower() or b"failed" in prompt.lower():
                    raise CollectorError(f"{self._name}: Telnet login ditolak")
            elif banner is None:
                raise CollectorError(f"{self._name}: Telnet tidak membalas banner")

            for cmd in k.CMD_DISABLE_PAGING:
                self._run(sess, cmd, wait=_SETUP_WAIT)

            snap = self._collect_jl04l3(sess)
            return snap
        finally:
            sess.close()

    def _collect_jl04l3(self, sess: _TelnetSession) -> OLTSnapshot:
        """Kumpulkan snapshot lewat dialek JL04-L3 (sama seperti SSH).

        Masuk privileged+config mode ("configure terminal"), baca tabel ONU
        (`show onu status all`) + diagnosa optik (`show onu opm-diag all`)
        + versi + nama pelanggan (`show onu auth-info all`, best-effort).
        `enable` di platform ini meminta password — jawab kalau diminta.
        Perintah `show` HANYA bekerja di config mode pada firmware mini
        (di enable mode: "% Unknown command").
        """
        for cmd in k.CMD_JL04L3_ENTER:
            out = self._run(sess, cmd, wait=_SETUP_WAIT)
            if "password:" in out.lower():
                sess.send(self._password)
                sess.read_idle(_BANNER_IDLE, deadline=_BANNER_DEADLINE)
        for cmd in k.CMD_DISABLE_PAGING:
            self._run(sess, cmd, wait=_SETUP_WAIT)

        snap = OLTSnapshot(protocol=self.protocol, reachable=True)
        version_raw = self._run(sess, k.CMD_JL04L3_VERSION)
        snap.firmware = parser.parse_jl04l3_firmware(version_raw) or parser.parse_firmware(version_raw)

        status_raw = self._run(sess, k.CMD_JL04L3_ONU_STATUS, idle=_TABLE_CMD_IDLE)
        onu_map = parser.parse_jl04l3_onu_status(status_raw)
        opm_raw = self._run(sess, k.CMD_JL04L3_ONU_OPM, idle=_TABLE_CMD_IDLE)
        opm_map = parser.parse_jl04l3_opm_diag(opm_raw)
        try:
            auth_raw = self._run(sess, k.CMD_JL04L3_ONU_AUTH_INFO, idle=_TABLE_CMD_IDLE)
            auth_map = parser.parse_jl04l3_onu_auth_info(auth_raw)
        except Exception:
            auth_map = {}
        for port, onus in onu_map.items():
            opm = opm_map.get(port, {})
            for onu_id, onu in onus.items():
                reading = opm.get(onu_id)
                if reading is not None:
                    if reading.rx is not None:
                        onu.rx_power = reading.rx
                    if reading.tx is not None:
                        onu.tx_power = reading.tx
                auth_name = auth_map.get(port, {}).get(onu_id)
                if auth_name:
                    onu.name = auth_name
            status = (
                PortStatus.ONLINE
                if any(o.status is DeviceStatus.ONLINE for o in onus.values())
                else PortStatus.OFFLINE
            )
            snap.pons.append(
                PONData(
                    slot=0,
                    port=port,
                    status=status,
                    onus=[onus[i] for i in sorted(onus)],
                )
            )

        logger.info(
            "Telnet poll %s (JL04-L3): %d PON, %d ONU",
            self._name,
            len(snap.pons),
            snap.onu_count,
        )
        return snap

    def _run(
        self,
        sess: _TelnetSession,
        command: str,
        *,
        wait: float = _MAX_CMD_WAIT,
        idle: float = _IDLE_TIMEOUT,
    ) -> str:
        sess.send(command)
        raw = sess.read_idle(idle, deadline=wait)
        return _clean_output(raw, command)


# --------------------------------------------------------------------------
# Helper modul (murni, tanpa I/O)
# --------------------------------------------------------------------------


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
    """Bersihkan output mentah: hapus ANSI, normalisasi newline, buang echo
    perintah di awal dan prompt di akhir, serta artefak pager."""
    text = _strip_ansi(raw).replace("\r\n", "\n").replace("\r", "\n").replace("\x08", "")
    text = _MORE_LINE_RE.sub("", text)
    lines = text.split("\n")

    cmd_norm = command.strip()
    cleaned: list[str] = []
    dropped_echo = False
    for line in lines:
        if not dropped_echo and (line.strip() == cmd_norm or line.rstrip().endswith(cmd_norm)):
            dropped_echo = True
            continue
        cleaned.append(line)

    while cleaned and (not cleaned[-1].strip() or _looks_like_prompt(cleaned[-1])):
        cleaned.pop()
    while cleaned and not cleaned[0].strip():
        cleaned.pop(0)
    return "\n".join(cleaned)


__all__ = ["JL04L3TelnetCollector"]
