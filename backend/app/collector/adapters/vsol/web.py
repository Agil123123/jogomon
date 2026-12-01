"""Collector Web VSOL (V1600D-MINI / V1601E04-DP / JL04-L3 V2.03.xR dkk.).

Dipakai kalau OLT adalah VSOL (EPON, platform/dialek JL04-L3) — web UI-nya
framework `/action/*.html` (form pages, tabel HTML server-rendered), BUKAN
GoAhead `.asp` + JS array seperti HIOSO. Handler HIOSO TIDAK bisa dipakai
ulang di sini (auth + framework + format halaman semuanya beda — lihat
`~/workspace/vsol-research-report.md`).

API (direverse dari halaman `.html`, 1 Des 2026 — lihat
`~/workspace/vsol-datapage-probe.md` + `~/workspace/wanglu-vsol-datapages/`):
- LOGIN DULU (wajib). Data pages butuh sesi login — GET tanpa login
  mengembalikan stub redirect 1311 byte (`window.top.location.href=
  "login.html"`). Login: POST /action/main.html {user, pass, who=100}
  memakai kredensial admin perangkat (kolom ssh_username/ssh_password di
  DB — sama seperti Telnet/SSH). Login TIDAK men-set cookie apa pun
  (Set-Cookie: None, cookie jar kosong); sesi di-key oleh IP sumber
  (server-side). Temuan "tanpa autentikasi" di probe 1 Des 2026 SALAH:
  tes sleep 360 dtk itu jalan saat sesi dari login probe sebelumnya masih
  hidup (lifetime sesi server-side >> 360 dtk) — bukan karena halaman
  tidak butuh auth. Bukti: GET segar tanpa login (1 Des ~16:45) = stub
  login; setelah login POST, GET/POST mengembalikan data lengkap (sama
  persis panjangnya dengan fixture probe). Kolektor login sekali di awal
  tiap poll, dan re-login otomatis sekali kalau ada respons yang ternyata
  stub (sesi kedaluwarsa di tengah poll). Login ini autentikasi saja,
  bukan tulis konfigurasi. (Catatan keamanan: sesi IP-keyed tanpa token
  berarti auth-nya lebih lemah dari yang terlihat — mitigasi tetap
  `login-access-list`.)
- GET /action/systeminfo.html -> tabel HTML: System Name, Serial Number,
  Hardware Version, Firmware Version, MAC Address, Software Created Time,
  Device Model, System Time (JAM PERANGKAT SALAH — 1970/2011, jangan
  dipercaya), Running Time ("0 Days 3 Hours 57 Minutes 42 Seconds"),
  CPU Usage ("9%"), Memory Usage ("44%").
- POST /action/onustatusinfo.html {select:255, who:100, SessionKey:<fresh>}
  -> tabel HTML 11 kolom: ONU ID `EPON0/<pon>:<onu>` (GPON: `GPON0/...`),
  Status (Online/Offline), MAC Address (registrasi), Description (nama
  pelanggan, underscore, tanpa spasi), Distance (meter, LANGSUNG — bukan
  turunan RTT; rasio Distance/RTT bervariasi 1,21-1,49), RTT (TQ),
  Last Register/Deregister Time/Reason (N/A bahkan untuk ONU offline —
  jam perangkat salah, jangan dipercaya), Alive Time, Upgrade.
  GET saja hanya mengembalikan PON1; POST select=255 mengembalikan SEMUA ONU.
- POST /action/onuopmdiag.html {select:255, who:100, SessionKey:<fresh>}
  -> tabel HTML 9 kolom (hanya ONU online): ONU ID, MAC, Description,
  Distance (m), Temperature (C), Supply Voltage (V), TX Bias Current (mA),
  TX Power (dBm), RX Power (dBm). RX di sini adalah `rx_power` ONU.
- GET /action/macinfo.html -> tabel MAC global, 4 kolom: VLAN ID, MAC
  Address, Type, Port ID (GE1/PON1/PON2, tanpa kolom ONU ID). Baris PON
  adalah WAN MAC ONU online. Reg-MAC+5 == WAN MAC (tervalidasi 5/5 di .42).
- GET /action/onumacinfo.html?gponid=<pon>&gonuid=<onu> -> WAN MAC
  langsung per ONU (1 baris: ONU ID, VLAN ID, MAC Address, Type).
- SessionKey: 5 huruf kecil, di-inject per render halaman oleh inline
  script (`SessionKey.value = 'xxxxx'`). POST harus membawa nilai fresh
  yang di-harvest dari GET halaman yang sama sebelumnya.
- `who` adalah diskriminator aksi (login 100, select/search 100, rename 0,
  save 2, factory 1 = BAHAYA). Kolektor ini TIDAK PERNAH mengirim `who`
  selain 100, dan TIDAK PERNAH POST ke halaman tulis.

HANYA baca. Selain POST login (`/action/main.html`, autentikasi saja)
dan dua POST baca (`select=255`, OPM All), jangan POST ke `onuBasic.html`
(rename), `configfile.html` (save/factory), `onuauthinfo.html?who=3/4/5`
(Unauth/Deregister/Reset — GET yang mengubah state), `reboot.html`,
`upgrade.html`, `tracert.html` (RCE), `usrcfg.conf`, atau tombol
"cleand"/"clearCounters" di halaman manapun. Rename/save adalah langkah
terpisah (butuh tes live + persetujuan user) — bukan bagian kolektor ini.

HTTPS: .26 (Ngabean, V1601E04-DP) web UI-nya HTTPS-only di 443 dengan
self-signed cert — kolektor memakai SSL context unverified. Skema
ditentukan dari `web_port`: 443 -> https, selain itu http.

Catatan koeksistensi (Telnet/SSH): ketiga perangkat VSOL (.42 Telnet,
.18/.26 SSH, dialek JL04-L3) SUDAH dipolling dengan sukses oleh kolektor
Telnet/SSH — kolektor itu mengembalikan status/nama/distance/RX/TX yang
sama dengan yang dibaca web di sini. Jadi web di scheduler adalah
FALLBACK (jalan hanya kalau Telnet/SSH gagal — aturan break scheduler
yang sudah ada menjamin itu), BUKAN pengganti dan BUKAN enricher: nilai
unik web (WAN MAC) tidak punya kolom di `ONUData`/DB, jadi ia dipakai
oleh poller auto-naming nanti (lihat `fetch_wan_macs()`), bukan oleh
siklus polling utama.
"""

