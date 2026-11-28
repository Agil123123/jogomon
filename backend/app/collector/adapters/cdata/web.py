"""Collector Web C-Data FD1604S (GPON OLT tanpa SSH usable).

Dipakai kalau OLT adalah C-Data (Vue SPA, API `cgi-bin/h.cgi`) dan SSH-nya
tidak memberi shell (port 22 auth OK tapi `exec`/`invoke_shell` hanya
mengembalikan CRLF). Jalur datanya HTTP JSON, bukan CLI.

API (direverse dari `/js/app.*.js`, 28 Nov 2026):
- Login: POST `cgi-bin/h.cgi?module=sys_login`
  body `{"Usrname": u, "Password": md5hex(pw)}` -> `{"code": 0, "data": {"token", "Level", ...}}`
  **code 0 = sukses** (bukan 1); code 13 = username/password salah;
  code 2 = token tidak valid. Token dikirim sebagai header `token`.
- GET: `cgi-bin/h.cgi?module=<nama>&<param>`; POST: `cgi-bin/h.cgi?module=<nama>` + JSON body.
- Modul baca: `sys_version_info` (Firmware), `sys_dev_info` (SysName/Model/SnNum),
  `sys_onu_brief` (Total/Register/Online), `onu_list_get` (daftar ONU,
  paginasi `{"PageNumber","PageSize","PageTotal","list"}`),
  `ont_optical_list_get` (optik ONU online saja).
- ONU: PonId `"0/0/N"` -> port N; OnuId; PonSn = serial; RunningState 1=online,
  0=offline; OnuDesc = nama pelanggan (di-set via `onu_desc_set`), OnuName =
  nama otomatis peralatan (`VSOLV711_0/0/1:1`) — BUKAN nama pelanggan, jadi
  collector memakai OnuDesc kalau ada, kalau kosong nama = None (belum dinamai).
- Optik: TxPower / RxPower / OltRxPower (dBm), Range (meter).
- Rename (untuk pilot, bukan collector): POST `onu_desc_set`
  `{"PonId","OnuId","OnuDesc"}` — param pasti belum terverifikasi live.

Web login memakai kredensial sendiri (web_username/web_password) — pada .38
factory default `admin`/`admin`, BERBEDA dari password SSH fleet.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import urllib.error
import urllib.request

from app.collector.base import CollectorError, OLTSnapshot, ONUData, PONData
from app.models import OLT, DeviceStatus, PollingProtocol, PortStatus
from app.services.crypto import decrypt

logger = logging.getLogger(__name__)

_TOTAL_BUDGET = 60.0
_HTTP_TIMEOUT = 20


def _md5hex(text: str) -> str:
    return hashlib.md5(text.encode()).hexdigest()


class CDataWebCollector:
    """Poll satu OLT C-Data via HTTP JSON API. Sekali pakai per siklus."""

    protocol = PollingProtocol.WEB

    def __init__(self, olt: OLT) -> None:
        self._host = olt.ip_address
        self._port = olt.web_port or 80
        self._username = olt.web_username or ""
        self._password = decrypt(olt.web_password) or ""
        self._name = olt.name
        self._base = "http://%s:%d/cgi-bin/h.cgi" % (self._host, self._port)
        self._token: str | None = None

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
    def _call(self, method: str, module: str, params: dict | None = None,
              body: dict | None = None) -> dict:
        url = "%s?module=%s" % (self._base, module)
        data = None
        headers = {"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"}
        if self._token:
            headers["token"] = self._token
        if method == "GET" and params:
            qs = "&".join("%s=%s" % (k, v) for k, v in params.items())
            url = "%s&%s" % (url, qs)
        if method == "POST":
            data = json.dumps(body if body is not None else {}).encode()
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=_HTTP_TIMEOUT) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            try:
                return json.loads(exc.read().decode())
            except Exception:
                raise CollectorError(f"{self._name}: Web HTTP {exc.code} modul {module}") from exc
        except Exception as exc:
            raise CollectorError(f"{self._name}: Web {module} gagal: {exc}") from exc

    def _login(self) -> None:
        j = self._call("POST", "sys_login", body={
            "Usrname": self._username,
            "Password": _md5hex(self._password),
        })
        if not (isinstance(j, dict) and j.get("code") == 0):
            raise CollectorError(
                f"{self._name}: Web login ditolak (code={j.get('code') if isinstance(j, dict) else '?'})"
            )
        token = (j.get("data") or {}).get("token")
        if not token:
            raise CollectorError(f"{self._name}: Web login tanpa token")
        self._token = token

    def _collect_blocking(self) -> OLTSnapshot:
        self._login()
        snap = OLTSnapshot(protocol=self.protocol, reachable=True)

        # Firmware + info perangkat (best-effort).
        ver = self._call("GET", "sys_version_info")
        if isinstance(ver, dict) and ver.get("code") == 0:
            snap.firmware = (ver.get("data") or {}).get("Firmware")

        # Daftar ONU (paginasi kalau perlu).
        onus = self._list_all("onu_list_get")
        optical = self._list_all("ont_optical_list_get")
        opt_map: dict[tuple[int, int], dict] = {}
        for o in optical:
            port = self._pon_port(o.get("PonId"))
            if port is not None:
                opt_map[(port, int(o.get("OnuId", 0)))] = o

        by_port: dict[int, list[ONUData]] = {}
        for o in onus:
            port = self._pon_port(o.get("PonId"))
            if port is None:
                continue
            onu_id = int(o.get("OnuId", 0))
            desc = (o.get("OnuDesc") or "").strip()
            onu = ONUData(
                onu_id=onu_id,
                serial_number=o.get("PonSn") or None,
                # OnuName = nama otomatis peralatan, bukan nama pelanggan.
                name=desc or None,
                status=DeviceStatus.ONLINE if o.get("RunningState") == 1 else DeviceStatus.OFFLINE,
            )
            reading = opt_map.get((port, onu_id))
            if reading is not None:
                onu.tx_power = self._fnum(reading.get("TxPower"))
                onu.rx_power = self._fnum(reading.get("RxPower"))
                onu.olt_rx_power = self._fnum(reading.get("OltRxPower"))
                onu.distance = self._fnum(reading.get("Range"))
            by_port.setdefault(port, []).append(onu)

        for port in sorted(by_port):
            onus_sorted = sorted(by_port[port], key=lambda x: x.onu_id)
            status = (
                PortStatus.ONLINE
                if any(o.status is DeviceStatus.ONLINE for o in onus_sorted)
                else PortStatus.OFFLINE
            )
            snap.pons.append(PONData(slot=0, port=port, status=status, onus=onus_sorted))

        logger.info(
            "Web poll %s (C-Data): %d PON, %d ONU",
            self._name,
            len(snap.pons),
            snap.onu_count,
        )
        return snap

    def _list_all(self, module: str) -> list[dict]:
        """GET modul ber-paginasi sampai semua item terkumpul."""
        items: list[dict] = []
        page = 0
        while True:
            j = self._call("GET", module, params={"PageNumber": page, "PageSize": 0})
            if not (isinstance(j, dict) and j.get("code") == 0):
                raise CollectorError(
                    f"{self._name}: Web {module} code={j.get('code') if isinstance(j, dict) else '?'}"
                )
            data = j.get("data") or {}
            page_items = data.get("list") or []
            items.extend(page_items)
            total = data.get("PageTotal") or 0
            if not page_items or (total and len(items) >= total):
                break
            page += 1
            if page > 50:  # safety net
                break
        return items

    @staticmethod
    def _pon_port(pon_id) -> int | None:
        """'0/0/1' -> 1. None kalau format tak dikenal."""
        if not isinstance(pon_id, str):
            return None
        parts = pon_id.split("/")
        try:
            return int(parts[-1])
        except (ValueError, IndexError):
            return None

    @staticmethod
    def _fnum(value) -> float | None:
        try:
            if value is None:
                return None
            return float(value)
        except (TypeError, ValueError):
            return None


__all__ = ["CDataWebCollector"]
