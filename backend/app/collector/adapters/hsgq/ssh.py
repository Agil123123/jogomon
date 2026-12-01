"""Collector SSH HSGQ-E04MID (jalur utama, rich CLI).

Paramiko itu blocking, jadi seluruh sesi dijalankan di worker thread lewat
`asyncio.to_thread` dan dibungkus `asyncio.wait_for` sebagai batas waktu total.
CLI E04MID bersifat interaktif (bukan `exec_command` sekali jalan), jadi kita
buka shell, matikan paging, lalu kirim tiap perintah dan baca outputnya sampai
prompt muncul lagi / channel diam (idle). Output tiap perintah dipisah di sini
supaya `parser.py` cukup menangani satu perintah per fungsi.

Kalau prompt tak dikenal atau paging tak bisa dimatikan, pembacaan tetap
berakhir lewat idle-timeout, jadi output tetap terkumpul (mungkin dengan sisa
artefak `--More--` yang dibersihkan `_clean_output`).
"""

from __future__ import annotations

import asyncio
import logging
import re
import socket
import time

import paramiko

from app.collector.adapters.hsgq import e04mid as k
from app.collector.adapters.hsgq import parser
from app.collector.base import CollectorError, OLTSnapshot, ONUData, PONData
from app.models import OLT, DeviceStatus, PollingProtocol, PortStatus
from app.services.crypto import decrypt

logger = logging.getLogger(__name__)

# Batas waktu total satu sesi SSH (connect + semua perintah).
# 120 dtk sejak 1 Des 2026: Ngabean (JL04-L3) CPU/Dropbear-nya nge-freeze
# sebentar-sebentar; 60 dtk bikin ~18% poll timeout padahal perangkat hidup.
# Siklus tetap aman: worker timeout 240 dtk, backstop siklus 900 dtk, dan
# siklus berjalan sekuensial (tidak ada poll tumpang-tindih).
_TOTAL_BUDGET = 120.0
# Fast retry (1 Des 2026): kalau satu percobaan poll gagal (timeout / auth
# ditolak / connect gagal), coba sekali lagi dengan sesi SSH baru setelah jeda
# singkat. Percobaan ke-2 pakai budget lebih kecil supaya total terburuk tetap
# di bawah worker timeout scheduler (240 dtk): 120 + 5 + 60 = 185 dtk.
# Vonis 4,7 jam pasca-raise: 14× timeout >120s dalam 117 poll — freeze
# perangkat memang lebih panjang dari 120 dtk, jadi retry adalah penangkalnya
# (bukan naik budget lagi).
_RETRY_BUDGET = 60.0
_RETRY_DELAY = 5.0
_MAX_ATTEMPTS = 2
_CONNECT_TIMEOUT = 12
# Timeout socket channel — recv tidak menggantung selamanya.
_CHANNEL_TIMEOUT = 5.0
# Baca banner login setelah shell dibuka.
_BANNER_IDLE = 3.0
_BANNER_DEADLINE = 15.0
# Perintah setup (enable/paging) balasannya pendek.
_SETUP_WAIT = 4.0
# Diam selama _IDLE_TIMEOUT detik setelah byte terakhir = perintah selesai.
_IDLE_TIMEOUT = 1.5
# Idle lebih longgar untuk perintah EPON per-port: firmware EPON meng-echo
# perintah lebih dulu, lalu berpikir ~1.8s (port padat 60+ ONU) sebelum
# mengirim blok data. Dengan idle 1.5s pembacaan bisa putus di tengah jeda itu
# dan hanya menangkap baris echo. Beri margin supaya blok data sempat datang.
_EPON_CMD_IDLE = 3.0
# Batas keras per perintah (safety net kalau ada yang menggantung).
_MAX_CMD_WAIT = 25.0
_POLL_INTERVAL = 0.05
_RECV_BYTES = 65535

