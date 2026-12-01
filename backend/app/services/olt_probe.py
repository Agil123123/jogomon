"""Read-only OLT identification probe (wizard "Tambah OLT").

Menjawab "perangkat apa ini, dan apakah bisa dipantau?" SEBELUM OLT
didaftarkan — tanpa mengubah konfigurasi perangkat apa pun dan tanpa
menyimpan apa pun ke database.

Hanya perintah baca yang dipakai:
- SSH/Telnet: `show version` (+ `show system-info` best-effort).
- Web: login C-Data + baca `sys_version_info` / `sys_dev_info`; login HIOSO
  (Basic Auth + `system.asp`); kalau bukan keduanya, hanya GET `/` untuk
  melihat apakah ada server web + petunjuk vendor dari judul/header
  (termasuk framework VSOL `/action/*.html` + mainPage.js + misc.js).
  Port 443 -> https (konteks SSL unverified, perangkat self-signed).
- SNMP: GET sysDescr / sysName / sysObjectID (read-only).

Kredensial hanya dipakai di memori selama probe dan tidak pernah di-log
(endpoint juga tidak me-log body request).

Semua probe blocking (paramiko / socket / urllib) dijalankan di thread
oleh endpoint, dengan batas waktu keras 15 detik. SNMP memakai HLAPI
async pysnmp secara langsung.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import re
import socket
import ssl
import time
import urllib.error
import urllib.request

import paramiko

from app.collector.adapters.hsgq import parser
from app.collector.adapters.hsgq.telnet import _TelnetSession
from app.collector.base import CollectorError as _CollectorError

logger = logging.getLogger(__name__)

# Batas waktu keras satu probe (connect + login + 1-2 perintah baca).
PROBE_TIMEOUT = 15.0
_CONNECT_TIMEOUT = 8
_CHANNEL_TIMEOUT = 5.0
_BANNER_IDLE = 2.0
_BANNER_DEADLINE = 8.0
_CMD_DEADLINE = 8.0
_HTTP_TIMEOUT = 8

# Konteks SSL unverified untuk probe web HTTPS (perangkat self-signed,
# mis. VSOL Ngabean .26 di 443). Diabaikan untuk URL http; dipakai oleh
# probe_web + _http_json/_http_text_basic supaya self-signed tidak gagal.
_UNVERIFIED_CTX = ssl._create_unverified_context()

_ANSI_RE = re.compile(r"\x1b\[[0-9;?=]*[A-Za-z]|\x1b\][^\x07]*\x07|\x1b[()][AB012]")
_MORE_RE = re.compile(r"--\s*more\s*--|<\s*more\s*>|press any key", re.IGNORECASE)
_PROMPT_LINE_RE = re.compile(r"^[\w\s\-\.]+(?:\([^)]*\))?[#>$]$")

# Protokol yang didukung endpoint test-connection.
PROTOCOLS = ("ssh", "telnet", "web", "snmp")


# --------------------------------------------------------------------------
# Deteksi vendor (murni, tanpa I/O — bisa diuji unit)
# --------------------------------------------------------------------------


def detect_vendor(text: str) -> tuple[str, str | None, bool]:
    """Tebak vendor dari banner/teks versi.

    Mengembalikan (vendor_hint, model_hint, collector_supported).
    `collector_supported` True hanya untuk vendor yang sudah punya kolektor
    (HSGQ semua dialek + C-Data + HIOSO + VSOL). Vendor lain terdeteksi
    tapi belum bisa dipantau — UI wizard menampilkan itu sebagai peringatan,
    bukan gagal diam-diam.

    Urutan penting: pola spesifik dulu (G02ID/JL04-L3) sebelum pola umum
    (HSGQ). "JL04-L3" adalah platform/dialek CLI yang dipakai VSOL
    (V1600D-MINI, V1601E04-DP, firmware JL04-L3 V2.03.xR) — jadi JL04-L3
    mengembalikan VSOL, bukan HSGQ (terkonfirmasi live di .42/.18/.26,
    1 Des 2026). "V1600" polos TIDAK dipakai sebagai match vendor karena
    kode itu juga dipakai hardware JL04-L3 lain. Framework web VSOL
    (judul "OLT Web Management Interface" + mainPage.js + misc.js) dicek
    SEBELUM "C-DATA" — kata "C-DATA" muncul juga di footer halaman login
    VSOL ("C-DATA TECHNOLOGY CO., LTD."), jadi kalau tidak, halaman VSOL
    salah terdeteksi sebagai C-Data.
    """
    t = (text or "").upper()
    if "G02ID" in t:
        return ("HSGQ-G02ID", "G02ID", True)
    # VSOL: framework web /action/*.html — stub login berjudul
    # "OLT Web Management Interface" + mainPage.js + misc.js. Dicek SEBELUM
    # "C-DATA" (footer halaman VSOL mengandung "C-DATA TECHNOLOGY CO., LTD.").
    if "OLT WEB MANAGEMENT INTERFACE" in t and "MAINPAGE.JS" in t and "MISC.JS" in t:
        return ("VSOL", None, True)
    # VSOL EPON (platform/dialek JL04-L3). Hardware V1600D-MINI,
    # V1601E04-DP, dan firmware JL04-L3 V2.03.xR SEMUANYA VSOL — "JL04-L3"
    # adalah nama platform/dialek CLI-nya, bukan vendor. Jangan match
    # "V1600D" polos — kodenya juga dipakai hardware JL04-L3 lain.
    if "JL04" in t or "V1601E04" in t or "V1600D-MINI" in t:
        if "V1600D-MINI" in t:
            return ("VSOL", "V1600D-MINI", True)
        if "V1601E04" in t:
            return ("VSOL", "V1601E04-DP", True)
        return ("VSOL", "JL04-L3", True)
    # VSOL GPON (seri V1600G) — tidak bertabrakan dengan JL04-L3.
    if "V1600G" in t:
        return ("VSOL", "V1600G", True)
    if "XE04ID" in t:
        return ("HSGQ-XE04ID", "XE04ID", True)
    if "E04R" in t:
        return ("HSGQ-E04R", "E04R", True)
    if "E04ID" in t or "E04MID" in t or "HSGQ" in t:
        return ("HSGQ-E04MID", "E04MID", True)
    if "C-DATA" in t or "CDATA" in t or "FD1604" in t:
        return ("C-Data-FD1604S", "FD1604S", True)
    # HIOSO HA7304/HA7302/HA7301/HA7104 (EPON, web ASP + Basic Auth).
    for _model in ("HA7304", "HA7302", "HA7301", "HA7104"):
        if _model in t:
            return ("HIOSO", _model, True)
    if "HIOSO" in t:
        return ("HIOSO", None, True)
    if "HUAWEI" in t or "MA5600" in t or "MA5800" in t or "SMARTAX" in t or "QUIDWAY" in t or "VRP" in t:
        return ("Huawei", None, False)
    if "ZTE" in t or "ZXAN" in t:
        return ("ZTE", None, False)
    if "FIBERHOME" in t or "AN5516" in t:
        return ("FiberHome", None, False)
    if "VSOL" in t:
        return ("VSOL", None, True)
    return ("Tidak dikenal", None, False)


# --------------------------------------------------------------------------
# SSH probe (blocking — jalankan di thread)
# --------------------------------------------------------------------------


def _strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text)


def _ssh_read(chan: paramiko.Channel, idle: float, *, deadline: float) -> str:
    """Baca channel sampai prompt di ekor, diam >= `idle`, atau deadline."""
    chunks: list[str] = []
    start = last = time.monotonic()
    while True:
        now = time.monotonic()
        if now - start > deadline:
            break
        if chan.recv_ready():
            try:
                data = chan.recv(65535)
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
            tail = _strip_ansi("".join(chunks))[-160:]
            last_line = tail.replace("\r", "\n").rstrip("\n").split("\n")[-1].strip()
            if _PROMPT_LINE_RE.match(last_line):
                time.sleep(0.05)
                if not chan.recv_ready():
                    break
            continue
        if chunks and (now - last) >= idle:
            break
        if chan.closed:
            break
        time.sleep(0.05)
    return "".join(chunks)


def _ssh_run(chan: paramiko.Channel, command: str, line_end: str) -> str:
    try:
        chan.sendall(command + line_end)
    except OSError as exc:
        raise ProbeError(f"koneksi SSH putus saat kirim perintah: {exc}") from exc
    raw = _ssh_read(chan, 1.5, deadline=_CMD_DEADLINE)
    text = _strip_ansi(raw).replace("\r\n", "\n").replace("\r", "\n")
    lines = [ln for ln in text.split("\n") if ln.strip() != command.strip()]
    while lines and _PROMPT_LINE_RE.match(lines[-1].strip()):
        lines.pop()
    return "\n".join(lines).strip()


class ProbeError(Exception):
    """Kegagalan probe yang pesannya aman ditampilkan ke pengguna."""


def probe_ssh(host: str, port: int, username: str, password: str) -> dict:
    """Identifikasi via SSH: login + `show version` (read-only)."""
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        try:
            client.connect(
                hostname=host,
                port=port,
                username=username,
                password=password,
                timeout=_CONNECT_TIMEOUT,
                banner_timeout=_CONNECT_TIMEOUT,
                auth_timeout=_CONNECT_TIMEOUT,
                allow_agent=False,
                look_for_keys=False,
            )
        except paramiko.AuthenticationException as exc:
            raise ProbeError("username/password SSH ditolak perangkat") from exc
        except (paramiko.SSHException, OSError) as exc:
            raise ProbeError(f"tidak bisa terhubung SSH ke {host}:{port} ({exc})") from exc

        chan = client.invoke_shell(width=512, height=2000)
        chan.settimeout(_CHANNEL_TIMEOUT)
        banner = _ssh_read(chan, _BANNER_IDLE, deadline=_BANNER_DEADLINE)
        line_end = "\n"
        # Firmware lama: SSHD menerima auth tapi shell masih meminta login
        # CLI sendiri (username: -> password:, baris disubmit CRLF).
        # JL04-L3: prompt "Login:", baris HANYA disubmit CR.
        low = banner.lower()
        if "username:" in low:
            line_end = "\r\n"
            chan.sendall(username + line_end)
            pw_prompt = _ssh_read(chan, _BANNER_IDLE, deadline=_BANNER_DEADLINE)
            if "password:" in pw_prompt.lower():
                chan.sendall(password + line_end)
                _ssh_read(chan, _BANNER_IDLE, deadline=_BANNER_DEADLINE)
        elif "login:" in low:
            line_end = "\r"
            chan.sendall(username + line_end)
            pw_prompt = _ssh_read(chan, _BANNER_IDLE, deadline=_BANNER_DEADLINE)
            if "password:" in pw_prompt.lower():
                chan.sendall(password + line_end)
                _ssh_read(chan, _BANNER_IDLE, deadline=_BANNER_DEADLINE)

        version_raw = _ssh_run(chan, "show version", line_end)
        # Best-effort: info sistem untuk petunjuk model tambahan.
        try:
            sys_raw = _ssh_run(chan, "show system-info", line_end)
        except ProbeError:
            sys_raw = ""
        text = "\n".join((banner, version_raw, sys_raw))
        firmware = parser.parse_jl04l3_firmware(text) or parser.parse_firmware(text)
        vendor, model, supported = detect_vendor(text)
        return {
            "reachable": True,
            "protocol": "ssh",
            "vendor_hint": vendor,
            "firmware": firmware,
            "model": model,
            "collector_supported": supported,
            "error": None,
            "_debug_text": text[:2000],
        }
    finally:
        client.close()


# --------------------------------------------------------------------------
# Telnet probe (blocking — jalankan di thread)
# --------------------------------------------------------------------------


def probe_telnet(host: str, port: int, username: str, password: str) -> dict:
    """Identifikasi via Telnet: login + `show version` (read-only)."""
    try:
        sess = _TelnetSession(host, port, connect_timeout=_CONNECT_TIMEOUT)
    except (OSError, socket.timeout) as exc:
        raise ProbeError(f"tidak bisa terhubung Telnet ke {host}:{port} ({exc})") from exc
    try:
        banner = sess.expect([b"Login:", b">", b"#"], timeout=_BANNER_DEADLINE)
        if banner is None:
            raise ProbeError("perangkat tidak membalas banner Telnet")
        if b"login:" in banner.lower():
            sess.send(username)
            pw_prompt = sess.expect([b"Password:"], timeout=_BANNER_DEADLINE)
            if pw_prompt is None or b"password:" not in pw_prompt.lower():
                raise ProbeError("login Telnet ditolak (tidak ada prompt password)")
            sess.send(password)
            prompt = sess.expect([b">", b"#"], timeout=_BANNER_DEADLINE)
            if prompt is None:
                raise ProbeError("username/password Telnet ditolak perangkat")
            if b"incorrect" in prompt.lower() or b"failed" in prompt.lower():
                raise ProbeError("username/password Telnet ditolak perangkat")

        # Perintah `show` HANYA bekerja di config mode pada JL04-L3
        # (firmware V1600D-MINI); di user/enable mode dijawab
        # "% Unknown command" — pola yang sama dipakai kolektor Telnet
        # (CMD_JL04L3_ENTER). Di EPON, "configure terminal" mungkin
        # ditolak tapi `show version` tetap jalan di enable mode.
        for cmd in ("enable", "configure terminal"):
            sess.send(cmd)
            out = sess.read_idle(1.0, deadline=_CMD_DEADLINE)
            if "password:" in out.lower():
                sess.send(password)
                sess.read_idle(1.0, deadline=_CMD_DEADLINE)

        sess.send("show version")
        version_raw = sess.read_idle(1.5, deadline=_CMD_DEADLINE)
        text = _strip_ansi(version_raw).replace("\r\n", "\n").replace("\r", "\n")
        firmware = parser.parse_jl04l3_firmware(text) or parser.parse_firmware(text)
        vendor, model, supported = detect_vendor(text)
        return {
            "reachable": True,
            "protocol": "telnet",
            "vendor_hint": vendor,
            "firmware": firmware,
            "model": model,
            "collector_supported": supported,
            "error": None,
            "_debug_text": text[:2000],
        }
    except _CollectorError as exc:
        raise ProbeError(str(exc)) from exc
    finally:
        sess.close()


# --------------------------------------------------------------------------
# Web probe (blocking — jalankan di thread)
# --------------------------------------------------------------------------


def _http_json(url: str, *, method: str = "GET", body: dict | None = None,
               headers: dict | None = None) -> dict | None:
    """GET/POST JSON; kembalikan dict hasil parse, atau None kalau bukan JSON."""
    data = json.dumps(body).encode() if method == "POST" else None
    req = urllib.request.Request(
        url, data=data, method=method,
        headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0",
                 **(headers or {})},
    )
    try:
        with urllib.request.urlopen(req, timeout=_HTTP_TIMEOUT, context=_UNVERIFIED_CTX) as resp:
            raw = resp.read().decode("utf-8", "replace")
            try:
                parsed = json.loads(raw)
                return parsed if isinstance(parsed, dict) else None
            except json.JSONDecodeError:
                return None
    except urllib.error.HTTPError as exc:
        try:
            parsed = json.loads(exc.read().decode("utf-8", "replace"))
            return parsed if isinstance(parsed, dict) else None
        except Exception:
            return None


def _http_text_basic(url: str, username: str, password: str) -> tuple[int | None, str]:
    """GET teks dengan HTTP Basic Auth; kembalikan (status, body).

    Status None kalau host tak terjangkau sama sekali. HTTPError (401/404/
    dsb.) tetap mengembalikan status + body-nya supaya pemanggil bisa
    membedakan "kredensial ditolak" dari "halaman tidak ada".
    """
    auth = "Basic " + base64.b64encode(
        ("%s:%s" % (username, password)).encode()
    ).decode()
    req = urllib.request.Request(
        url, headers={"Authorization": auth, "User-Agent": "Mozilla/5.0"}
    )
    try:
        with urllib.request.urlopen(req, timeout=_HTTP_TIMEOUT, context=_UNVERIFIED_CTX) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read().decode("utf-8", "replace")
        except Exception:
            body = ""
        return exc.code, body
    except (OSError, TimeoutError):
        return None, ""


def probe_web(host: str, port: int, username: str, password: str) -> dict:
    """Identifikasi via Web: coba login C-Data; coba login HIOSO (Basic Auth
    + `system.asp`); kalau bukan keduanya, laporkan server web yang
    merespons + petunjuk vendor dari judul/header (termasuk VSOL).

    Port 443 -> https (perangkat HTTPS-only, mis. VSOL Ngabean .26);
    selain itu http. Konteks SSL unverified (self-signed).
    """
    scheme = "https" if port == 443 else "http"
    base = "%s://%s:%d" % (scheme, host, port)
    # 1) Apakah ada server HTTP sama sekali?
    try:
        req = urllib.request.Request(base + "/", headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=_HTTP_TIMEOUT, context=_UNVERIFIED_CTX) as resp:
            page = resp.read().decode("utf-8", "replace")
            server_hdr = resp.headers.get("Server", "")
    except urllib.error.HTTPError as exc:
        # HTTP error (404/401/dsb.) tetap berarti server web hidup.
        page = ""
        try:
            page = exc.read().decode("utf-8", "replace")
        except Exception:
            pass
        server_hdr = exc.headers.get("Server", "") if exc.headers else ""
    except (OSError, TimeoutError) as exc:
        raise ProbeError(f"tidak bisa terhubung Web ke {host}:{port} ({exc})") from exc

    # 2) Coba login C-Data (API cgi-bin/h.cgi).
    login = _http_json(
        base + "/cgi-bin/h.cgi?module=sys_login", method="POST",
        body={"Usrname": username,
              "Password": hashlib.md5(password.encode()).hexdigest()},
    )
    if isinstance(login, dict) and login.get("code") == 0:
        token = (login.get("data") or {}).get("token")
        firmware = None
        model = None
        if token:
            ver = _http_json(
                base + "/cgi-bin/h.cgi?module=sys_version_info",
                headers={"token": token},
            )
            if isinstance(ver, dict) and ver.get("code") == 0:
                firmware = (ver.get("data") or {}).get("Firmware")
            dev = _http_json(
                base + "/cgi-bin/h.cgi?module=sys_dev_info",
                headers={"token": token},
            )
            if isinstance(dev, dict) and dev.get("code") == 0:
                data = dev.get("data") or {}
                model = data.get("Model") or data.get("SysName")
        vendor, _m, supported = detect_vendor(
            "C-Data FD1604S " + (firmware or "") + " " + (model or "")
        )
        return {
            "reachable": True,
            "protocol": "web",
            "vendor_hint": vendor,
            "firmware": firmware,
            "model": model,
            "collector_supported": supported,
            "error": None,
            "_debug_text": "",
        }
    if isinstance(login, dict) and login.get("code") == 13:
        raise ProbeError("username/password Web ditolak perangkat (C-Data)")

    # 2b) Coba login HIOSO: Basic Auth + GET /system.asp, parse sysInfo.
    # /system.asp yang dilindungi Basic Auth adalah ciri khas HIOSO
    # (GoAhead-Webs, realm "Epon-System"); perangkat lain mengembalikan
    # 404 di sini dan jatuh ke deteksi judul di bawah.
    status, sys_page = _http_text_basic(base + "/system.asp", username, password)
    if status == 401:
        raise ProbeError("username/password Web ditolak perangkat (HIOSO)")
    if status == 200 and "sysInfo" in sys_page:
        m = re.search(
            r"var\s+sysInfo\s*=\s*new\s+Array\((.*?)\);", sys_page, re.DOTALL
        )
        fields = re.findall(r'"((?:[^"\\]|\\.)*)"', m.group(1)) if m else []
        if len(fields) >= 14:
            model = fields[3] or None
            firmware = fields[4] or None
            revision = fields[5] or ""
            fw = " ".join(p for p in (model, firmware) if p)
            if revision:
                fw = "%s (%s)" % (fw, revision) if fw else revision
            vendor, _m, supported = detect_vendor(
                "HIOSO " + (model or "") + " " + (firmware or "")
            )
            return {
                "reachable": True,
                "protocol": "web",
                "vendor_hint": vendor,
                "firmware": fw or None,
                "model": model,
                "collector_supported": supported,
                "error": None,
                "_debug_text": "",
            }

    # 3) Server web merespons tapi bukan API C-Data/HIOSO — deteksi dari judul.
    title = ""
    m = re.search(r"<title[^>]*>(.*?)</title>", page or "", re.IGNORECASE | re.DOTALL)
    if m:
        title = re.sub(r"\s+", " ", m.group(1)).strip()[:120]
    # Potongan halaman yang cukup besar supaya marker framework web (mis.
    # mainPage.js/misc.js di <head> VSOL) ikut terbaca oleh detect_vendor
    # — 500 byte sering berhenti di tengah <head>.
    vendor, model, supported = detect_vendor(" ".join((title, server_hdr, page[:2000] if page else "")))
    return {
        "reachable": True,
        "protocol": "web",
        "vendor_hint": vendor,
        "firmware": None,
        "model": model,
        "collector_supported": supported,
        "error": "API web perangkat tidak dikenali (bukan C-Data) — vendor terdeteksi dari halaman login" if vendor == "Tidak dikenal" else None,
        "_debug_text": title,
    }


# --------------------------------------------------------------------------
# SNMP probe (async — pakai HLAPI pysnmp langsung)
# --------------------------------------------------------------------------

_SYS_DESCR = "1.3.6.1.2.1.1.1.0"
_SYS_OBJECT_ID = "1.3.6.1.2.1.1.2.0"
_SYS_NAME = "1.3.6.1.2.1.1.5.0"


async def probe_snmp(host: str, port: int, community: str) -> dict:
    """Identifikasi via SNMP: GET sysDescr/sysName/sysObjectID (read-only)."""
    try:  # pysnmp 6.x (pinned 6.2.6)
        from pysnmp.hlapi.asyncio import (
            CommunityData,
            ContextData,
            ObjectIdentity,
            ObjectType,
            SnmpEngine,
            UdpTransportTarget,
            getCmd,
        )
    except ImportError:  # pragma: no cover — jaring pengaman pysnmp 7.x
        from pysnmp.hlapi.v3arch.asyncio import (  # type: ignore[no-redef]
            CommunityData,
            ContextData,
            ObjectIdentity,
            ObjectType,
            SnmpEngine,
            UdpTransportTarget,
            get_cmd as getCmd,
        )

    # Dua gaya konstruksi UdpTransportTarget di pysnmp 6.x: async `.create`
    # (rilis baru) vs konstruktor sync (6.2.6 yang terpasang di sini —
    # `.create` TIDAK ada, AttributeError). Coba keduanya.
    try:
        target = await UdpTransportTarget.create((host, port), timeout=8, retries=1)
    except (TypeError, AttributeError):
        target = UdpTransportTarget((host, port), timeout=8, retries=1)
    try:
        err_ind, err_status, _idx, var_binds = await asyncio.wait_for(
            getCmd(
                SnmpEngine(),
                CommunityData(community, mpModel=1),
                target,
                ContextData(),
                ObjectType(ObjectIdentity(_SYS_DESCR)),
                ObjectType(ObjectIdentity(_SYS_NAME)),
                ObjectType(ObjectIdentity(_SYS_OBJECT_ID)),
            ),
            timeout=12,
        )
    except (asyncio.TimeoutError, OSError) as exc:
        raise ProbeError(
            f"SNMP tidak merespons di {host}:{port} — periksa IP/port/community "
            f"(atau SNMP dimatikan di perangkat) ({exc})"
        ) from exc
    if err_ind:
        raise ProbeError(f"SNMP tidak merespons di {host}:{port} ({err_ind})")
    if err_status:
        raise ProbeError(f"SNMP menolak permintaan ({err_status.prettyPrint()})")
    values = {str(vb[0]): str(vb[1]) for vb in var_binds}
    descr = values.get(_SYS_DESCR, "")
    sys_name = values.get(_SYS_NAME, "") or None
    vendor, model, supported = detect_vendor(" ".join((descr, sys_name or "")))
    return {
        "reachable": True,
        "protocol": "snmp",
        "vendor_hint": vendor,
        "firmware": descr[:80] if descr else None,
        "model": model or sys_name,
        "collector_supported": supported,
        "error": None,
        "_debug_text": descr[:500],
    }


# --------------------------------------------------------------------------
# Dispatcher
# --------------------------------------------------------------------------


async def run_probe(protocol: str, host: str, port: int, username: str, password: str) -> dict:
    """Jalankan probe sesuai protokol; selalu kembalikan dict hasil standar
    (tidak pernah raise ke pemanggil — error dilaporkan di field `error`)."""
    try:
        if protocol == "ssh":
            result = await asyncio.wait_for(
                asyncio.to_thread(probe_ssh, host, port, username, password),
                timeout=PROBE_TIMEOUT,
            )
        elif protocol == "telnet":
            result = await asyncio.wait_for(
                asyncio.to_thread(probe_telnet, host, port, username, password),
                timeout=PROBE_TIMEOUT,
            )
        elif protocol == "web":
            result = await asyncio.wait_for(
                asyncio.to_thread(probe_web, host, port, username, password),
                timeout=PROBE_TIMEOUT,
            )
        elif protocol == "snmp":
            result = await probe_snmp(host, port, password)
        else:
            return {
                "reachable": False,
                "protocol": protocol,
                "vendor_hint": None,
                "firmware": None,
                "model": None,
                "collector_supported": False,
                "error": f"protokol tidak dikenal: {protocol}",
            }
        return result
    except asyncio.TimeoutError:
        return {
            "reachable": False,
            "protocol": protocol,
            "vendor_hint": None,
            "firmware": None,
            "model": None,
            "collector_supported": False,
            "error": f"timeout ({PROBE_TIMEOUT:.0f} detik) — perangkat tidak merespons",
        }
    except ProbeError as exc:
        return {
            "reachable": False,
            "protocol": protocol,
            "vendor_hint": None,
            "firmware": None,
            "model": None,
            "collector_supported": False,
            "error": str(exc),
        }
    except Exception as exc:  # noqa: BLE001 — jangan bocorkan traceback ke UI
        logger.exception("Probe %s %s:%s gagal tak terduga", protocol, host, port)
        return {
            "reachable": False,
            "protocol": protocol,
            "vendor_hint": None,
            "firmware": None,
            "model": None,
            "collector_supported": False,
            "error": f"probe gagal: {exc}",
        }


__all__ = ["PROBE_TIMEOUT", "PROTOCOLS", "ProbeError", "detect_vendor", "run_probe"]
