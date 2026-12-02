"""Collector SNMP HSGQ (jalur fallback, SNMPv2c).

Dipakai kalau SSH gagal/dimatikan. Hanya mengandalkan OID standar yang sudah
terkonfirmasi (SNMPv2-MIB, HOST-RESOURCES-MIB, IF-MIB): identitas chassis,
CPU, memori, dan inventaris/status interface uplink. OID ONU enterprise di
`e04mid.py` masih `None`, jadi SNMP TIDAK menghasilkan data PON/ONU —
snapshot-nya `is_partial` dan optik pelanggan tetap mengandalkan SSH.

pysnmp 6.x async HLAPI melakukan SATU operasi per `await` (bukan generator
seperti API sinkron), jadi walk tabel dilakukan manual: GETNEXT bertahap sambil
memeriksa prefix OID untuk berhenti di ujung subtree. `UdpTransportTarget`
punya dua gaya konstruksi antar-rilis 6.x (sync constructor vs async `.create`),
jadi keduanya ditangani.
"""

from __future__ import annotations

import asyncio
import logging
import time
import re

try:  # pysnmp 6.x (pinned 6.2.6)
    from pysnmp.hlapi.asyncio import (
        CommunityData,
        ContextData,
        ObjectIdentity,
        ObjectType,
        SnmpEngine,
        UdpTransportTarget,
        bulkCmd,
        getCmd,
        nextCmd,
    )
except ImportError:  # pragma: no cover — jaring pengaman kalau naik ke pysnmp 7.x
    from pysnmp.hlapi.v3arch.asyncio import (  # type: ignore[no-redef]
        CommunityData,
        ContextData,
        ObjectIdentity,
        ObjectType,
        SnmpEngine,
        UdpTransportTarget,
        bulk_cmd as bulkCmd,
        get_cmd as getCmd,
        next_cmd as nextCmd,
    )

from app.collector.adapters.hsgq import e04mid as k
from app.collector.adapters.hsgq import parser
from app.collector.base import CollectorError, OLTSnapshot, UplinkData
from app.config import settings
from app.models import OLT, PollingProtocol, PortStatus
from app.services.crypto import decrypt

logger = logging.getLogger(__name__)

# Batas waktu total satu sesi SNMP (semua GET + walk).
_TOTAL_BUDGET = 45.0
# Jaring pengaman anti-loop kalau agen SNMP tak pernah keluar subtree.
_WALK_MAX_ROWS = 1024
# Baris per respons GetBulk. Agen E04R membalas 1 GETNEXT ~0,1 dtk tapi satu
# GetBulk 25 baris juga ~0,1 dtk — bulk memangkas walk 89-baris dari ~9 dtk
# jadi <0,5 dtk (diukur di Gantiwarno 25 Nov 2026).
_BULK_REPETITIONS = 25
_PREV_COUNTERS: dict[tuple[str, str, str], tuple[int, float]] = {}


def _counter_rate(
    cur: int | None,
    prev: tuple[int, float] | None,
    now: float,
    max_mbps: float | None = None,
) -> float:
    """Rate Mbps dari dua sampel counter oktet HC (64-bit).

    Sampel yang tidak bisa dipercaya dibuang (0.0) — JANGAN pernah
    menghasilkan angka mustahil:
    - counter None / sampel pertama / selang tidak wajar (<= 0 atau > 600 dtk);
    - selang < 5 dtk: counter dibaca pada interval yang jauh lebih panjang
      dari ds (dua poll yang tumpang tindih) → rate meledak;
    - delta negatif = counter RESET (perangkat reboot / agen SNMP restart),
      BUKAN wrap 64-bit (praktis mustahil dalam satu siklus). Perilaku lama
      `d += 1 << 64` menghasilkan rate triliunan Mbps (93 baris glitch di
      traffic_history, maks 2,6e12 Mbps, 22 Nov–2 Des 2026). Sekarang sampel
      ini dibuang; sampel berikutnya (dari baseline baru) sudah benar;
    - rate di atas kecepatan interface = mustahil secara fisik. Cap = speed
      interface + 5% toleransi jitter; kalau speed tidak diketahui, cap
      10 Gbps (uplink tercepat yang masuk akal di fleet ini — semua
      uplink_ports saat ini 1 Gbps).
    """
    if cur is None or prev is None:
        return 0.0
    pv, pts = prev
    ds = now - pts
    if ds <= 0 or ds > 600 or ds < 5:
        return 0.0
    d = cur - pv
    if d < 0:
        # Counter reset — buang sampel ini.
        return 0.0
    rate = d * 8 / ds / 1_000_000
    cap = (max_mbps * 1.05) if max_mbps else 10000.0
    if rate > cap:
        return 0.0
    return round(rate, 3)