# --- Regex pembersih terminal ---
_ANSI_RE = re.compile(r"\x1b\[[0-9;?=]*[A-Za-z]|\x1b\][^\x07]*\x07|\x1b[()][AB012]")
# Deteksi prompt pager untuk dijawab spasi.
_MORE_RE = re.compile(r"--\s*more\s*--|<\s*more\s*>|press any key", re.IGNORECASE)
# Bentuk artefak pager yang harus dibuang dari output final.
_MORE_LINE_RE = re.compile(
    r"[ \t]*-{2,}\s*more\s*-{2,}[ \t]*|<\s*more\s*>|press any key[^\n]*", re.IGNORECASE
)
# Baris prompt: satu token diakhiri #, > atau $ (mis. "OLT#", "OLT(config)#").
_PROMPT_LINE_RE = re.compile(r"^[\w\s\-\.]+(?:\([^)]*\))?[#>$]$")

# Model JL04-L3 yang dikenal, dari "Olt Device Model:" di `show version`
# (config mode). .26 = V1601E04-DP, .18 = JL04-L3 (harfiah). V1600/V1601 =
# keluarga hardware platform JL04-L3. Dipakai identity probe — model di luar
# pola ini TIDAK dianggap JL04-L3 (fail-closed, jatuh ke rantai fallback).
_JL04L3_MODEL_RE = re.compile(r"^(?:JL04-L3|V160\d)", re.IGNORECASE)


