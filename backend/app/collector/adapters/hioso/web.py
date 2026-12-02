"""Collector Web HIOSO HA7304 (EPON OLT, GoAhead-Webs, ASP, HTTP Basic Auth).

Dipakai kalau OLT adalah HIOSO (HA7304 dkk.) — web UI-nya ASP klasik
(server-rendered, tanpa AJAX), login cukup HTTP Basic Auth di setiap
request (tanpa cookie/session/token). SNMP di perangkat ini MATI (agent
tidak menjawab UDP 161 untuk community public maupun SNMPREAD — dites
30 Nov 2026), jadi kolektor ini web-only, tanpa fallback SNMP.

API (direverse dari halaman .asp, 30 Nov 2026 — lihat
~/workspace/hioso-ha7304-api-map.md):
- GET /system.asp -> `var sysInfo = new Array(...)` (14 elemen, double-quoted):
  [0] SystemName, [1] SystemDescription, [2] SystemLocation, [3] Model
  ("HA7304"), [4] Software Version ("V2.2.81"), [5] Revision ("20250623"),
  [6] MAC, [7] IP perangkat sendiri ("192.168.0.88" — DIABAIKAN, alamat
  akses diambil dari DB), [8] Run Time ("21 hours 36 minutes 45 seconds"),
  [9] Hardware Version ("V7.0"), [10] SN, [11] CPU% ("1"), [12] DRAM%
  ("28.52"), [13] Total Run Time (kumulatif — bukan uptime).
- GET /onuAllPonOnuList.asp -> `var onutable = new Array(...)`, SATU GET
  mengembalikan SEMUA ONU (tanpa pagination), 22 field/baris, single-quoted:
  [0] Id "0/3:1" (PON:ONU), [1] Name ("NA" = belum dinamai), [2] MAC,
  [3] Status ("Up"/"Down"/"LoopDetected"), [4] FwVersion (bebas), [5] ChipId,
  [6] Ports, [7] CtcStatus idx, [8] CtcVer, [9] Activate, [10] RTT (mentah),
  [11] Temperature °C ("--" saat Down; "0.00" saat Up = sensor tidak baca),
  [12] Voltage V, [13] Bias mA, [14] TxPower dBm, [15] RxPower dBm,
  [16] OnlineTime, [17] OfflineTime ("0000-00-00 00:00:00" = tidak pernah),
  [18] OfflineReason idx, [19] Online (detik online terus-menerus),
  [20] DeregisterCnt, [21] Dying_gasp flag (1 = disconnect terakhir dying gasp).
- Jarak (meter) dihitung persis rumus JS halaman:
  d = (RTT*1.6393 - 157); d = (d>157) ? (d-157) : 1; dibulatkan (toFixed 0).
- Alasan disconnect: [21]==1 -> "dying_gasp"; selain itu [18] dipetakan
  ["Other","TIMEOUT","ONU-init","OLT-init","RejectByBlackList",
  "RejectByWhiteList"] -> None/"timeout"/"onu_init"/"olt_init"/
  "reject_blacklist"/"reject_whitelist". Hanya diisi untuk ONU yang sedang
  offline (alasan dipakai alarm LOS saat ONU baru terputus).

HANYA GET read-only. Jangan POST ke goform apa pun (semua goform adalah
tulis: setSystemInfo, setSnmpConfig, setOnuSearchEntry, SetHostIP,
setSnmpRestart) dan jangan sentuh system_save/factory/reboot/upgrade.

Web login memakai kredensial sendiri (web_username/web_password) — pada
HA7304 ini username admin + password custom (bukan factory admin/admin).
"""

from __future__ import annotations

import asyncio
import base64
import logging
import re
import time
import urllib.error
import urllib.request

from app.collector.base import CollectorError, OLTSnapshot, ONUData, PONData
from app.models import OLT, DeviceStatus, PollingProtocol, PortStatus
from app.services.crypto import decrypt

logger = logging.getLogger(__name__)

_TOTAL_BUDGET = 60.0
_HTTP_TIMEOUT = 10