def _phys_mac(value) -> str:
    """OctetString ifPhysAddress -> MAC 'aa:bb:cc:dd:ee:ff' (lowercase).

    '' kalau bukan MAC unicast 6-byte yang valid (kosong, bukan 6 byte,
    semua nol, atau multicast). Dipakai untuk mengenali interface ONU.
    """
    try:
        b = bytes(value)
    except (TypeError, ValueError):
        return ""
    if len(b) != 6 or not any(b):
        return ""
    if b[0] & 1:  # multicast
        return ""
    return ":".join(f"{x:02x}" for x in b)


def _onu_rate(host: str, mac: str, key: str, cur: int | None, now: float, max_mbps: float) -> float:
    """Rate Mbps satu arah untuk satu ONU — cache per-MAC (tahan rename).

    Cache key (host, 'onu:' + mac, key): MAC tidak berubah saat ONU
    di-rename, jadi sampel tidak hilang seperti kalau key-nya nama.
    max_mbps = kecepatan interface (toleransi 5% diterapkan _counter_rate).
    """
    if cur is None:
        return 0.0
    ck = (host, "onu:" + mac, key)
    prev = _PREV_COUNTERS.get(ck)
    _PREV_COUNTERS[ck] = (cur, now)
    return _counter_rate(cur, prev, now, max_mbps)

# Interface virtual/manajemen yang bukan uplink. `\b` mencegah "lo" ketangkap
# di dalam "slot"/"flow" dan sejenisnya (bug substring klasik).
_VIRTUAL_RE = re.compile(
    r"\b(lo|loop\w*|null\d*|vlan\d*|mgmt|inband|meth\d*|cpu|tunnel\d*|register|nvgre|stack)\b",
    re.IGNORECASE,
)
# Port akses GPON/EPON — bukan uplink; datanya seharusnya dari SSH.
_ACCESS_RE = re.compile(r"\b(g?pon|epon|onu)\b|pon", re.IGNORECASE)
# Petunjuk nama uplink umum. `\bge\b` saja tidak cukup: nama port seperti
# "GE01" tidak punya word boundary antara E dan 0, jadi butuh `ge\d`
# juga (TegalYoso 2 Des 2026: GE02-GE04 speed=0 lolos sebagai "ONU"
# karena pola lama tidak menangkapnya).
_UPLINK_RE = re.compile(
    r"(sfp|xge|10ge|40ge|100ge|hundredge|fortyge|tenge|\bge\b|ge\d|ethernet|\beth\b|uplink|nni)",
    re.IGNORECASE,
)


def _mp_model(version: str | None) -> int:
    """0 = SNMPv1, 1 = SNMPv2c (default)."""
    return 0 if str(version or "v2c").lower() in {"v1", "1"} else 1


async def _make_target(host: str, port: int, timeout: float, retries: int):
    """Bangun UdpTransportTarget lintas-rilis pysnmp 6.x."""
    try:
        return await UdpTransportTarget.create((host, port), timeout=timeout, retries=retries)
    except AttributeError:  # rilis lama: constructor sinkron
        return UdpTransportTarget((host, port), timeout=timeout, retries=retries)


def _to_int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _oid_tuple(oid) -> tuple[int, ...]:
    return tuple(int(x) for x in tuple(oid))