from __future__ import annotations

import asyncio
import logging
import re
import ssl
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser

from app.collector.base import CollectorError, OLTSnapshot, ONUData, PONData
from app.models import OLT, DeviceStatus, PollingProtocol, PortStatus
from app.services.crypto import decrypt

logger = logging.getLogger(__name__)

_TOTAL_BUDGET = 60.0
_HTTP_TIMEOUT = 10

_SESSION_KEY_RE = re.compile(r"SessionKey\.value\s*=\s*'([a-z]+)'")
_ONU_ID_RE = re.compile(r"(?:EPON|GPON)(\d+)/(\d+):(\d+)")
_MAC_RE = re.compile(r"^([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$")

# Marker stub redirect login: GET/POST tanpa sesi mengembalikan halaman
# ~1311 byte berisi `<script>window.top.location.href="login.html";</script>`.
# Dipakai untuk mendeteksi sesi kedaluwarsa (re-login sekali, lalu retry).
_LOGIN_STUB_MARKER = "window.top.location.href"

# Unit durasi "0 Days 3 Hours 57 Minutes 42 Seconds" -> detik.
_DURATION_UNITS = (
    (r"(\d+)\s*(?:days?|d)\b", 86400),
    (r"(\d+)\s*(?:hours?|hrs?|h)\b", 3600),
    (r"(\d+)\s*(?:minutes?|mins?|m)\b", 60),
    (r"(\d+)\s*(?:seconds?|secs?|s)\b", 1),
)