# Retry error transien (2 Des 2026 — Gantiwarno): web server GoAhead HIOSO
# kadang menolak request yang sah dengan HTTP 401 sesaat (~13% poll gagal
# 401, padahal probe 10x berurutan + 3x konkuren sesudahnya 100% HTTP 200).
# Tanpa retry, satu 401 menandai OLT offline + membuka alarm, padahal OLT
# sehat dan poll berikutnya sukses. 3 percobaan (2 retry) x 2 detik jeda
# menurunkan peluang gagal dari ~13% menjadi ~0,2% (0,13^3).
_RETRY_ATTEMPTS = 3
_RETRY_DELAY = 2.0
# Kode HTTP yang layak di-retry (transien). 403 (forbidden — kredensial salah)
# dan 404 (tidak ditemukan — permanen) TIDAK di-retry.
_RETRYABLE_HTTP = frozenset({401, 408, 429, 500, 502, 503, 504})

_SYSINFO_RE = re.compile(
    r"var\s+sysInfo\s*=\s*new\s+Array\((.*?)\);", re.DOTALL
)
_ONUTABLE_RE = re.compile(
    r"var\s+onutable\s*=\s*new\s+Array\((.*?)\);", re.DOTALL
)
# Isi string double-quoted / single-quoted (tahan backslash-escape).
_DQ_RE = re.compile(r'"((?:[^"\\]|\\.)*)"')
_SQ_RE = re.compile(r"'((?:[^'\\]|\\.)*)'")

# Alasan disconnect [18] (lihat docstring) — index 0 ("Other") = tidak diketahui.
_OFF_REASON_MAP = {
    1: "timeout",
    2: "onu_init",
    3: "olt_init",
    4: "reject_blacklist",
    5: "reject_whitelist",
}

# Unit durasi "21 hours 36 minutes 45 seconds" -> detik.
_DURATION_UNITS = (
    (r"(\d+)\s*(?:days?|d)\b", 86400),
    (r"(\d+)\s*(?:hours?|hrs?|h)\b", 3600),
    (r"(\d+)\s*(?:minutes?|mins?|m)\b", 60),
    (r"(\d+)\s*(?:seconds?|secs?|s)\b", 1),
)