def _is_end_of_mib(value) -> bool:
    """True kalau agen membalas endOfMibView/noSuchObject/noSuchInstance —
    penanda ujung tabel, bukan nilai sungguhan."""
    return value.__class__.__name__ in {"EndOfMibView", "NoSuchObject", "NoSuchInstance"}


def _unpack_var_bind(row):
    """Normalize pysnmp async var-bind wrappers to ``(oid, value)``."""
    if not isinstance(row, (list, tuple)):
        try:
            row = tuple(row)
        except TypeError:
            row = ()
    while isinstance(row, (list, tuple)) and len(row) == 1:
        row = row[0]
        if not isinstance(row, (list, tuple)):
            try:
                row = tuple(row)
            except TypeError:
                row = ()
    if isinstance(row, (list, tuple)) and len(row) == 2:
        return row[0], row[1]
    raise ValueError(f"invalid SNMP var-bind shape: {row!r}")


class HSGQSnmpCollector:
    """Poll satu OLT via SNMP. Sekali pakai per siklus."""

    protocol = PollingProtocol.SNMP

    def __init__(self, olt: OLT) -> None:
        self._host = olt.ip_address
        self._port = olt.snmp_port or 161
        self._community = decrypt(olt.snmp_community) or ""
        self._mp_model = _mp_model(olt.snmp_version)
        self._name = olt.name
        self._timeout = float(settings.snmp_timeout)
        self._retries = int(settings.snmp_retries)

    async def collect(self) -> OLTSnapshot:
        if not self._community:
            raise CollectorError(f"{self._name}: SNMP community belum diset")
        try:
            return await asyncio.wait_for(self._collect(), timeout=_TOTAL_BUDGET)
        except asyncio.TimeoutError as exc:
            raise CollectorError(f"{self._name}: SNMP timeout (>{_TOTAL_BUDGET:.0f}s)") from exc
        except CollectorError:
            raise
        except Exception as exc:  # noqa: BLE001 — dinormalkan jadi CollectorError
            raise CollectorError(f"{self._name}: SNMP error tak terduga: {exc}") from exc

    # -- sesi ---------------------------------------------------------------

    async def _collect(self) -> OLTSnapshot:
        engine = SnmpEngine()
        community = CommunityData(self._community, mpModel=self._mp_model)
        target = await _make_target(self._host, self._port, self._timeout, self._retries)
        context = ContextData()
        try:
            snap = OLTSnapshot(protocol=self.protocol, reachable=False)

            descr, uptime_ticks = await self._read_scalars(engine, community, target, context)
            # Sampai sini agen sudah merespons → chassis reachable.
            snap.reachable = True
            snap.firmware = parser.parse_firmware(descr) if descr else None
            snap.uptime = uptime_ticks // 100 if uptime_ticks is not None else None

            snap.cpu_usage = await self._read_cpu(engine, community, target, context)
            snap.memory_usage = await self._read_memory(engine, community, target, context)
            snap.uplinks = await self._read_uplinks(engine, community, target, context)

            # Trafik per-ONU — best-effort: gagal di sini TIDAK BOLEH
            # menggagalkan snapshot (uplink + chassis tetap tersimpan).
            try:
                traffic, traffic_by_name = await self._read_onu_traffic(
                    engine, community, target, context
                )
                snap.onu_traffic = traffic
                snap.onu_traffic_by_name = traffic_by_name
            except Exception as exc:  # noqa: BLE001 — suplemen, bukan inti
                logger.warning(
                    "SNMP poll %s: trafik per-ONU gagal: %s", self._name, exc
                )

            logger.info(
                "SNMP poll %s: cpu=%s mem=%s %d uplink %d ONU-traffic (chassis-only, ONU via SSH)",
                self._name,
                snap.cpu_usage,
                snap.memory_usage,
                len(snap.uplinks),
                len(snap.onu_traffic),
            )
            return snap
        finally:
            _close_engine(engine)

    async def _read_scalars(self, engine, community, target, context):
        error_indication, error_status, _, var_binds = await getCmd(
            engine,
            community,
            target,
            context,
            ObjectType(ObjectIdentity(k.OID_SYS_DESCR)),
            ObjectType(ObjectIdentity(k.OID_SYS_UPTIME)),
        )
        if error_indication:
            # Tidak ada respons = tidak terjangkau; biar scheduler catat & stop.
            raise CollectorError(f"{self._name}: SNMP tak merespons ({error_indication})")
        if error_status:
            raise CollectorError(
                f"{self._name}: SNMP error {error_status.prettyPrint()}"
            )
        descr = str(var_binds[0][1]) if var_binds else ""
        uptime = _to_int(var_binds[1][1]) if len(var_binds) > 1 else None
        return descr, uptime

    async def _read_cpu(self, engine, community, target, context) -> float | None:
        rows = await self._walk(engine, community, target, context, k.OID_CPU_LOAD)
        loads = [v for v in (_to_int(val) for _, val in rows) if v is not None]
        if not loads:
            return None
        return round(sum(loads) / len(loads), 2)

    async def _read_memory(self, engine, community, target, context) -> float | None:
        descr = {
            idx: str(val)
            for idx, val in await self._walk(engine, community, target, context, k.OID_STORAGE_DESCR)
        }
        if not descr:
            return None
        size = {
            idx: _to_int(val)
            for idx, val in await self._walk(engine, community, target, context, k.OID_STORAGE_SIZE)
        }
        used = {
            idx: _to_int(val)
            for idx, val in await self._walk(engine, community, target, context, k.OID_STORAGE_USED)
        }

        want = re.compile(r"real|physical|ram|main\s*mem|system\s*mem|\bmemory\b", re.IGNORECASE)
        skip = re.compile(r"swap|virtual|flash|disk|rom|cache|buffer|/", re.IGNORECASE)
        for idx, name in descr.items():
            if skip.search(name) or not want.search(name):
                continue
            total, occupied = size.get(idx), used.get(idx)
            if total and occupied is not None and total > 0:
                return round(min(occupied / total * 100.0, 100.0), 2)
        return None

    async def _read_uplinks(self, engine, community, target, context) -> list[UplinkData]:
        """Baca uplink via GetBulk + satu GET berkelompok.

        Dulu: 5× walk GETNEXT manual atas SELURUH ifTable (89 baris di E04R —
        termasuk ~77 interface ONUxx/yy). Di Gantiwarno itu 37,9 dtk dan total
        sesi ~42 dtk vs budget 45 dtk → timeout separuh siklus. Sekarang:
        walk ifDescr + ifHighSpeed pakai GetBulk (~0,5 dtk), lalu SATU getCmd
        untuk ifOperStatus/ifHCIn/ifHCOut hanya pada indeks uplink (8 indeks
        di Gantiwarno, 32 varbind, ~0,1 dtk). Total seksi uplink ~0,6 dtk.
        Kalau bulk/GET berkelompok gagal, fallback ke walk manual lama.
        """
        names = {
            idx: str(val).strip()
            for idx, val in await self._walk_bulk(engine, community, target, context, k.OID_IF_DESCR)
        }
        if not names:
            return []
        speed = {
            idx: _to_int(val)
            for idx, val in await self._walk_bulk(engine, community, target, context, k.OID_IF_HIGH_SPEED)
        }
        uplink_idx = [
            idx for idx, name in sorted(names.items())
            if name and _is_uplink(name, speed.get(idx))
        ]
        if not uplink_idx:
            return []

        oper: dict = {}
        hc_in: dict = {}
        hc_out: dict = {}
        fetched = await self._get_many(
            engine, community, target, context, uplink_idx,
            (k.OID_IF_OPER_STATUS, k.OID_IF_HC_IN_OCTETS, k.OID_IF_HC_OUT_OCTETS),
        )
        if fetched is None:
            # Fallback: walk manual per kolom (perilaku lama).
            logger.warning("%s: GET berkelompok gagal, fallback walk manual", self._name)
            oper = {
                idx: _to_int(val)
                for idx, val in await self._walk(engine, community, target, context, k.OID_IF_OPER_STATUS)
            }
            hc_in = {
                idx: _to_int(val)
                for idx, val in await self._walk(engine, community, target, context, k.OID_IF_HC_IN_OCTETS)
            }
            hc_out = {
                idx: _to_int(val)
                for idx, val in await self._walk(engine, community, target, context, k.OID_IF_HC_OUT_OCTETS)
            }
        else:
            for (col_oid, idx), val in fetched.items():
                if col_oid == k.OID_IF_OPER_STATUS:
                    oper[idx] = _to_int(val)
                elif col_oid == k.OID_IF_HC_IN_OCTETS:
                    hc_in[idx] = _to_int(val)
                elif col_oid == k.OID_IF_HC_OUT_OCTETS:
                    hc_out[idx] = _to_int(val)
        now = time.monotonic()
        def _rate(cur, key, ifname, max_mbps=None):
            if cur is None:
                return 0.0
            ck = (self._host, ifname, key)
            prev = _PREV_COUNTERS.get(ck)
            _PREV_COUNTERS[ck] = (cur, now)
            return _counter_rate(cur, prev, now, max_mbps)
        uplinks: list[UplinkData] = []
        for idx in uplink_idx:
            name = names[idx]
            mbps = speed.get(idx) or 0
            uplinks.append(
                UplinkData(
                    name=name,
                    type=_uplink_type(mbps),
                    status=k.IF_OPER_STATUS_MAP.get(oper.get(idx, 0), PortStatus.OFFLINE),
                    speed_gbps=round(mbps / 1000, 3) if mbps else 1.0,
                    traffic_in_mbps=_rate(hc_in.get(idx), "in", name, mbps),
                    traffic_out_mbps=_rate(hc_out.get(idx), "out", name, mbps),
                )
            )
        return uplinks

    async def _read_onu_traffic(
        self, engine, community, target, context
    ) -> tuple[dict[str, tuple[float, float]], dict[str, tuple[float, float]]]:
        """Rate trafik per-ONU dari ifTable → ({MAC: (in, out)}, {nama: (in, out)}).

        Bukti (probe live 2 Des 2026, Pepe + Gumulan): HSGQ-E04ID mendaftarkan
        SATU interface per ONU di ifTable — ifDescr-nya = deskripsi/nama ONU
        (bukan pola 'ONUxx/yy'), ifPhysAddress-nya = MAC ONU, dan counter
        ifHCIn/OutOctets-nya BERGERAK mengikuti trafik pelanggan (rekonsiliasi
        Pepe: jumlah out ONU = 85,29 Mbps vs in uplink GE05 = 85,30 Mbps).
        MAC cocok 43/43 dengan tabel CLI `show onu-info` (Pepe).

        Filter interface ONU (fail-closed — yang tidak yakin dilewati):
        - lewati virtual/manajemen (_VIRTUAL_RE), uplink (_is_uplink), dan
          port PON (_ACCESS_RE: 'pon'/'gpon'/'epon'/'onu' di nama);
        - hanya yang ifPhysAddress-nya MAC unicast 6-byte valid (bukan nol).
        Rate dihitung dengan _counter_rate yang sama seperti uplink (counter
        reset -> 0.0, cap kecepatan interface). Cache key per-MAC (bukan per
        nama) supaya tahan rename ONU. Cap per-ONU: 2500 Mbps (line rate
        downstream GPON, tertinggi yang mungkin untuk satu ONU) kalau
        kecepatan interface tak dikenal — cukup longgar untuk tidak pernah
        memotong trafik asli, tapi tetap membunuh nilai mustahil.
        """
        names = {
            idx: str(val).strip()
            for idx, val in await self._walk_bulk(engine, community, target, context, k.OID_IF_DESCR)
        }
        if not names:
            return {}, {}
        phys = {
            idx: _phys_mac(val)
            for idx, val in await self._walk_bulk(engine, community, target, context, k.OID_IF_PHYS_ADDRESS)
        }
        speed = {
            idx: _to_int(val)
            for idx, val in await self._walk_bulk(engine, community, target, context, k.OID_IF_HIGH_SPEED)
        }
        hc_in = {
            idx: _to_int(val)
            for idx, val in await self._walk_bulk(engine, community, target, context, k.OID_IF_HC_IN_OCTETS)
        }
        hc_out = {
            idx: _to_int(val)
            for idx, val in await self._walk_bulk(engine, community, target, context, k.OID_IF_HC_OUT_OCTETS)
        }
        now = time.monotonic()
        by_mac: dict[str, tuple[float, float]] = {}
        by_name: dict[str, tuple[float, float]] = {}
        name_seen: dict[str, int] = {}
        mac_seen: dict[str, int] = {}
        for idx, name in sorted(names.items(), key=lambda kv: str(kv[1])):
            if not name:
                continue
            if _VIRTUAL_RE.search(name) or _ACCESS_RE.search(name):
                continue
            if _is_uplink(name, speed.get(idx)):
                continue
            mac = phys.get(idx)
            if not mac:
                continue
            # Cap: kecepatan interface kalau dikenal, kalau tidak 2500 Mbps
            # (line rate downstream GPON — tertinggi yang mungkin untuk satu
            # ONU di fleet ini). _counter_rate menambah toleransi 5%.
            max_mbps = speed.get(idx) or 2500
            in_rate = _onu_rate(self._host, mac, "in", hc_in.get(idx), now, max_mbps)
            out_rate = _onu_rate(self._host, mac, "out", hc_out.get(idx), now, max_mbps)
            by_mac[mac] = (in_rate, out_rate)
            mac_seen[mac] = mac_seen.get(mac, 0) + 1
            # Nama dipakai sebagai fallback join (ONU yang serial-nya bukan
            # MAC, mis. G02ID). Nama ganda -> buang (ambigu, fail-closed).
            name_seen[name] = name_seen.get(name, 0) + 1
            by_name[name] = (in_rate, out_rate)
        for name, count in name_seen.items():
            if count > 1:
                by_name.pop(name, None)
        # MAC yang muncul di >1 interface BUKAN MAC ONU — itu MAC chassis
        # yang dipakai bersama (TegalYoso: semua 7 interface berbagi
        # 00:13:25:00:00:02). Buang, supaya trafiknya tidak salah tempel.
        for mac, count in mac_seen.items():
            if count > 1:
                by_mac.pop(mac, None)
        return by_mac, by_name

    async def _get_many(self, engine, community, target, context, indices, col_oids):
        """Satu getCmd untuk beberapa kolom × beberapa indeks.

        Kembalikan dict {(col_oid, idx): value} atau None kalau agen menolak
        (error indication/status) — pemanggil lalu fallback ke walk manual.
        """
        varbinds = [
            ObjectType(ObjectIdentity(f"{col}.{'.'.join(str(x) for x in idx)}"))
            for idx in indices
            for col in col_oids
        ]
        error_indication, error_status, _, var_binds = await getCmd(
            engine, community, target, context, *varbinds
        )
        if error_indication or error_status or not var_binds:
            return None
        out: dict = {}
        for (col_oid, idx), row in zip(
            [(col, idx) for idx in indices for col in col_oids], var_binds
        ):
            try:
                oid, value = _unpack_var_bind(row)
            except ValueError:
                continue
            if _is_end_of_mib(value):
                continue
            out[(col_oid, idx)] = value
        return out

    # -- walk primitif (GETNEXT manual) ------------------------------------

    async def _walk_bulk(self, engine, community, target, context, base_oid: str):
        """Walk satu subtree pakai GetBulk → format sama seperti `_walk`.

        Satu respons membawa sampai `_BULK_REPETITIONS` baris, jadi walk
        89-baris selesai dalam ~4 round-trip, bukan 89. Gagal/error apa pun →
        fallback diam-diam ke `_walk` manual (perilaku lama).
        """
        try:
            base = tuple(int(p) for p in base_oid.split("."))
            results: list[tuple[tuple[int, ...], object]] = []
            var = ObjectType(ObjectIdentity(base_oid))
            prev: tuple[int, ...] | None = None
            while len(results) < _WALK_MAX_ROWS:
                error_indication, error_status, _, var_binds = await bulkCmd(
                    engine, community, target, context, 0, _BULK_REPETITIONS, var
                )
                if error_indication or error_status or not var_binds:
                    break
                progressed = False
                for row in var_binds:
                    try:
                        oid, value = _unpack_var_bind(row[0] if isinstance(row, (list, tuple)) else row)
                    except (ValueError, TypeError, IndexError):
                        continue
                    oid_t = _oid_tuple(oid)
                    if oid_t[: len(base)] != base:  # keluar subtree
                        return results
                    if _is_end_of_mib(value):
                        return results
                    if oid_t == prev:  # tak ada progres
                        return results
                    prev = oid_t
                    results.append((oid_t[len(base):], value))
                    var = ObjectType(ObjectIdentity(oid))
                    progressed = True
                    if len(results) >= _WALK_MAX_ROWS:
                        break
                if not progressed:
                    break
            return results
        except Exception:  # noqa: BLE001 — bulk tak didukung agen/library
            logger.debug("%s: GetBulk gagal untuk %s, fallback walk manual", self._name, base_oid)
            return await self._walk(engine, community, target, context, base_oid)

    async def _walk(self, engine, community, target, context, base_oid: str):
        """Walk satu subtree → list ((suffix_oid_tuple), value). Berhenti saat
        OID keluar dari prefix `base_oid`, tak ada progres, atau error."""
        base = tuple(int(p) for p in base_oid.split("."))
        results: list[tuple[tuple[int, ...], object]] = []
        var = ObjectType(ObjectIdentity(base_oid))
        prev: tuple[int, ...] | None = None

        for _ in range(_WALK_MAX_ROWS):
            error_indication, error_status, _, var_binds = await nextCmd(
                engine, community, target, context, var
            )
            if error_indication or error_status or not var_binds:
                break

            oid, value = _unpack_var_bind(var_binds[0])
            oid_t = _oid_tuple(oid)

            if oid_t[: len(base)] != base:  # keluar subtree
                break
            if oid_t == prev:  # tak ada progres (endOfMibView / agen aneh)
                break
            prev = oid_t
            results.append((oid_t[len(base):], value))
            var = ObjectType(ObjectIdentity(oid))

        return results