class _TableParser(HTMLParser):
    """Ekstrak semua <table> sebagai daftar baris (daftar string sel).

    Menangkap `<input value>` sebagai teks sel (dipakai System Name di
    systeminfo.html). `convert_charrefs=True` mengubah entitas HTML
    (mis. `&#37;` -> `%`). Tabel bersarang diabaikan isinya (depth > 1)
    supaya tabel ikon port di systeminfo.html tidak mengotori hasil.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: list[list[list[str]]] = []
        self._depth = 0
        self._table: list[list[str]] | None = None
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "table":
            self._depth += 1
            if self._depth == 1:
                self._table = []
        elif tag == "tr":
            if self._depth == 1:
                self._row = []
        elif tag in ("td", "th"):
            if self._depth == 1:
                self._cell = []
        elif tag == "input":
            if self._depth == 1 and self._cell is not None:
                for k, v in attrs:
                    if k == "value" and v:
                        self._cell.append(v)

    def handle_endtag(self, tag: str) -> None:
        if tag == "table":
            if self._depth == 1 and self._table is not None:
                self.tables.append(self._table)
                self._table = None
            self._depth = max(0, self._depth - 1)
        elif tag == "tr":
            if self._depth == 1 and self._row is not None and self._table is not None:
                self._table.append(self._row)
                self._row = None
        elif tag in ("td", "th"):
            if self._depth == 1 and self._cell is not None and self._row is not None:
                self._row.append("".join(self._cell).strip())
                self._cell = None

    def handle_data(self, data: str) -> None:
        if self._depth == 1 and self._cell is not None:
            self._cell.append(data)


def _parse_tables(page: str) -> list[list[list[str]]]:
    """Semua tabel di halaman -> daftar tabel (daftar baris, daftar sel)."""
    parser = _TableParser()
    parser.feed(page)
    parser.close()
    return parser.tables


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def _find_table(page: str, markers: list[str]) -> list[list[str]] | None:
    """Tabel pertama yang baris header-nya mengandung semua marker.

    Marker dicocokkan sebagai substring pada teks sel header yang
    dinormalisasi (mis. "distance" cocok dengan "Distance(m)").
    """
    for table in _parse_tables(page):
        if not table:
            continue
        header = [_norm(c) for c in table[0]]
        if all(any(m in cell for cell in header) for m in markers):
            return table
    return None


class VsolWebCollector:
    """Poll satu OLT VSOL via HTTP(S), login dulu. Sekali pakai per siklus.

    Login POST /action/main.html {user, pass, who=100} memakai kredensial
    admin perangkat (ssh_username/ssh_password di DB — sama seperti
    Telnet/SSH). Sesi di-key oleh IP sumber (tidak ada cookie); kolektor
    login sekali di awal tiap poll dan re-login otomatis sekali kalau ada
    respons yang ternyata stub login (sesi kedaluwarsa di tengah poll).
    """

    protocol = PollingProtocol.WEB

    def __init__(self, olt: OLT) -> None:
        self._host = olt.ip_address
        self._port = olt.web_port or 80
        # 443 -> https (Ngabean .26, self-signed cert); selain itu http.
        self._scheme = "https" if self._port == 443 else "http"
        self._name = olt.name
        self._base = "%s://%s:%d/action" % (self._scheme, self._host, self._port)
        # Login web memakai kredensial admin yang sama dengan Telnet/SSH.
        # Tanpa kredensial, kolektor tidak bisa jalan (data pages butuh sesi).
        if not olt.ssh_username or not olt.ssh_password:
            raise CollectorError(
                f"{self._name}: Web VSOL butuh ssh_username/ssh_password "
                "(login admin perangkat)"
            )
        self._username = olt.ssh_username
        # Dekrip in-memory saja; tidak pernah dicetak/disimpan.
        self._password = decrypt(olt.ssh_password)
        if not self._password:
            raise CollectorError(f"{self._name}: ssh_password kosong/tidak bisa didekrip")
        # Self-signed cert: konteks SSL unverified. OpenerDirector.open()
        # TIDAK menerima kwarg context — konteks dipasang lewat
        # HTTPSHandler (hanya berpengaruh untuk URL https).
        ctx = ssl._create_unverified_context()
        self._opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=ctx)
        )

    async def collect(self) -> OLTSnapshot:
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(self._collect_blocking), timeout=_TOTAL_BUDGET
            )
        except asyncio.TimeoutError as exc:
            raise CollectorError(f"{self._name}: Web timeout (>{_TOTAL_BUDGET:.0f}s)") from exc
        except CollectorError:
            raise
        except Exception as exc:  # noqa: BLE001 — dinormalkan jadi CollectorError
            raise CollectorError(f"{self._name}: Web error tak terduga: {exc}") from exc

    # -- HTTP plumbing (blocking, dijalankan via to_thread) --
    @staticmethod
    def _is_login_stub(page: str) -> bool:
        """True kalau respons adalah stub redirect login (sesi tidak ada /
        kedaluwarsa): halaman pendek (< 2000 byte) berisi frame-breaker
        `window.top.location.href="login.html"`. Heuristik yang sama dipakai
        probe (1 Des 2026)."""
        return bool(page) and len(page) < 2000 and _LOGIN_STUB_MARKER in page

    def _login(self) -> None:
        """POST login ke /action/main.html {user, pass, who=100}.

        Mengembalikan halaman menu (~29 KB) kalau sukses; TIDAK men-set
        cookie (sesi di-key oleh IP sumber). Gagal kalau respons ternyata
        stub login / terlalu pendek (kredensial salah atau perangkat
        menolak) — raise CollectorError, jangan lanjut ke data pages.
        """
        fields = {"user": self._username, "pass": self._password, "who": "100"}
        req = urllib.request.Request(
            self._base + "/main.html",
            data=urllib.parse.urlencode(fields).encode(),
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "User-Agent": "JOGO-MON/1.0",
                "Referer": self._base.replace("/action", "") + "/login.html",
            },
            method="POST",
        )
        try:
            with self._opener.open(req, timeout=_HTTP_TIMEOUT) as resp:
                body = resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            raise CollectorError(
                f"{self._name}: Web login HTTP {exc.code}"
            ) from exc
        except Exception as exc:
            raise CollectorError(f"{self._name}: Web login gagal: {exc}") from exc
        if self._is_login_stub(body) or len(body) < 10000:
            raise CollectorError(
                f"{self._name}: Web login gagal (respons bukan halaman menu, "
                f"len={len(body)})"
            )
        logger.debug("Web login %s (VSOL) OK (%d byte)", self._name, len(body))

    def _raw_request(self, path: str, data: bytes | None = None) -> str:
        """Satu HTTP call mentah (GET kalau data=None, POST kalau ada data).

        TIDAK memeriksa stub login — itu urusan _request(). Dipakai juga
        oleh _login() supaya tidak ada rekursi re-login.
        """
        req = urllib.request.Request(
            self._base + path,
            data=data,
            headers={"User-Agent": "JOGO-MON/1.0"},
        )
        try:
            with self._opener.open(req, timeout=_HTTP_TIMEOUT) as resp:
                return resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            raise CollectorError(
                f"{self._name}: Web HTTP {exc.code} {path}"
            ) from exc
        except Exception as exc:
            raise CollectorError(f"{self._name}: Web {path} gagal: {exc}") from exc

    def _request(self, path: str, data: bytes | None = None) -> str:
        """GET (data=None) atau POST (data=urlencoded) satu halaman .html.

        Kalau respons ternyata stub login (sesi kedaluwarsa di tengah poll),
        re-login sekali lalu retry request yang sama. Kalau setelah re-login
        masih stub, raise CollectorError (jangan loop).
        """
        body = self._raw_request(path, data)
        if self._is_login_stub(body):
            logger.warning(
                "Web poll %s (VSOL): %s mengembalikan stub login — re-login",
                self._name, path,
            )
            self._login()
            body = self._raw_request(path, data)
            if self._is_login_stub(body):
                raise CollectorError(
                    f"{self._name}: Web {path} masih stub login setelah re-login"
                )
        return body

    def _get(self, path: str) -> str:
        return self._request(path)

    def _post_select_all(self, path: str) -> str:
        """POST select=255 (All) ke halaman daftar.

        SessionKey di-harvest dari GET halaman yang sama sebelumnya (nilai
        fresh per render). Kalau harvest gagal, POST tetap dicoba tanpa
        SessionKey — pemanggil memvalidasi hasil (tabel harus ketemu).
        """
        key = self._session_key(self._get(path)) or ""
        fields = {"select": "255", "who": "100", "SessionKey": key}
        return self._request(path, data=urllib.parse.urlencode(fields).encode())

    def _collect_blocking(self) -> OLTSnapshot:
        snap = OLTSnapshot(protocol=self.protocol, reachable=True)

        # Login dulu — data pages butuh sesi (IP-keyed). Tanpa ini, semua
        # GET/POST mengembalikan stub redirect login.
        self._login()

        # Identitas perangkat (best-effort: GET gagal = perangkat tidak
        # terjangkau -> raise; parse gagal = warning, ONU tetap dicoba).
        try:
            info = self._parse_systeminfo(self._get("/systeminfo.html"))
            snap.firmware = info.get("firmware") or None
            snap.uptime = info.get("uptime")
            snap.cpu_usage = info.get("cpu")
            snap.memory_usage = info.get("memory")
        except CollectorError:
            raise
        except Exception as exc:  # noqa: BLE001 — identitas gagal, ONU tetap dicoba
            logger.warning("Web poll %s (VSOL): systeminfo.html gagal diparse: %s", self._name, exc)

        # Daftar ONU — POST select=255 mengembalikan SEMUA ONU satu halaman.
        rows = self._parse_onu_status(self._post_select_all("/onustatusinfo.html"))
        by_pon: dict[tuple[int, int], list[ONUData]] = {}
        for row in rows:
            onu = self._row_to_onu(row)
            if onu is None:
                continue
            by_pon.setdefault((row["slot"], row["port"]), []).append(onu)

        # Optik (best-effort: halaman hanya berisi ONU online; gagal =
        # RX/TX None, status/nama/distance tetap ada).
        try:
            opm = self._parse_opm(self._post_select_all("/onuopmdiag.html"))
            for (slot, port), onus in by_pon.items():
                for onu in onus:
                    reading = opm.get((slot, port, onu.onu_id))
                    if reading is not None:
                        if reading.get("rx") is not None:
                            onu.rx_power = reading["rx"]
                        if reading.get("tx") is not None:
                            onu.tx_power = reading["tx"]
        except CollectorError as exc:
            logger.warning("Web poll %s (VSOL): onuopmdiag.html gagal: %s", self._name, exc)
        except Exception as exc:  # noqa: BLE001 — optik gagal, ONU tetap dicoba
            logger.warning("Web poll %s (VSOL): onuopmdiag.html gagal diparse: %s", self._name, exc)

        for (slot, port) in sorted(by_pon):
            onus_sorted = sorted(by_pon[(slot, port)], key=lambda x: x.onu_id)
            status = (
                PortStatus.ONLINE
                if any(o.status is DeviceStatus.ONLINE for o in onus_sorted)
                else PortStatus.OFFLINE
            )
            snap.pons.append(PONData(slot=slot, port=port, status=status, onus=onus_sorted))

        logger.info(
            "Web poll %s (VSOL): %d PON, %d ONU",
            self._name,
            len(snap.pons),
            snap.onu_count,
        )
        return snap

    # -- WAN MAC (helper read-only untuk poller auto-naming; BUKAN collect) --
    def fetch_wan_macs(
        self, onus: list[tuple[int, int, int]]
    ) -> dict[tuple[int, int, int], str]:
        """WAN MAC per ONU (langsung, tanpa inferensi).

        Satu GET `onumacinfo.html?gponid=<port>&gonuid=<onu>` per ONU.
        Dipakai poller auto-naming nanti (WAN MAC tidak punya kolom di
        `ONUData`/DB, jadi `collect()` tidak memanggil ini). ONU yang
        GET-nya gagal dilewati (dicatat), bukan menggagalkan semuanya.
        """
        out: dict[tuple[int, int, int], str] = {}
        for (slot, port, onu_id) in onus:
            try:
                page = self._get(
                    "/onumacinfo.html?gponid=%d&gonuid=%d" % (port, onu_id)
                )
                mac = self._parse_onu_mac(page)
            except CollectorError as exc:
                logger.warning(
                    "VSOL %s: onumacinfo PON %d ONU %d gagal: %s",
                    self._name, port, onu_id, exc,
                )
                continue
            if mac:
                out[(slot, port, onu_id)] = mac
        return out

    def fetch_mac_table(self) -> list[dict]:
        """Tabel MAC global (`macinfo.html`): [{vlan, mac, type, port}].

        Format kolom Port BERVARIASI menurut firmware (terbukti live):
        - .42 (V1600D-MINI): "PON1"/"PON2" (tanpa nomor ONU) + "GE1".
          VLAN 0. Tiap ONU online punya tepat 1 baris PON (WAN MAC-nya).
        - .18/.26 (JL04-L3 V2.03 / V1601E04-DP): "EPON0/<pon>:<onu>"
          (ID ONU LANGSUNG — pemetaan MAC->ONU tanpa fetch per-ONU) +
          "GE5"/"GE0/8" (uplink) + "CPU" (OLT sendiri). VLAN 1. Tiap ONU
          punya 1-3 baris (WAN + perangkat LAN di belakangnya) — jadi
          tabel ini BUKAN pengganti `fetch_wan_macs()` (yang mengembalikan
          tepat 1 WAN MAC per ONU); tabel ini hanya cross-check / shortcut
          kalau pemanggil tahu cara memilih baris WAN-nya.
        MAC OLT sendiri (dari systeminfo) harus di-exclude oleh pemanggil.
        """
        return self._parse_mac_table(self._get("/macinfo.html"))

    # -- Parsing (murni, tanpa I/O) --
    @staticmethod
    def _session_key(page: str) -> str | None:
        """`SessionKey.value = 'xxxxx'` di inline script bawah halaman."""
        m = _SESSION_KEY_RE.search(page or "")
        return m.group(1) if m else None

    @staticmethod
    def _parse_systeminfo(page: str) -> dict:
        """Tabel label->nilai di systeminfo.html.

        Mengembalikan {firmware ("Model Version"), uptime (detik dari
        Running Time — jam perangkat SALAH jadi System Time diabaikan),
        cpu, memory, model, serial, mac, system_name}. Key yang tidak
        ketemu tidak ada di dict (pemanggil memakai .get()).
        """
        labels: dict[str, str] = {}
        for table in _parse_tables(page):
            for row in table:
                # Baris label/nilai berpasangan: (label, nilai, label, nilai).
                for i in (0, 2):
                    if i + 1 < len(row) and row[i].strip():
                        labels[row[i].strip()] = row[i + 1].strip()
        out: dict = {}
        model = labels.get("Device Model") or ""
        version = labels.get("Firmware Version") or ""
        fw = " ".join(p for p in (model, version) if p)
        if fw:
            out["firmware"] = fw
        if model:
            out["model"] = model
        if labels.get("Serial Number"):
            out["serial"] = labels["Serial Number"]
        if labels.get("MAC Address"):
            out["mac"] = labels["MAC Address"]
        if labels.get("System Name"):
            out["system_name"] = labels["System Name"]
        uptime = _parse_duration(labels.get("Running Time"))
        if uptime is not None:
            out["uptime"] = uptime
        cpu = _fnum((labels.get("CPU Usage") or "").replace("%", ""))
        if cpu is not None:
            out["cpu"] = cpu
        mem = _fnum((labels.get("Memory Usage") or "").replace("%", ""))
        if mem is not None:
            out["memory"] = mem
        return out

    @staticmethod
    def _parse_onu_status(page: str) -> list[dict]:
        """Tabel `onustatusinfo.html` (POST select=255) -> daftar baris ONU.

        Kolom (11): ONU ID | Status | MAC | Description | Distance (m) |
        RTT (TQ) | Last Register | Last Deregister | Last Deregister Reason |
        Alive Time | Upgrade. Baris yang ID-nya tidak bisa diparse dilewati
        (dicatat) supaya satu baris rusak tidak menggagalkan snapshot.
        """
        table = _find_table(
            page,
            ["onu id", "status", "mac address", "description", "distance", "rtt"],
        )
        if table is None:
            raise CollectorError("onustatusinfo.html: tabel ONU tidak ditemukan")
        rows: list[dict] = []
        for row in table[1:]:
            if len(row) < 11:
                logger.warning("VSOL: lewati baris ONU pendek (%d kolom): %r", len(row), row[:1])
                continue
            parsed = _parse_onu_id(row[0])
            if parsed is None:
                logger.warning("VSOL: lewati baris ONU dengan Id tak dikenal: %r", row[0])
                continue
            slot, port, onu_id = parsed
            rows.append(
                {
                    "slot": slot,
                    "port": port,
                    "onu_id": onu_id,
                    "status": (row[1] or "").strip(),
                    "mac": (row[2] or "").strip() or None,
                    "name": (row[3] or "").strip() or None,
                    "distance": _fnum(row[4]),
                    "rtt": _fnum(row[5]),
                }
            )
        return rows

    @staticmethod
    def _parse_opm(page: str) -> dict[tuple[int, int, int], dict]:
        """Tabel `onuopmdiag.html` (POST select=255) -> {(slot, port, onu): optik}.

        Kolom (9): ONU ID | MAC | Description | Distance (m) | Temperature |
        Supply Voltage | TX Bias | TX Power (dBm) | RX Power (dBm).
        Hanya ONU online yang punya baris. Baris rusak dilewati (dicatat).
        """
        table = _find_table(
            page,
            ["onu id", "mac address", "description", "distance", "temperature", "rx power"],
        )
        if table is None:
            raise CollectorError("onuopmdiag.html: tabel OPM tidak ditemukan")
        out: dict[tuple[int, int, int], dict] = {}
        for row in table[1:]:
            if len(row) < 9:
                continue
            parsed = _parse_onu_id(row[0])
            if parsed is None:
                logger.warning("VSOL: lewati baris OPM dengan Id tak dikenal: %r", row[0])
                continue
            slot, port, onu_id = parsed
            out[(slot, port, onu_id)] = {
                "distance": _fnum(row[3]),
                "tx": _fnum(row[7]),
                "rx": _fnum(row[8]),
            }
        return out

    @staticmethod
    def _parse_mac_table(page: str) -> list[dict]:
        """Tabel `macinfo.html` -> [{vlan, mac, type, port}].

        Kolom (4): VLAN ID | MAC Address | Type | Port ID ("GE1"/"PON1"/...).
        """
        table = _find_table(page, ["vlan id", "mac address", "type", "port id"])
        if table is None:
            raise CollectorError("macinfo.html: tabel MAC tidak ditemukan")
        rows: list[dict] = []
        for row in table[1:]:
            if len(row) < 4:
                continue
            mac = (row[1] or "").strip()
            if not _MAC_RE.match(mac):
                continue
            rows.append(
                {
                    "vlan": (row[0] or "").strip(),
                    # Normalisasi ke huruf besar (halaman .26 memakai huruf
                    # kecil) supaya konsisten dengan Telnet/SSH (huruf besar).
                    "mac": mac.upper(),
                    "type": (row[2] or "").strip(),
                    "port": (row[3] or "").strip(),
                }
            )
        return rows

    @staticmethod
    def _parse_onu_mac(page: str) -> str | None:
        """Tabel `onumacinfo.html` (1 baris) -> WAN MAC, atau None."""
        table = _find_table(page, ["onu id", "vlan id", "mac address", "type"])
        if table is None or len(table) < 2:
            return None
        mac = (table[1][2] or "").strip()
        # Normalisasi ke huruf besar (lihat _parse_mac_table).
        return mac.upper() if _MAC_RE.match(mac) else None

    @staticmethod
    def _row_to_onu(row: dict) -> ONUData | None:
        """Satu baris status -> ONUData. None kalau tidak bisa diparse."""
        status_raw = (row["status"] or "").strip()
        if status_raw == "Online":
            status = DeviceStatus.ONLINE
        elif status_raw in ("Offline", "LoopDetected"):
            status = DeviceStatus.OFFLINE
        else:
            status = DeviceStatus.UNKNOWN

        # Nama: kosong / "NA" = belum dinamai (placeholder) -> None.
        name_raw = (row["name"] or "").strip()
        name = name_raw if name_raw and name_raw.upper() != "NA" else None

        # Distance 0 = ONU offline / tidak terukur -> None (bukan 0 meter).
        distance = row["distance"]
        if distance is not None and distance <= 0:
            distance = None

        # Alasan disconnect: kolom Last Deregister Reason di halaman ini
        # "N/A" bahkan untuk ONU offline — bukan sumber yang bisa
        # dipercaya, jadi None (limitasi vs HIOSO).
        return ONUData(
            onu_id=row["onu_id"],
            # Normalisasi ke huruf besar (halaman .26 memakai huruf kecil)
            # supaya konsisten dengan Telnet/SSH (huruf besar).
            serial_number=(row["mac"] or "").upper() if row["mac"] else None,
            name=name,
            status=status,
            rx_power=None,  # diisi dari OPM oleh _collect_blocking
            tx_power=None,
            distance=distance,
            deregister_reason=None,
        )


def _parse_onu_id(id_str: str) -> tuple[int, int, int] | None:
    """'EPON0/1:2' (atau 'GPON0/1:2') -> (slot 0, port 1, onu 2)."""
    m = _ONU_ID_RE.match((id_str or "").strip())
    if not m:
        return None
    try:
        return int(m.group(1)), int(m.group(2)), int(m.group(3))
    except ValueError:
        return None


def _parse_duration(text: str | None) -> int | None:
    """'0 Days 3 Hours 57 Minutes 42 Seconds' -> detik. None kalau tak terbaca."""
    if not text:
        return None
    total = 0
    matched = False
    for pat, mult in _DURATION_UNITS:
        m = re.search(pat, text, re.IGNORECASE)
        if m:
            total += int(m.group(1)) * mult
            matched = True
    return total if matched else None


def _fnum(value) -> float | None:
    """'--' / 'N/A' / '' / bukan angka -> None."""
    if value is None:
        return None
    s = str(value).strip()
    if s in ("", "--", "N/A"):
        return None
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


__all__ = ["VsolWebCollector"]