class HiosoWebCollector:
    """Poll satu OLT HIOSO via HTTP (Basic Auth). Sekali pakai per siklus."""

    protocol = PollingProtocol.WEB

    def __init__(self, olt: OLT) -> None:
        self._host = olt.ip_address
        self._port = olt.web_port or 80
        self._username = olt.web_username or ""
        self._password = decrypt(olt.web_password) or ""
        self._name = olt.name
        self._base = "http://%s:%d" % (self._host, self._port)
        self._auth = "Basic " + base64.b64encode(
            ("%s:%s" % (self._username, self._password)).encode()
        ).decode()

    async def collect(self) -> OLTSnapshot:
        if not self._username:
            raise CollectorError(f"{self._name}: Web username belum diset")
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
    def _get(self, path: str) -> str:
        """GET satu halaman .asp dengan Basic Auth. Kembalikan body sebagai teks.

        Retry error transien (401/408/429/5xx + gagal jaringan): web server
        GoAhead HIOSO kadang menolak request yang sah dengan 401 sesaat.
        403/404 dan error tak terduga TIDAK di-retry (bukan transien).
        """
        req = urllib.request.Request(
            self._base + path,
            headers={"Authorization": self._auth, "User-Agent": "JOGO-MON/1.0"},
        )
        for attempt in range(1, _RETRY_ATTEMPTS + 1):
            try:
                with urllib.request.urlopen(req, timeout=_HTTP_TIMEOUT) as resp:
                    return resp.read().decode("utf-8", "replace")
            except urllib.error.HTTPError as exc:
                if exc.code in _RETRYABLE_HTTP and attempt < _RETRY_ATTEMPTS:
                    logger.warning(
                        "Web poll %s (HIOSO): %s HTTP %s (percobaan %d/%d), retry %.0f dtk",
                        self._name, path, exc.code, attempt, _RETRY_ATTEMPTS, _RETRY_DELAY,
                    )
                    time.sleep(_RETRY_DELAY)
                    continue
                raise CollectorError(
                    f"{self._name}: Web HTTP {exc.code} {path}"
                ) from exc
            except urllib.error.URLError as exc:
                if attempt < _RETRY_ATTEMPTS:
                    logger.warning(
                        "Web poll %s (HIOSO): %s gagal jaringan (%s, percobaan %d/%d), retry %.0f dtk",
                        self._name, path, exc.reason, attempt, _RETRY_ATTEMPTS, _RETRY_DELAY,
                    )
                    time.sleep(_RETRY_DELAY)
                    continue
                raise CollectorError(f"{self._name}: Web {path} gagal: {exc}") from exc
            except Exception as exc:
                raise CollectorError(f"{self._name}: Web {path} gagal: {exc}") from exc
        # Tidak terjangkau (loop selalu raise di percobaan terakhir).
        raise CollectorError(f"{self._name}: Web {path} gagal setelah {_RETRY_ATTEMPTS}x")

    def _collect_blocking(self) -> OLTSnapshot:
        snap = OLTSnapshot(protocol=self.protocol, reachable=True)

        # Identitas perangkat (best-effort: gagal parse tidak menggagalkan ONU).
        # JUGA best-effort kalau /system.asp tetap gagal setelah retry (2 Des 2026:
        # 401 transien di /system.asp sempat membatalkan seluruh poll padahal daftar
        # ONU-nya bisa diambil — firmware/uptime/CPU dibiarkan None, poll lanjut).
        # Yang fatal hanya kalau daftar ONU-nya sendiri gagal.
        try:
            info = self._parse_sysinfo(self._get("/system.asp"))
            model = info.get(3) or ""
            version = info.get(4) or ""
            revision = info.get(5) or ""
            fw_parts = [p for p in (model, version) if p]
            firmware = " ".join(fw_parts)
            if revision:
                firmware = "%s (%s)" % (firmware, revision) if firmware else revision
            snap.firmware = firmware or None
            snap.uptime = self._parse_duration(info.get(8))
            snap.cpu_usage = self._fnum(info.get(11))
            snap.memory_usage = self._fnum(info.get(12))
        except CollectorError as exc:
            logger.warning(
                "Web poll %s (HIOSO): system.asp gagal (%s), lanjut ambil daftar ONU",
                self._name, exc,
            )
        except Exception as exc:  # noqa: BLE001 — identitas gagal, ONU tetap dicoba
            logger.warning("Web poll %s (HIOSO): system.asp gagal diparse: %s", self._name, exc)

        # Daftar ONU — satu GET, semua ONU.
        rows = self._parse_onutable(self._get("/onuAllPonOnuList.asp"))
        by_pon: dict[tuple[int, int], list[ONUData]] = {}
        for row in rows:
            onu = self._row_to_onu(row)
            if onu is None:
                continue
            slot, port = self._parse_pon_id(row[0])
            if slot is None:
                continue
            by_pon.setdefault((slot, port), []).append(onu)

        for (slot, port) in sorted(by_pon):
            onus_sorted = sorted(by_pon[(slot, port)], key=lambda x: x.onu_id)
            status = (
                PortStatus.ONLINE
                if any(o.status is DeviceStatus.ONLINE for o in onus_sorted)
                else PortStatus.OFFLINE
            )
            snap.pons.append(PONData(slot=slot, port=port, status=status, onus=onus_sorted))

        logger.info(
            "Web poll %s (HIOSO): %d PON, %d ONU",
            self._name,
            len(snap.pons),
            snap.onu_count,
        )
        return snap

    # -- Parsing (murni, tanpa I/O) --
    @staticmethod
    def _parse_sysinfo(page: str) -> dict[int, str]:
        """`var sysInfo = new Array(...)` -> {index: nilai} (14 elemen)."""
        m = _SYSINFO_RE.search(page)
        if not m:
            raise CollectorError("system.asp: array sysInfo tidak ditemukan")
        fields = _DQ_RE.findall(m.group(1))
        if len(fields) < 14:
            raise CollectorError(
                "system.asp: sysInfo hanya %d field (minta 14)" % len(fields)
            )
        return {i: f for i, f in enumerate(fields)}

    @staticmethod
    def _parse_onutable(page: str) -> list[list[str]]:
        """`var onutable = new Array(...)` -> daftar baris (22 field/baris).

        Baris yang field-nya tidak lengkap dilewati (dicatat) supaya satu
        baris rusak tidak menggagalkan seluruh snapshot.
        """
        m = _ONUTABLE_RE.search(page)
        if not m:
            raise CollectorError("onuAllPonOnuList.asp: array onutable tidak ditemukan")
        fields = _SQ_RE.findall(m.group(1))
        if len(fields) % 22 != 0:
            logger.warning(
                "HIOSO onutable: %d field bukan kelipatan 22 — baris ekor dibuang",
                len(fields),
            )
        rows: list[list[str]] = []
        for i in range(0, len(fields) - len(fields) % 22, 22):
            rows.append(fields[i:i + 22])
        return rows

    @staticmethod
    def _parse_pon_id(id_str: str) -> tuple[int | None, int | None]:
        """'0/3:1' -> (slot 0, port 3). None kalau format tak dikenal."""
        try:
            pon_part = id_str.split(":")[0]
            slot_s, port_s = pon_part.split("/")
            return int(slot_s), int(port_s)
        except (ValueError, IndexError, AttributeError):
            return None, None

    @staticmethod
    def _parse_onu_id(id_str: str) -> int | None:
        """'0/3:1' -> 1. None kalau format tak dikenal."""
        try:
            return int(id_str.split(":")[1])
        except (ValueError, IndexError, AttributeError):
            return None

    def _row_to_onu(self, row: list[str]) -> ONUData | None:
        """Satu baris 22 field -> ONUData. None kalau Id/ONU tidak bisa diparse."""
        onu_id = self._parse_onu_id(row[0])
        if onu_id is None:
            logger.warning("HIOSO: lewati baris ONU dengan Id tak dikenal: %r", row[0])
            return None

        status_raw = (row[3] or "").strip()
        if status_raw == "Up":
            status = DeviceStatus.ONLINE
        elif status_raw in ("Down", "LoopDetected"):
            status = DeviceStatus.OFFLINE
        else:
            status = DeviceStatus.UNKNOWN

        # Nama: "NA" / kosong = belum dinamai (placeholder) -> None.
        name_raw = (row[1] or "").strip()
        name = name_raw if name_raw and name_raw.upper() != "NA" else None

        rx = self._fnum(row[15])
        tx = self._fnum(row[14])
        distance = self._distance(row[10])

        # Alasan disconnect hanya untuk ONU yang sedang offline (dipakai
        # alarm LOS saat ONU baru terputus; untuk ONU online alasannya basi).
        deregister_reason: str | None = None
        if status is DeviceStatus.OFFLINE:
            if (row[21] or "").strip() == "1":
                deregister_reason = "dying_gasp"
            else:
                try:
                    deregister_reason = _OFF_REASON_MAP.get(int(row[18] or 0))
                except ValueError:
                    deregister_reason = None

        return ONUData(
            onu_id=onu_id,
            serial_number=(row[2] or "").strip() or None,
            name=name,
            status=status,
            rx_power=rx,
            tx_power=tx,
            distance=distance,
            deregister_reason=deregister_reason,
        )

    @staticmethod
    def _distance(rtt_raw: str) -> float | None:
        """Jarak (meter) dari RTT mentah — rumus persis JS halaman.

        d = (RTT*1.6393 - 157); d = (d>157) ? (d-157) : 1; dibulatkan.
        """
        try:
            rtt = float(rtt_raw)
        except (TypeError, ValueError):
            return None
        d = rtt * 1.6393 - 157
        d = (d - 157) if d > 157 else 1
        return float(int(round(d)))

    @staticmethod
    def _parse_duration(text: str | None) -> int | None:
        """'21 hours 36 minutes 45 seconds' -> detik. None kalau tak terbaca."""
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

    @staticmethod
    def _fnum(value) -> float | None:
        """'--' / '0.00' sensor-tak-baca / bukan angka -> None."""
        if value is None:
            return None
        s = str(value).strip()
        if s in ("", "--"):
            return None
        try:
            return float(s)
        except (TypeError, ValueError):
            return None


__all__ = ["HiosoWebCollector"]