# --------------------------------------------------------------------------
# Helper murni
# --------------------------------------------------------------------------


def _is_uplink(name: str, speed_mbps: int | None) -> bool:
    """Uplink = bukan interface virtual, bukan port akses PON, dan namanya
    mirip uplink ATAU speed ≥ 1 Gbps."""
    if _VIRTUAL_RE.search(name) or _ACCESS_RE.search(name):
        return False
    if _UPLINK_RE.search(name):
        return True
    return bool(speed_mbps and speed_mbps >= 1000)


def _uplink_type(mbps: int) -> str:
    if mbps >= 40000:
        return "QSFP+"
    if mbps >= 10000:
        return "SFP+"
    return "SFP"


def _close_engine(engine: SnmpEngine) -> None:
    """Tutup dispatcher lintas gaya penamaan pysnmp 6.x (snake vs camel)."""
    for closer in (
        getattr(engine, "close_dispatcher", None),
        getattr(getattr(engine, "transport_dispatcher", None), "close_dispatcher", None),
        getattr(getattr(engine, "transportDispatcher", None), "closeDispatcher", None),
    ):
        if callable(closer):
            try:
                closer()
            except Exception:  # noqa: BLE001 — cleanup best-effort
                continue
            return


__all__ = ["HSGQSnmpCollector"]