class HSGQSshCollector:
    """Poll satu OLT via SSH. Sekali pakai per siklus (satu instance = satu OLT)."""

    protocol = PollingProtocol.SSH

    def __init__(self, olt: OLT, *, connect_timeout: int = _CONNECT_TIMEOUT) -> None:
        # Disimpan untuk fast retry: tiap percobaan pakai instance baru supaya
        # state _t0/_last_phase/_line_end tidak tercampur antar percobaan
        # (thread percobaan pertama yang kehabisan budget tetap jalan di
        # background sampai unwind).
        self._olt = olt
        self._host = olt.ip_address
        self._port = olt.ssh_port or 22
        self._username = olt.ssh_username or ""
        self._password = decrypt(olt.ssh_password) or ""
        self._connect_timeout = connect_timeout
        self._name = olt.name
        # Terminator baris perintah; LF untuk semua OLT normal, CRLF hanya
        # untuk firmware lama yang meminta login CLI (lihat _collect_blocking).
        self._line_end = "\n"
        # Phase logging: _t0 = awal poll (monotonic), _last_phase = fase
        # terakhir yang dimulai. Dipakai _phase() + handler timeout di
        # collect() supaya timeout berikutnya ketahuan macet di fase apa.
        self._t0: float | None = None
        self._last_phase = "init"

    async def collect(self) -> OLTSnapshot:
        if not self._username:
            raise CollectorError(f"{self._name}: SSH username belum diset")
        budgets = (_TOTAL_BUDGET,) + (_RETRY_BUDGET,) * (_MAX_ATTEMPTS - 1)
        first_error: CollectorError | None = None
        for attempt, budget in enumerate(budgets, start=1):
            try:
                return await self._collect_attempt(budget)
            except CollectorError as exc:
                if first_error is None:
                    first_error = exc
                if attempt < _MAX_ATTEMPTS:
                    logger.warning(
                        "SSH %s: percobaan %d gagal (%s), retry 1/1 dalam %.0fs",
                        self._name, attempt, exc, _RETRY_DELAY,
                    )
                    await asyncio.sleep(_RETRY_DELAY)
        # first_error tidak mungkin None di sini (loop selalu ≥1 percobaan).
        # Yang di-raise adalah error percobaan pertama (budget penuh): supaya
        # polling_logs tetap konsisten ("SSH timeout (>120s)") dan query
        # monitoring yang sudah ada tidak buta terhadap timeout pasca-retry.
        # Kegagalan retry-nya sendiri tercatat di jurnal (baris warning di atas).
        assert first_error is not None
        raise first_error

    async def _collect_attempt(self, budget: float) -> OLTSnapshot:
        """Satu percobaan poll dengan budget sendiri, sesi SSH baru.

        Instance baru per percobaan: _collect_blocking bermutasi (_t0,
        _last_phase, _line_end), dan thread percobaan pertama yang kehabisan
        budget tetap jalan di background sampai unwind — state-nya tidak boleh
        tercampur dengan percobaan ke-2."""
        worker = HSGQSshCollector(self._olt)
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(worker._collect_blocking), timeout=budget
            )
        except asyncio.TimeoutError as exc:
            logger.warning(
                "SSH phase %s: timeout, fase terakhir: %s [%.1fs]",
                worker._name, worker._last_phase, worker._elapsed(),
            )
            raise CollectorError(f"{worker._name}: SSH timeout (>{budget:.0f}s)") from exc
        except CollectorError:
            raise
        except Exception as exc:  # noqa: BLE001 — dinormalkan jadi CollectorError
            logger.warning(
                "SSH phase %s: error tak terduga (%s), fase terakhir: %s [%.1fs]",
                worker._name, type(exc).__name__, worker._last_phase, worker._elapsed(),
            )
            raise CollectorError(f"{worker._name}: SSH error tak terduga: {exc}") from exc

    # -- sesi (blocking, dijalankan di thread) -----------------------------

    def _elapsed(self) -> float:
        """Detik sejak awal poll (monotonic). 0.0 kalau poll belum mulai."""
        return time.monotonic() - self._t0 if self._t0 is not None else 0.0

    def _phase(self, stage: str) -> None:
        """Log satu baris fase (info) + catat sebagai fase terakhir.

        Dipakai supaya timeout berikutnya ketahuan macet di fase apa: jurnal
        menunjukkan baris fase terakhir yang dimulai tanpa baris selesai
        berikutnya. Tidak pernah raise (logging saja)."""
        self._last_phase = stage
        logger.info("SSH phase %s: %s [%.1fs]", self._name, stage, self._elapsed())

    def _collect_blocking(self) -> OLTSnapshot:
        self._t0 = time.monotonic()
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            self._phase("connect start")
            try:
                client.connect(
                    hostname=self._host,
                    port=self._port,
                    username=self._username,
                    password=self._password,
                    timeout=self._connect_timeout,
                    banner_timeout=self._connect_timeout,
                    auth_timeout=self._connect_timeout,
                    allow_agent=False,
                    look_for_keys=False,
                )
            except paramiko.AuthenticationException as exc:
                raise CollectorError(f"{self._name}: SSH auth ditolak") from exc
            except (paramiko.SSHException, OSError) as exc:
                raise CollectorError(f"{self._name}: SSH connect gagal: {exc}") from exc
            self._phase("connect ok")

            self._phase("banner start")
            chan = client.invoke_shell(width=512, height=2000)
            chan.settimeout(_CHANNEL_TIMEOUT)
            # Baca banner pasca-connect sampai muncul prompt login CLI
            # ("login:" / "username:") ATAU prompt shell — jangan hanya satu
            # _read, karena banner yang datang terpotong/lambat bisa membuat
            # "login:" terlewat dan sesi dikira sudah di prompt.
            banner = self._read_login_banner(chan)
            banner_low = banner.lower()
            if "login:" in banner_low:
                banner_kind = "login:"
            elif "username:" in banner_low:
                banner_kind = "username:"
            elif banner and _tail_is_prompt([banner]):
                banner_kind = "shell prompt"
            else:
                banner_kind = "kosong/timeout"
            prompt_line = ""
            for line in banner.replace("\r", "\n").split("\n"):
                if line.strip():
                    prompt_line = line.strip()
            detail = f"banner ok ({banner_kind}"
            if prompt_line:
                detail += f"; prompt: {prompt_line[:40]}"
            detail += ")"
            self._phase(detail)
            # Firmware lama (mis. HSGQ-E04R V3.2): SSHD menerima auth protokol
            # tapi shell masih meminta login CLI sendiri (username: -> password:),
            # dan baris perintahnya hanya disubmit oleh CR (\r), bukan LF.
            # Kalau prompt username: muncul, jawab login-nya dan pakai CRLF
            # untuk semua perintah di sesi ini. OLT lain tidak pernah
            # menampilkan prompt itu, jadi jalur ini tidak mengubah perilaku
            # mereka.
            if "username:" in banner.lower():
                self._phase("cli login (username:) start")
                self._line_end = "\r\n"
                try:
                    chan.sendall(self._username + self._line_end)
                except OSError as exc:
                    raise CollectorError(f"{self._name}: koneksi SSH putus saat login CLI") from exc
                pw_prompt = self._read(chan, _BANNER_IDLE, deadline=_BANNER_DEADLINE)
                if "password:" in pw_prompt.lower():
                    try:
                        chan.sendall(self._password + self._line_end)
                    except OSError as exc:
                        raise CollectorError(f"{self._name}: koneksi SSH putus saat login CLI") from exc
                    self._read(chan, _BANNER_IDLE, deadline=_BANNER_DEADLINE)
                self._phase("cli login ok")
            elif "login:" in banner.lower():
                self._phase("cli login (login:) start")
                # JL04-L3: prompt "Login:" (bukan "username:") dan baris perintah
                # HANYA disubmit CR (\r) — "\r\n" mengirim LF sebagai Enter
                # kosong dan menggagalkan login. Set CR-only untuk sesi ini.
                self._line_end = "\r"
                try:
                    chan.sendall(self._username + self._line_end)
                except OSError as exc:
                    raise CollectorError(f"{self._name}: koneksi SSH putus saat login CLI") from exc
                pw_prompt = self._read(chan, _BANNER_IDLE, deadline=_BANNER_DEADLINE)
                if "password:" in pw_prompt.lower():
                    try:
                        chan.sendall(self._password + self._line_end)
                    except OSError as exc:
                        raise CollectorError(f"{self._name}: koneksi SSH putus saat login CLI") from exc
                    self._read(chan, _BANNER_IDLE, deadline=_BANNER_DEADLINE)
                self._phase("cli login ok")

            self._phase("setup start")
            for cmd in k.CMD_DISABLE_PAGING:
                self._run(chan, cmd, wait=_SETUP_WAIT)
            self._phase("setup ok")

            # JL04-L3 terdeteksi dari banner ("Login:"): langsung ke dialeknya.
            # Perintah GPON/EPON ditolak device ini tapi kadang lambat dijawab,
            # dan totalnya bisa melewati budget 60 dtk -> poll timeout + status
            # flapping (terjadi di Ngabean .26). HSGQ biasa tidak punya "Login:"
            # di banner, jadi jalur mereka tidak berubah.
            if "login:" in banner.lower():
                self._phase("collect JL04-L3 start")
                snap = self._collect_jl04l3(chan)
            elif self._probe_is_jl04l3(chan):
                # Identity probe: perangkat sudah di shell prompt tanpa
                # "Login:" tapi terkonfirmasi JL04-L3 (Ngabean .26 tidak
                # pernah menampilkan "Login:", jadi fast-path di atas tidak
                # pernah terpicu untuknya). Langsung ke dialeknya tanpa
                # membuang budget di GPON/EPON dulu. Sesi sudah di config
                # mode (probe yang masuk), jadi lewati ENTER.
                self._phase("collect JL04-L3 start")
                snap = self._collect_jl04l3(chan, already_entered=True)
            else:
                self._phase("collect GPON start")
                outputs = {cmd: self._run(chan, cmd) for cmd in k.COLLECT_COMMANDS}
                snap = self._build_snapshot(outputs)

                # G02ID terdeteksi dini dari firmware: perintah GPON/EPON/JL04-L3
                # semua ditolak device ini, jadi langsung ke dialeknya (hemat
                # waktu — tanpa ini tiap poll membakar 3 jalur fallback dulu).
                if snap.onu_count == 0 and snap.firmware and "G02ID" in snap.firmware.upper():
                    self._phase("collect G02ID start")
                    g02id = self._collect_g02id(chan)
                    if g02id.onu_count:
                        snap = g02id

                # Fallback dialek EPON: firmware EPON menolak perintah `show` global
                # GPON, jadi jalur di atas tidak menemukan ONU (kadang malah memicu
                # PON hantu dari teks error). Pemicunya jumlah ONU, bukan sekadar
                # ada/tidaknya PON.
                if snap.onu_count == 0:
                    self._phase("collect EPON start")
                    epon = self._collect_epon(chan)
                    if epon.onu_count:
                        snap = epon
                if snap.onu_count == 0:
                    self._phase("collect JL04-L3 start")
                    jl04l3 = self._collect_jl04l3(chan)
                    if jl04l3.onu_count:
                        snap = jl04l3
                if snap.onu_count == 0:
                    self._phase("collect G02ID start")
                    g02id = self._collect_g02id(chan)
                    if g02id.onu_count:
                        snap = g02id

            try:
                chan.close()
            except Exception:  # noqa: BLE001
                pass
            return snap
        finally:
            client.close()

    def _collect_epon(self, chan: paramiko.Channel) -> OLTSnapshot:
        """Kumpulkan snapshot lewat dialek EPON HSGQ.

        Masuk privileged+config mode, baca ringkasan port (`show pon-info`),
        lalu untuk tiap port aktif ambil daftar ONU + diagnosa optik.
        """
        for cmd in k.CMD_EPON_ENTER:
            self._run(chan, cmd, wait=_SETUP_WAIT)
        for cmd in k.CMD_DISABLE_PAGING:
            self._run(chan, cmd, wait=_SETUP_WAIT)

        pon_info_raw = self._run(chan, k.CMD_EPON_PON_INFO)
        pon_states = parser.parse_epon_pon_info(pon_info_raw)

        snap = OLTSnapshot(protocol=self.protocol, reachable=True)
        version_raw = self._run(chan, k.CMD_EPON_VERSION)
        snap.firmware = parser.parse_firmware(version_raw)
        snap.uptime = parser.parse_uptime_seconds(version_raw)
        cpu, mem = parser.parse_cpu_memory(
            "\n".join(
                (
                    self._run(chan, k.CMD_EPON_CPU),
                    self._run(chan, k.CMD_EPON_MEMORY),
                    version_raw,
                )
            )
        )
        snap.cpu_usage = cpu
        snap.memory_usage = mem

        # Port yang perlu di-scan: yang muncul di ringkasan; kalau ringkasan
        # kosong, coba seluruh rentang port EPON.
        ports = sorted(pon_states) or list(range(1, k.EPON_PON_PORT_MAX + 1))
        for port in ports:
            onu_raw = self._run(chan, k.cmd_epon_onu_info(port), idle=_EPON_CMD_IDLE)
            onus = parser.parse_epon_onu_info(port, onu_raw)
            if not onus and port not in pon_states:
                continue
            optical_raw = self._run(chan, k.cmd_epon_optical(port), idle=_EPON_CMD_IDLE)
            optical = parser.parse_epon_optical(port, optical_raw)
            for onu_id, reading in optical.items():
                onu = onus.get(onu_id)
                if onu is None:
                    onu = ONUData(onu_id=onu_id, status=DeviceStatus.UNKNOWN)
                    onus[onu_id] = onu
                if reading.rx is not None:
                    onu.rx_power = reading.rx
                if reading.tx is not None:
                    onu.tx_power = reading.tx

            status = pon_states.get(port)
            if status is None:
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

        # Alasan disconnect (dying gasp vs laser out) hanya ada di
        # `show alarm-history` (mode configure, sudah aktif di sini).
        # Ambil hanya kalau ada ONU offline; gagalnya perintah ini tidak
        # boleh menggagalkan snapshot.
        # LOS dinilai untuk semua ONU yang tidak ONLINE (offline + unknown),
        # jadi alasannya juga dipasang untuk keduanya.
        if any(o.status is not DeviceStatus.ONLINE for p in snap.pons for o in p.onus):
            try:
                history_raw = self._run(chan, k.CMD_ALARM_HISTORY, idle=_EPON_CMD_IDLE)
                reasons = parser.parse_alarm_history(history_raw)
                by_key = {(p.port, o.onu_id): o for p in snap.pons for o in p.onus}
                for key, reason in reasons.items():
                    onu = by_key.get(key)
                    if onu is not None and onu.status is not DeviceStatus.ONLINE:
                        onu.deregister_reason = reason
            except Exception as exc:  # noqa: BLE001
                logger.warning("Gagal baca alarm-history %s: %s", self._name, exc)

        logger.info(
            "SSH poll %s (EPON): %d PON, %d ONU [%.1fs]",
            self._name,
            len(snap.pons),
            snap.onu_count,
            self._elapsed(),
        )
        return snap

    def _collect_jl04l3(self, chan: paramiko.Channel, *, already_entered: bool = False) -> OLTSnapshot:
        """Kumpulkan snapshot lewat dialek JL04-L3 (platform EPON lama).

        Masuk privileged+config mode ("configure terminal", bukan "configure"),
        baca tabel ONU (`show onu status all`) + diagnosa optik
        (`show onu opm-diag all`) + versi. `enable` di platform ini meminta
        password — jawab kalau diminta (di EPON HSGQ enable tanpa password).
        Uptime tidak tersedia di `show version` JL04-L3 (kolom waktunya adalah
        waktu build firmware, bukan uptime) jadi dibiarkan None.
        `already_entered=True` (dari identity probe): sesi sudah di config
        mode, lewati CMD_JL04L3_ENTER.
        """
        if not already_entered:
            for cmd in k.CMD_JL04L3_ENTER:
                out = self._run(chan, cmd, wait=_SETUP_WAIT)
                if "password:" in out.lower():
                    try:
                        chan.sendall(self._password + self._line_end)
                    except OSError as exc:
                        raise CollectorError(f"{self._name}: koneksi SSH putus saat enable") from exc
                    self._read(chan, _BANNER_IDLE, deadline=_BANNER_DEADLINE)
        for cmd in k.CMD_DISABLE_PAGING:
            self._run(chan, cmd, wait=_SETUP_WAIT)

        snap = OLTSnapshot(protocol=self.protocol, reachable=True)
        version_raw = self._run(chan, k.CMD_JL04L3_VERSION)
        snap.firmware = parser.parse_jl04l3_firmware(version_raw) or parser.parse_firmware(version_raw)

        status_raw = self._run(chan, k.CMD_JL04L3_ONU_STATUS, idle=_EPON_CMD_IDLE)
        onu_map = parser.parse_jl04l3_onu_status(status_raw)
        opm_raw = self._run(chan, k.CMD_JL04L3_ONU_OPM, idle=_EPON_CMD_IDLE)
        opm_map = parser.parse_jl04l3_opm_diag(opm_raw)
        # Nama pelanggan hidup di `show onu auth-info all` (kolom Description,
        # di-set lewat `onu <id> description <nama>`). Tanpa ini JOGO-MON
        # menampilkan N/A untuk semua ONU JL04-L3 meski nama sudah di-set.
        # Best-effort: kalau perintah ini gagal/kosong, nama tetap None.
        try:
            auth_raw = self._run(chan, k.CMD_JL04L3_ONU_AUTH_INFO, idle=_EPON_CMD_IDLE)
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
            "SSH poll %s (JL04-L3): %d PON, %d ONU [%.1fs]",
            self._name,
            len(snap.pons),
            snap.onu_count,
            self._elapsed(),
        )
        return snap

    def _collect_g02id(self, chan: paramiko.Channel) -> OLTSnapshot:
        """Kumpulkan snapshot lewat dialek G02ID (HSGQ G02ID GPON, CLI Huawei).

        `show version` di enable mode (firmware), lalu masuk configure dan
        untuk tiap port GPON masuk subtree `interface gpon <port>`:
        `show ont-info all` (status + serial + nama) + `show ont-optical all`
        (Tx/Rx/OLT-Rx). Port yang tidak ada ditolak "Unknown command" saat
        masuk subtree — dilewati. Port kosong (0 ONT) tetap dibuat PONData
        OFFLINE 0 ONU supaya dashboard menampilkan portnya.
        Jarak (distance) tidak ada di tabel ringkas; per-ONT `show ont-info
        <id>` terlalu lambat untuk siklus poll, jadi dibiarkan None.
        """
        # `end` dulu: kalau jalur fallback sebelumnya meninggalkan sesi di
        # mode configure, `enable`+`configure` dari sana bisa gagal.
        self._run(chan, "end", wait=_SETUP_WAIT)
        snap = OLTSnapshot(protocol=self.protocol, reachable=True)
        version_raw = self._run(chan, k.CMD_G02ID_VERSION)
        snap.firmware = parser.parse_firmware(version_raw)
        snap.uptime = parser.parse_uptime_seconds(version_raw)

        for cmd in k.CMD_G02ID_ENTER:
            self._run(chan, cmd, wait=_SETUP_WAIT)
        for cmd in k.CMD_DISABLE_PAGING:
            self._run(chan, cmd, wait=_SETUP_WAIT)

        for port in range(1, k.G02ID_PON_PORT_MAX + 1):
            enter_raw = self._run(chan, k.cmd_g02id_interface(port), wait=_SETUP_WAIT)
            low = enter_raw.lower()
            if "unknown command" in low or "invalid" in low:
                continue
            ont_raw = self._run(chan, k.CMD_G02ID_ONT_INFO, idle=_EPON_CMD_IDLE)
            onus = parser.parse_g02id_ont_info(port, ont_raw)
            opt_raw = self._run(chan, k.CMD_G02ID_ONT_OPTICAL, idle=_EPON_CMD_IDLE)
            optical = parser.parse_g02id_ont_optical(port, opt_raw)
            for onu_id, reading in optical.items():
                onu = onus.get(onu_id)
                if onu is None:
                    onu = ONUData(onu_id=onu_id, status=DeviceStatus.UNKNOWN)
                    onus[onu_id] = onu
                if reading.rx is not None:
                    onu.rx_power = reading.rx
                if reading.tx is not None:
                    onu.tx_power = reading.tx
                if reading.olt_rx is not None:
                    onu.olt_rx_power = reading.olt_rx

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
            self._run(chan, "exit", wait=_SETUP_WAIT)

        logger.info(
            "SSH poll %s (G02ID): %d PON, %d ONU [%.1fs]",
            self._name,
            len(snap.pons),
            snap.onu_count,
            self._elapsed(),
        )
        return snap

    def _run(
        self,
        chan: paramiko.Channel,
        command: str,
        *,
        wait: float = _MAX_CMD_WAIT,
        idle: float = _IDLE_TIMEOUT,
    ) -> str:
        try:
            chan.sendall(command + self._line_end)
        except OSError as exc:
            raise CollectorError(f"{self._name}: koneksi SSH putus saat kirim perintah") from exc
        raw = self._read(chan, idle, deadline=wait)
        return _clean_output(raw, command)

    def _read(self, chan: paramiko.Channel, idle: float, *, deadline: float) -> str:
        """Baca channel sampai (a) prompt muncul di ekor, (b) diam ≥ `idle`,
        atau (c) `deadline` terlewat. Menjawab `--More--` dengan spasi."""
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

    def _read_login_banner(self, chan: paramiko.Channel) -> str:
        """Baca banner pasca-connect sampai muncul prompt login CLI ("login:" /
        "username:") ATAU prompt shell (baris berakhir #, > atau $), atau
        sampai deadline _BANNER_DEADLINE. Mengembalikan seluruh teks banner
        yang terkumpul. Satu _read saja bisa mengembalikan banner terpotong
        (idle 3 dtk sebelum perangkat selesai mengirim), sehingga "login:"
        terlewat dan sesi dikira sudah di prompt — loop ini menunggu sampai
        salah satu dari keduanya benar-benar muncul. Di kasus umum (banner
        utuh) perilakunya identik dengan satu _read."""
        start = time.monotonic()
        parts: list[str] = []
        while True:
            remaining = _BANNER_DEADLINE - (time.monotonic() - start)
            if remaining <= 0:
                break
            chunk = self._read(chan, _BANNER_IDLE, deadline=remaining)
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

    def _probe_is_jl04l3(self, chan: paramiko.Channel) -> bool:
        """Probe identitas JL04-L3 (best-effort, tidak pernah raise).

        Dipakai saat banner TIDAK berisi "login:" (perangkat langsung di shell
        prompt). Ngabean .26 tidak pernah menampilkan "Login:", jadi fast-path
        JL04-L3 di _collect_blocking tidak pernah terpicu untuknya dan
        kolektor membuang budget 60 dtk di dialek GPON/EPON yang salah dulu.
        Mengembalikan True hanya jika perangkat TERKONFIRMASI JL04-L3 dan sesi
        sudah berada di config mode — pemanggil HARUS memanggil
        `_collect_jl04l3(already_entered=True)`. Mengembalikan False jika bukan
        JL04-L3 atau probe gagal/tidak meyakinkan; pemanggil jatuh ke rantai
        fallback yang sudah ada (perilaku lama, aman).
        """
        self._phase("probe start")
        try:
            # Langkah 1: `show version` di prompt saat ini. HSGQ menjawabnya
            # di sini (firmware "HSGQ-..."); JL04-L3 menjawab
            # "% Unknown command." (hanya bisa di config mode). Kalau dapat
            # firmware HSGQ, langsung bukan JL04-L3 — tanpa masuk config mode.
            ver = self._run(chan, k.CMD_JL04L3_VERSION, wait=_SETUP_WAIT)
            fw = parser.parse_firmware(ver)
            if fw and fw.upper().startswith("HSGQ"):
                logger.info(
                    "Identity probe %s: bukan JL04-L3 (firmware %s) [%.1fs]",
                    self._name, fw, self._elapsed(),
                )
                return False
            # Langkah 2: konfirmasi di config mode. `enable` bisa meminta
            # password (JL04-L3) atau tidak (HSGQ); jawab kalau diminta.
            for cmd in k.CMD_JL04L3_ENTER:
                out = self._run(chan, cmd, wait=_SETUP_WAIT)
                if "password:" in out.lower():
                    try:
                        chan.sendall(self._password + self._line_end)
                    except OSError:
                        return False
                    self._read(chan, _BANNER_IDLE, deadline=_BANNER_DEADLINE)
            ver2 = self._run(chan, k.CMD_JL04L3_VERSION, wait=_SETUP_WAIT)
            model = _jl04l3_model(ver2)
            if model and _JL04L3_MODEL_RE.match(model):
                logger.info(
                    "Identity probe %s: JL04-L3 terdeteksi (model %s) [%.1fs]",
                    self._name, model, self._elapsed(),
                )
                return True
            # Bukan JL04-L3: keluar dari config mode sebelum fallback, supaya
            # rantai GPON/EPON jalan dari prompt seperti biasa.
            try:
                self._run(chan, "end", wait=_SETUP_WAIT)
            except Exception:
                pass
            logger.info(
                "Identity probe %s: bukan JL04-L3 [%.1fs]",
                self._name, self._elapsed(),
            )
            return False
        except Exception as exc:  # noqa: BLE001 — probe best-effort
            logger.warning(
                "Identity probe gagal %s: %s [%.1fs]",
                self._name, exc, self._elapsed(),
            )
            return False

    # -- perakitan snapshot ------------------------------------------------

    def _build_snapshot(self, out: dict[str, str]) -> OLTSnapshot:
        snap = OLTSnapshot(protocol=self.protocol, reachable=True)

        sys_text = "\n".join(
            (out.get(k.CMD_SYSTEM_INFO, ""), out.get(k.CMD_VERSION, ""))
        )
        snap.firmware = parser.parse_firmware(sys_text)
        snap.uptime = parser.parse_uptime_seconds(sys_text)

        cpu, mem = parser.parse_cpu_memory(
            "\n".join(
                (
                    out.get(k.CMD_CPU, ""),
                    out.get(k.CMD_MEMORY, ""),
                    out.get(k.CMD_SYSTEM_INFO, ""),
                )
            )
        )
        snap.cpu_usage = cpu
        snap.memory_usage = mem

        pon_states = parser.parse_pon_state(out.get(k.CMD_PON_STATE, ""))
        onu_map = parser.parse_onu_info(out.get(k.CMD_ONU_INFO, ""))
        optical = parser.parse_onu_optical(out.get(k.CMD_ONU_OPTICAL, ""))
        parser.merge_onu_optical(onu_map, optical)
        snap.pons = parser.assemble_pons(pon_states, onu_map)
        snap.uplinks = parser.parse_uplink(out.get(k.CMD_UPLINK, ""))

        logger.info(
            "SSH poll %s: %d PON, %d ONU, %d uplink [%.1fs]",
            self._name,
            len(snap.pons),
            snap.onu_count,
            len(snap.uplinks),
            self._elapsed(),
        )
        return snap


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


def _jl04l3_model(text: str) -> str | None:
    """Model dari `show version` JL04-L3 ("Olt Device Model: <model>").
    HSGQ/G02ID tidak memakai nama field ini, jadi None = bukan JL04-L3."""
    m = re.search(r"Olt Device Model:\s*(\S+)", text, re.IGNORECASE)
    return m.group(1).strip() if m else None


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


__all__ = ["HSGQSshCollector"]
