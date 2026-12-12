"""Automatic ONU auto-naming poller (JOGO-MON).

Purpose
-------
Periodically find ONUs whose name is still a placeholder (``ONU<port>/<onu>``,
``ONT01/<xxx>``) or empty, resolve the subscriber name from the matching PPPoE
record (WAN MAC -> PPPoE active caller-id -> secret comment), rename the ONU
on the OLT, and save the OLT config once per cycle. This is the automated
version of the manual batch pipeline proven Nov 2026 (Bulus 876, Mirit 536,
Klaten 618 + 148, Ngabean 50, Wanglu 5 renames, all saves code 1).
Static-IP customers (no PPPoE) are resolved as a FALLBACK, only when PPPoE
finds nothing: WAN MAC -> /ip arp MAC -> IP -> /queue simple target IP ->
queue name (see ``auto_naming_static_ip_fetch.py``).

Safety rules (non-negotiable, encoded below — see SAFETY in the code)
-----------------------------------------------------------------------
1. ONLY rename ONUs whose current DB name is a placeholder or empty.
   NEVER overwrite a real subscriber name.
2. ONLY attempt ONUs currently ONLINE in the DB. Offline renames fail on
   HSGQ (the web config GET returns fec_mode=None) and are refused.
3. ONLY rename on a single, unambiguous, high-confidence match (WAN MAC ->
   exactly one PPPoE secret -> a name, or WAN MAC -> exactly one ARP IP ->
   exactly one /32 queue -> a name for static IP). Excluded: multi-user
   WAN MACs (XPON sticks), no-comment secrets, ONUs absent from the PON
   MAC table, same-name collisions (first kept, second skipped),
   ambiguous LCI (one WAN MAC = last-caller-id of two secrets), a WAN MAC
   mapping to 2+ ARP IPs, an IP targeted by 2+ queues, queues whose
   target is not a /32 (subnets, <pppoe-...> interfaces, empty).
4. MAX 5 renames per OLT per cycle (configurable), short pace between
   renames (the devices are slow, ~15 s per rename on some). Then save
   ONCE per OLT if >= 1 rename succeeded.
5. SRATEN (10.0.1.22, "OLT DIST SRATEN-KALIKOTES-NGINGAS") is EXCLUDED
   entirely: its save is broken (code 1013, seg-fail file) and its saved
   config is EMPTY. DO NOT rename and DO NOT attempt a save on Sraten.
6. If a save fails on any OLT (e.g. code 1013), STOP attempting saves on
   that OLT, record the OLT as auto-naming-disabled (state file, survives
   restarts), log it loudly, and keep working on the other OLTs. NEVER
   retry a failed save blindly. A save-broken OLT is skipped entirely in
   later cycles (no renames either — names would not persist).
7. If a rename fails (non-1 code, timeout, bad fec), log it and move on;
   do not retry in the same cycle. 3 consecutive failures on one OLT
   stops that OLT's batch (systemic issue).
8. Everything is logged: per-cycle per-OLT counts (renamed,
   skipped-by-reason, errors) and per-ONU decisions, via the standard
   ``logging`` module (logger ``app.services.auto_naming``).

How the matching works (proven pipeline, not reinvented)
--------------------------------------------------------
- WAN MAC source (HSGQ): web ``GET /pon_mac_table`` (x-token login).
  Fallback when it 404s: CLI ``show mac-address epon all`` via SSH.
  JL04-L3: web ``macinfo.html`` (HTTPS, form login). Wanglu V1600D-MINI
  (.42): WAN MAC = registration MAC + 5 in the last octet (validated
  by the LCI T1 check). HIOSO: web ``GET /oltMacFdb.asp`` (Basic Auth)
  — the learned-MAC (FDB) table, ``ONU_<pon>:<onu>`` -> MACs, NNI rows
  excluded (proven 30 Nov 2026: 19/25 learned MACs match live PPPoE
  caller-ids; T1 19/0, LCI trusted). G02ID and C-Data expose NO WAN MAC
  anywhere — those OLTs are skipped (cannot match).
- PPPoE source: MikroTik RouterOS API ``/ppp/active`` (caller-id = WAN
  MAC) and ``/ppp/secret`` (comment -> name = part before the first
  ``/``). The backend (user ``jogomon``) CANNOT read the router
  credentials (``/home/fams/mikrotik-telegram-alarm/routers.json`` is
  fams-only), so the poller reads PPPoE **snapshot JSON files** written
  by a small fams-side fetcher (see ``auto_naming_ppp_fetch.py``):
  ``<ppp_dir>/ppp-<region>.json`` with ``{"secrets": [...], "active":
  [...], "fetched_at": ...}``. Snapshots older than
  ``AUTO_NAMING_PPP_MAX_AGE_SECONDS`` (default 900) are treated as
  stale and the OLT is skipped (fail closed, logged).
- LCI (last-caller-id): resolves an ONLINE ONU that has no *active*
  PPPoE session, but ONLY after the T1 validation passes (for every
  ONU whose WAN MAC is known from the live PON table, the secret
  last-caller-id must equal that WAN MAC). LCI is never used to rename
  an offline ONU (rule 2).
- Static IP (fallback, PPPoE first): for an ONU with no PPPoE match at
  all, WAN MAC -> ``/ip/arp`` (MAC -> IP; passive, always available) ->
  ``/queue/simple`` (target IP -> queue name). Only queues where EVERY
  target is a /32 are used (PPPoE queues target ``<pppoe-...>``
  interfaces and subnet queues target /24s — both excluded). Queue
  names are cleaned (strip, drop parenthetical groups, collapse
  spaces) then passed through the same platform rules as PPPoE names.
  Snapshots ``<ppp_dir>/arp-<region>.json`` and
  ``<ppp_dir>/queue-<region>.json`` (fams fetcher
  ``auto_naming_static_ip_fetch.py``, every 15 min). A missing/stale
  static snapshot only disables the static-IP fallback for that region
  — PPPoE matching is unaffected (fail-closed per source, not per OLT).

Platform styles
---------------
- HSGQ: name UPPERCASE, cap 26 chars; onu_desc UPPERCASE, cap 64.
- JL04-L3: single-word underscore form, cap 32; no parentheses, no
  HTML entities, no quotes/backslashes/control chars (CLI rejects them).
- HIOSO: name UPPERCASE, cap 30 chars, spaces OK (proven); HTML
  entities are decoded first ("MUH RO&#039;IL" -> "MUH RO IL"); the
  chars ``' " \\ / < > , . ; #`` are stripped (replaced by a space)
  because the UI validator rejects them (server-side rejection
  unprobed); parenthetical groups are dropped ("WIDODO (KETUA RW)" ->
  "WIDODO"), like the queue-name cleaner.
- Ngawen (10.0.1.6): keeps its old truncate-16 style. The poller only
  ever touches placeholders there, so already-named ONUs are untouched.

Wiring (follow-up step, NOT done here)
--------------------------------------
This module is importable and self-contained but is NOT imported by
``scheduler.py`` yet (deliberately — the onboarding-wizard work is
still landing on the same repo). The follow-up step wires it in, e.g.
from ``run_polling_loop`` / a dedicated asyncio task in ``lifespan``::

    from app.services.auto_naming import run_auto_naming_cycle
    # every AUTO_NAMING_INTERVAL_MINUTES, in its own task:
    #   await asyncio.to_thread(asyncio.run, run_auto_naming_cycle(dry_run=False))
    # (the cycle does blocking device I/O, so run it off the event loop)

plus a fams-side cron refreshing the PPPoE snapshots every ~15 min,
a Settings UI toggle (which flips AUTO_NAMING_ENABLED), and enabling.
Live renames are refused unless ``AUTO_NAMING_ENABLED=true`` in the
environment — dry-run mode always works.

Env vars
--------
- AUTO_NAMING_ENABLED (default ``false``) — live renames need ``true``.
- AUTO_NAMING_HIOSO_ENABLED (default ``false``) — HIOSO live renames
  need ``true`` as well (separate pilot gate; the loop inherits the
  backend environment, so set it in the systemd drop-in to enable the
  HIOSO pilot). Dry-run always shows HIOSO candidates regardless.
- AUTO_NAMING_INTERVAL_MINUTES (default ``60``)
- AUTO_NAMING_MAX_PER_OLT (default ``5``)
- AUTO_NAMING_EXCLUDE_IPS (default ``""``) — comma-separated extra IPs
- AUTO_NAMING_PPP_DIR (default ``/tmp/olt-probe``)
- AUTO_NAMING_PPP_MAX_AGE_SECONDS (default ``900``)
- AUTO_NAMING_CACHE_PATH (default ``/tmp/olt-probe/wan-mac-cache.json``)
- AUTO_NAMING_STATE_PATH (default ``/tmp/olt-probe/auto-naming-state.json``)
- AUTO_NAMING_REPORT_DIR (default ``/tmp/olt-probe``)
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import html
import http.cookiejar
import json
import logging
import os
import re
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import paramiko
from sqlalchemy import select

from app.database import async_session, get_tenant_context, tenant_context
from app.models import DEFAULT_TENANT_ID, OLT, ONU, PON, AutoNamingAudit
from app.services.crypto import decrypt

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------


@dataclass
class AutoNamingSettings:
    enabled: bool = False
    # HIOSO live renames need their own opt-in (pilot gate). Dry-run
    # always shows HIOSO candidates regardless of this flag.
    hioso_enabled: bool = False
    interval_minutes: int = 60
    max_per_olt: int = 5
    exclude_ips: set[str] = field(default_factory=set)
    ppp_dir: str = "/tmp/olt-probe"
    ppp_max_age_seconds: int = 900
    cache_path: str = "/tmp/olt-probe/wan-mac-cache.json"
    state_path: str = "/tmp/olt-probe/auto-naming-state.json"
    report_dir: str = "/tmp/olt-probe"
    pace_seconds: float = 0.7


def get_settings() -> AutoNamingSettings:
    """Read poller config from the environment (defaults are safe)."""
    excl = {
        ip.strip()
        for ip in os.environ.get("AUTO_NAMING_EXCLUDE_IPS", "").split(",")
        if ip.strip()
    }
    return AutoNamingSettings(
        enabled=os.environ.get("AUTO_NAMING_ENABLED", "false").strip().lower()
        in ("1", "true", "yes", "on"),
        hioso_enabled=os.environ.get(
            "AUTO_NAMING_HIOSO_ENABLED", "false"
        ).strip().lower()
        in ("1", "true", "yes", "on"),
        interval_minutes=int(os.environ.get("AUTO_NAMING_INTERVAL_MINUTES", "60")),
        max_per_olt=int(os.environ.get("AUTO_NAMING_MAX_PER_OLT", "5")),
        exclude_ips=excl,
        ppp_dir=os.environ.get("AUTO_NAMING_PPP_DIR", "/tmp/olt-probe"),
        ppp_max_age_seconds=int(
            os.environ.get("AUTO_NAMING_PPP_MAX_AGE_SECONDS", "900")
        ),
        cache_path=os.environ.get(
            "AUTO_NAMING_CACHE_PATH", "/tmp/olt-probe/wan-mac-cache.json"
        ),
        state_path=os.environ.get(
            "AUTO_NAMING_STATE_PATH", "/tmp/olt-probe/auto-naming-state.json"
        ),
        report_dir=os.environ.get("AUTO_NAMING_REPORT_DIR", "/tmp/olt-probe"),
        pace_seconds=float(os.environ.get("AUTO_NAMING_PACE_SECONDS", "0.7")),
    )


# ---------------------------------------------------------------------------
# Constants — hard exclusions and platform knowledge
# ---------------------------------------------------------------------------

# SAFETY rule 5: Sraten's save is broken (code 1013, seg-fail file) and its
# saved config is EMPTY. Never rename, never save on Sraten.
SRATEN_IP = "10.0.1.22"
SRATEN_NAME = "OLT DIST SRATEN-KALIKOTES-NGINGAS"

# Ngawen keeps its old truncate-16 naming style (see SKILL.md).
NGAWEN_IP = "10.0.1.6"

# Wanglu V1600D-MINI: Telnet-only JL04-L3, no SSH, WAN MAC = reg MAC + 5.
JL04L3_MINI_IP = "10.0.1.42"

# Firmware substrings that mean "no WAN MAC anywhere" -> skip the OLT.
SKIP_FIRMWARE_SUBSTRINGS = ("G02ID",)
# Vendors with no WAN MAC anywhere -> skip the OLT.
SKIP_VENDORS = ("C-Data-FD1604S",)

# OLT IP prefix -> (region, PPPoE snapshot file, router key).
# The snapshot files are written by the fams-side fetcher
# (auto_naming_ppp_fetch.py) every ~15 minutes.
REGION_BY_PREFIX: dict[str, tuple[str, str, str]] = {
    "10.100.1.": ("bulus", "ppp-bulus.json", "RO.DIST-BULUSPESANTREN"),
    "10.101.1.": ("mirit", "ppp-mirit.json", "RO.MIRIT-KEBUMEN"),
    "10.0.1.": ("klaten", "ppp-klaten.json", "RO.DIST-CCR-Klaten"),
    "10.1.1.": ("kalikotes", "ppp-kalikotes.json", "RO.KALIKOTES"),
    "10.2.1.": ("gantiwarno", "ppp-gantiwarno.json", "RO.GANTIWARNO"),
    # 192.168.5.x is the Klaten management subnet (Pemuda area; the HIOSO
    # HA7304 at 192.168.5.6 sits there). Its customers' PPPoE sessions are
    # on the Klaten router, so it maps to the klaten snapshots.
    "192.168.5.": ("klaten", "ppp-klaten.json", "RO.DIST-CCR-Klaten"),
}

MAC_RE = re.compile(r"^([0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}$")
MAC_FIND_RE = re.compile(r"([0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5})")
# CLI `show mac-address epon all` row: "PON01  1  80:f1:a8:..." (digits may
# sit inside the token "PON01", so \b(\d+)\b does NOT match them).
CLI_PON_MAC_RE = re.compile(
    r"PON\s*(\d+)\s+(\d+)\s+([0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5})"
)
JL04L3_PORT_RE = re.compile(r"EPON0/(\d+):(\d+)")
# Chars the JL04-L3 CLI rejects in a description (proven on .18/.26).
JL04L3_UNSAFE_RE = re.compile(r'["\\\x00-\x1f\(\)]')

HSGQ_NAME_CAP = 26
HSGQ_DESC_CAP = 64
JL04L3_NAME_CAP = 32
NGAWEN_NAME_CAP = 16
HIOSO_NAME_CAP = 30
# Chars the HIOSO UI validator (isValidString, jslib/util.js) rejects in
# a name. The poller replaces them with a space (then collapses).
# Server-side rejection of these chars was NOT probed — clean them
# poller-side and never send them.
HIOSO_UNSAFE_RE = re.compile(r"""['"\\/<>,.;#]""")


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------


def is_placeholder(name: str | None) -> bool:
    """True when the DB name is empty or a device placeholder.

    Proven definition (skill): a name counts as named only when it is a
    real subscriber name. HSGQ placeholders look like ``ONU01/01``;
    G02ID placeholders look like ``ONT01/xxx``.
    """
    if not name:
        return True
    n = name.strip()
    if not n:
        return True
    # HIOSO uses "NA" for an unset name (the collector maps it to NULL,
    # but a literal "NA" in the DB is still unnamed).
    if n == "NA":
        return True
    if n.startswith("ONU") and "/" in n:
        return True
    if re.match(r"^ONT\d+/", n):
        return True
    return False


def customer_from_comment(comment: str | None) -> str | None:
    """Subscriber name = part of the PPPoE secret comment before '/' or '|'.

    Gantiwarno is the only region whose PPPoE comments use '|' as the
    separator (billing metadata follows, e.g. 'Name | TEMPO 22'); every
    other region uses '/'. Splitting on the first of either keeps the
    clean subscriber name and drops the billing suffix.
    """
    if not comment:
        return None
    name = re.split(r"[/|]", comment, maxsplit=1)[0].strip()
    return name or None


# Queue target must be a single host: "192.167.2.4/32". PPPoE queues target
# "<pppoe-...>" interfaces and infra queues target subnets — both excluded.
IP32_RE = re.compile(r"^(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})/32$")
# Infra/bypass queues (e.g. "00-BYPASS-DNS-ICMP") are never a customer.
QUEUE_BYPASS_RE = re.compile(r"^\d+[-_]BYPASS", re.IGNORECASE)
# Parenthetical groups in queue names ("Pak Supri (Bu Yuni PMT)") are
# dropped entirely — JL04-L3 rejects parentheses in a description.
QUEUE_PAREN_RE = re.compile(r"\([^)]*\)")


def customer_from_queue_name(name: str | None) -> str | None:
    """Subscriber name from a /queue simple name: strip, drop any
    parenthetical group, collapse whitespace. Returns None if empty."""
    if not name:
        return None
    cleaned = QUEUE_PAREN_RE.sub(" ", name)
    cleaned = " ".join(cleaned.split()).strip()
    return cleaned or None


def parse_queue_targets(target: str | None) -> list[str] | None:
    """IP list for a queue target, or None if the queue is not a
    single-customer queue (empty, subnet, <pppoe-...> interface, or a
    mix). Every comma-separated target must be a /32."""
    if not target:
        return None
    ips: list[str] = []
    for part in target.split(","):
        part = part.strip()
        m = IP32_RE.match(part)
        if not m:
            return None
        ips.append(m.group(1))
    return ips or None


def is_ascii(s: str) -> bool:
    return all(32 <= ord(ch) <= 126 for ch in s)


def status_str(value: Any) -> str:
    """Normalize a DB status (enum member, str, or None) to lowercase."""
    if value is None:
        return ""
    v = getattr(value, "value", value)
    return str(v).strip().lower()


def region_for_ip(ip: str) -> tuple[str, str, str] | None:
    """(region, snapshot filename, router key) for an OLT IP, or None."""
    for prefix, info in REGION_BY_PREFIX.items():
        if ip.startswith(prefix):
            return info
    return None


def is_jl04l3(firmware: str | None, vendor: str | None) -> bool:
    """True for JL04-L3-family OLTs (.18, .26, .42).

    Firmware strings seen: "JL04-L3 V2.03.76R_...", "V1601E04-DP V1.0.2R_...",
    "V1600D-MINI V1.01.51_...".
    """
    fw = (firmware or "").upper()
    return ("JL04" in fw) or fw.startswith("V1601") or fw.startswith("V1600D")


def is_jl04l3_mini(firmware: str | None) -> bool:
    """True for the Telnet-only V1600D-MINI (.42)."""
    return "V1600D" in (firmware or "").upper()


def is_hioso(firmware: str | None, vendor: str | None) -> bool:
    """True for HIOSO HA7304 OLTs (web-only, FDB WAN MACs, setOnu rename).

    The vendor field is authoritative (set at onboarding). The firmware
    check covers the proven model string "HA7304 V2.2.81 (20250623)".
    Other HA73xx models share the same web UI family and would match
    via the vendor field.
    """
    vendor_u = (vendor or "").upper()
    fw = (firmware or "").upper()
    return vendor_u == "HIOSO" or "HA7304" in fw


def target_for_customer(customer: str, platform: str) -> tuple[str, str, bool]:
    """(target_name, target_desc, truncated) for a subscriber name.

    platform: "hsgq" | "jl04l3" | "ngawen" | "hioso".
    - hsgq: UPPERCASE, name cap 26, desc cap 64.
    - jl04l3: single-word underscore form, cap 32 (name == desc).
    - ngawen: old style, name cap 16 (desc keeps comment case, cap 64).
    - hioso: UPPERCASE, cap 30, spaces OK (proven); HTML entities are
      decoded first ("MUH RO&#039;IL" -> "MUH RO IL"); parenthetical
      groups are dropped ("WIDODO (KETUA RW)" -> "WIDODO"); the chars
      the UI validator rejects (' " \\ / < > , . ; #) are replaced by a
      space and whitespace is collapsed (name == desc; setOnu has no desc).
    """
    # Polish #14 (sisa, 4 Des 2026): decode entitas HTML DULU — komentar
    # PPPoE sendiri menyimpan apostrof sebagai "&#039;" (mis. "Fina
    # Ni&#039;matun Kamilah"). Cabang hioso/vsol sudah meng-unescape;
    # cabang hsgq (default) tidak, sehingga nama yang ditulis ke perangkat
    # bisa membawa teks entitas. html.unescape di sini menutupi SEMUA
    # cabang (hsgq, jl04l3, ngawen) sekaligus.
    cust_u = html.unescape(customer).upper()
    if platform == "hioso":
        # Decode HTML entities FIRST (PPPoE comments can carry them, e.g.
        # "MUH RO&#039;IL" -> "MUH RO'IL"). Without this, the entity's
        # digits and "&" survive the cleaner and garble the name
        # ("MUH RO& 039 IL"). Then drop parenthetical groups (e.g.
        # "WIDODO (KETUA RW)" -> "WIDODO"), like the queue-name cleaner.
        # Then replace the UI-rejected chars with a space, collapse
        # whitespace, UPPERCASE, cap 30 (name == desc; setOnu has no desc).
        t = html.unescape(cust_u)
        t = QUEUE_PAREN_RE.sub(" ", t)
        t = " ".join(HIOSO_UNSAFE_RE.sub(" ", t).split())
        return (
            t[:HIOSO_NAME_CAP].rstrip(),
            t[:HIOSO_NAME_CAP].rstrip(),
            len(t) > HIOSO_NAME_CAP,
        )
    if platform == "jl04l3":
        t = cust_u.replace(" ", "_")[:JL04L3_NAME_CAP].rstrip("_")
        return t, t, len(cust_u.replace(" ", "_")) > JL04L3_NAME_CAP
    if platform == "ngawen":
        return (
            cust_u[:NGAWEN_NAME_CAP].rstrip(),
            customer[:HSGQ_DESC_CAP],
            len(cust_u) > NGAWEN_NAME_CAP,
        )
    return (
        cust_u[:HSGQ_NAME_CAP].rstrip(),
        cust_u[:HSGQ_DESC_CAP],
        len(cust_u) > HSGQ_NAME_CAP,
    )


def regmac_plus5(mac: str) -> str | None:
    """Registration MAC + 5 in the last octet (Wanglu .42 WAN MAC rule)."""
    m = MAC_RE.match((mac or "").strip())
    if not m:
        return None
    parts = mac.strip().lower().split(":")
    try:
        last = (int(parts[-1], 16) + 5) % 256
    except ValueError:
        return None
    parts[-1] = "%02x" % last
    return ":".join(parts)


def clean_cli_output(raw: bytes) -> str:
    """Strip backspaces / NULs from raw CLI captures (proven helper)."""
    s = raw.decode("utf-8", "replace")
    out: list[str] = []
    for ch in s:
        if ch == "\x08":
            if out:
                out.pop()
        elif ch == "\x00":
            continue
        else:
            out.append(ch)
    return "".join(out)

# ---------------------------------------------------------------------------
# HSGQ web API client (proven by barat_batch.py / mirit_batch_fase1_fase2.py)
# ---------------------------------------------------------------------------


def _http_req(
    method: str, url: str, body: dict | None = None, token: str | None = None,
    timeout: int = 60,
) -> tuple[int | None, dict, bytes]:
    """One HTTP request; returns (status, headers-lowercased, raw body).

    Handles gzip bodies. Never logs or returns credentials.
    """
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"}
    if token:
        headers["X-Token"] = token
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            if raw[:2] == b"\x1f\x8b":
                raw = gzip.decompress(raw)
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, raw
    except urllib.error.HTTPError as e:
        raw = e.read()
        if raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        return e.code, {k.lower(): v for k, v in e.headers.items()}, raw
    except Exception as e:  # noqa: BLE001 — connection errors are data, not crashes
        return None, {}, ("ERROR %s: %s" % (type(e).__name__, e)).encode()


def _jload(raw: bytes) -> dict:
    try:
        return json.loads(raw)
    except Exception:
        return {"_raw": raw[:300].decode("utf-8", "replace")}


class HsgqWeb:
    """HSGQ web API session: login (x-token) + calls with one re-login."""

    def __init__(self, host: str, creds: list[tuple[str, str, str]]):
        self.base = "http://%s" % host
        self.host = host
        self.creds = creds  # [(label, user, password), ...] — never logged
        self.token: str | None = None

    def login(self) -> bool:
        for _label, user, pw in self.creds:
            key = hashlib.md5(("%s:%s" % (user, pw)).encode()).hexdigest()
            val = base64.b64encode(pw.encode()).decode()
            body = {
                "method": "set",
                "param": {
                    "name": user,
                    "key": key,
                    "value": val,
                    "captcha_v": "",
                    "captcha_f": "",
                },
            }
            _st, hd, raw = _http_req(
                "POST", self.base + "/userlogin?form=login", body, timeout=20
            )
            j = _jload(raw)
            if j.get("code") == 1 and "x-token" in hd:
                self.token = hd["x-token"]
                return True
        return False

    @staticmethod
    def _looks_like_auth_error(status: int | None, j: dict) -> bool:
        if status in (401, 403):
            return True
        if isinstance(j, dict) and j.get("code") == 0:
            msg = str(j.get("message", "")).lower()
            if any(w in msg for w in ("token", "login", "expired", "unauthorized")):
                return True
        return False

    def call(
        self, method: str, path: str, body: dict | None = None,
        allow_relogin: bool = True, timeout: int = 60,
    ) -> tuple[int | None, dict, bytes]:
        st, _hd, raw = _http_req(
            method, self.base + path, body, self.token, timeout=timeout
        )
        j = _jload(raw)
        if allow_relogin and self._looks_like_auth_error(st, j):
            if self.login():
                st, _hd, raw = _http_req(
                    method, self.base + path, body, self.token, timeout=timeout
                )
                j = _jload(raw)
        return st, j, raw


# ---------------------------------------------------------------------------
# WAN MAC fetchers (read-only)
# ---------------------------------------------------------------------------


def fetch_wan_macs_hsgq_web(web: HsgqWeb) -> tuple[dict, str | None]:
    """GET /pon_mac_table -> {(port, onu): [mac, ...]}.

    Returns (mapping, error). A 404 means this firmware genuinely has no
    /pon_mac_table (V3.5.9ID, XE04ID V3.5.3ID, E04R V3.2.0C) — the caller
    then falls back to the CLI. A transient 404 also happens; the caller
    retries once after a re-login (handled inside web.call).
    """
    ms = int(time.time() * 1000)
    _st, j, _raw = web.call(
        "GET", "/pon_mac_table?t=%d" % ms, timeout=20
    )
    if not isinstance(j, dict):
        return {}, "pon_mac_table: non-JSON response"
    rows = j.get("data", [])
    if not isinstance(rows, list):
        return {}, "pon_mac_table: unexpected data shape %r" % (str(j)[:150],)
    by_onu: dict[tuple[int, int], list[str]] = defaultdict(list)
    for e in rows:
        mac = str(e.get("macaddr") or e.get("mac") or e.get("mac_address") or "").lower()
        p, o = e.get("port_id", e.get("port")), e.get("onu_id", e.get("onu"))
        if MAC_RE.match(mac) and p is not None and o is not None:
            by_onu[(int(p), int(o))].append(mac)
    return dict(by_onu), None


def _parse_cli_mac_table(raw: str) -> dict[tuple[int, int], list[str]]:
    """Parse `show mac-address epon all` output -> {(port, onu): [macs]}.

    Tries the strict ``PON<port> <onu> <MAC>`` pattern first (the digits
    can sit inside the token ``PON01``, so ``\\b(\\d+)\\b`` does not match
    them); falls back to "last two numbers before the MAC" (proven on
    .50/.54).
    """
    by_onu: dict[tuple[int, int], list[str]] = defaultdict(list)
    for line in raw.splitlines():
        m = CLI_PON_MAC_RE.search(line)
        if m:
            by_onu[(int(m.group(1)), int(m.group(2)))].append(
                m.group(3).lower()
            )
            continue
        mm = MAC_FIND_RE.search(line)
        if not mm:
            continue
        nums = re.findall(r"\b(\d+)\b", line[: mm.start()])
        if len(nums) >= 2:
            by_onu[(int(nums[-2]), int(nums[-1]))].append(mm.group(1).lower())
    # dedupe per ONU, keep order
    return {
        k: sorted(set(v)) for k, v in by_onu.items()
    }


def fetch_wan_macs_hsgq_cli(host: str, user: str, pw: str) -> tuple[dict, str | None]:
    """SSH CLI fallback: `show mac-address epon all` (read-only).

    HSGQ SSH login goes straight to the ``>`` prompt on most firmwares;
    some (XE04ID/E04R) need an interactive login inside the shell. Both
    are handled. Returns (mapping, error).
    """
    try:
        c = paramiko.SSHClient()
        c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        conn_kw: dict[str, Any] = {
            "username": user,
            "timeout": 15,
            "look_for_keys": False,
            "allow_agent": False,
        }
        conn_kw["password"] = pw
        c.connect(host, port=22, **conn_kw)
        ch = c.invoke_shell(width=512, height=2000)
        ch.settimeout(20)
        buf = b""

        def read_idle(idle: float = 1.5, deadline: float = 20.0) -> str:
            nonlocal buf
            out = b""
            end = time.time() + deadline
            last = time.time()
            while time.time() < end:
                try:
                    d = ch.recv(65536)
                except Exception:
                    d = b""
                if d:
                    out += d
                    last = time.time()
                    if b"--More--" in d:
                        ch.send(b" ")
                else:
                    if time.time() - last > idle:
                        break
                    time.sleep(0.2)
            if buf:
                out += buf
                buf = b""
            return clean_cli_output(out)

        read_idle(2, 10)
        # interactive login if the shell asks for it
        ch.send((user + "\r\n").encode())
        time.sleep(1)
        out = read_idle(1, 8)
        if "password" in out.lower():
            ch.send((pw + "\r\n").encode())
            read_idle(2, 10)
        ch.send(b"enable\r\n")
        out = read_idle(1, 8)
        if "password" in out.lower():
            ch.send((pw + "\r\n").encode())
            read_idle(2, 10)
        ch.send(b"configure\r\n")
        read_idle(1, 8)
        ch.send(b"show mac-address epon all\r\n")
        raw = read_idle(3, 60)
        ch.close()
        c.close()
        mapping = _parse_cli_mac_table(raw)
        if not mapping:
            return {}, "cli: 0 MAC rows parsed (raw %d chars)" % len(raw)
        return mapping, None
    except Exception as e:  # noqa: BLE001 — device errors are data
        return {}, "cli: %s: %s" % (type(e).__name__, e)


def fetch_wan_macs_jl04l3(host: str, user: str, pw: str) -> tuple[dict, str | None]:
    """JL04-L3 web ``macinfo.html`` (HTTPS, self-signed) -> {(port, onu): [mac]}.

    Login is a form POST to ``/action/main.html`` {user, pass, who=100}.
    Rows carry ``EPON0/<port>:<onu>`` with a MAC nearby. Returns (mapping,
    error).
    """
    try:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        cj = http.cookiejar.CookieJar()
        op = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(cj),
            urllib.request.HTTPSHandler(context=ctx),
        )

        def post(url: str, fields: dict) -> tuple[int, bytes]:
            data = urllib.parse.urlencode(fields).encode()
            req = urllib.request.Request(
                url, data=data, method="POST",
                headers={
                    "Content-Type": "application/x-www-form-urlencoded",
                    "User-Agent": "Mozilla/5.0",
                },
            )
            with op.open(req, timeout=30) as r:
                return r.status, r.read()

        def get(url: str) -> tuple[int, bytes]:
            req = urllib.request.Request(
                url, headers={"User-Agent": "Mozilla/5.0"}
            )
            with op.open(req, timeout=30) as r:
                return r.status, r.read()

        st, _ = post(
            "https://%s/action/main.html" % host,
            {"user": user, "pass": pw, "who": "100"},
        )
        if st != 200:
            return {}, "macinfo: login HTTP %s" % st
        st, body = get("https://%s/action/macinfo.html" % host)
        if st != 200:
            return {}, "macinfo: GET HTTP %s" % st
        html = body.decode("utf-8", "replace")
        seen: dict[tuple[int, int], str] = {}
        for m in JL04L3_PORT_RE.finditer(html):
            port, onu = int(m.group(1)), int(m.group(2))
            seg = html[max(0, m.start() - 400): m.end() + 400]
            macs = MAC_FIND_RE.findall(seg)
            if macs:
                seen.setdefault((port, onu), macs[0].lower())
        mapping = {(p, o): [mac] for (p, o), mac in seen.items()}
        if not mapping:
            return {}, "macinfo: 0 rows parsed (%d bytes)" % len(html)
        return mapping, None
    except Exception as e:  # noqa: BLE001 — device errors are data
        return {}, "macinfo: %s: %s" % (type(e).__name__, e)


def wan_macs_from_regmac_plus5(db_rows: list[dict]) -> dict[tuple[int, int], list[str]]:
    """Wanglu .42 rule: WAN MAC = registration MAC + 5 in the last octet.

    The registration MAC lives in the DB ``serial_number``. T1 validation
    (in compute()) still checks these against PPPoE last-caller-id before
    any LCI match is trusted.
    """
    mapping: dict[tuple[int, int], list[str]] = {}
    for r in db_rows:
        reg = (r.get("serial_number") or "").strip().lower()
        wan = regmac_plus5(reg)
        if wan:
            mapping[(int(r["port"]), int(r["onu_id"]))] = [wan]
    return mapping


# ---------------------------------------------------------------------------
# PPPoE snapshots (written by the fams-side fetcher, read by the poller)
# ---------------------------------------------------------------------------


def load_ppp_snapshot(
    ppp_dir: str, filename: str, max_age_seconds: int
) -> tuple[dict | None, str | None]:
    """Load one PPPoE snapshot JSON; returns (data, error).

    The file must be fresh (age <= max_age_seconds) — stale PPPoE data
    would rename ONUs to the wrong subscriber. Missing or stale files
    fail closed: the OLT is skipped, never guessed.
    """
    path = os.path.join(ppp_dir, filename)
    try:
        st = os.stat(path)
    except FileNotFoundError:
        return None, "ppp snapshot missing: %s" % path
    except OSError as e:
        return None, "ppp snapshot unreadable: %s" % e
    age = time.time() - st.st_mtime
    if age > max_age_seconds:
        return None, "ppp snapshot stale: %s (age %.0fs > %ds)" % (
            filename, age, max_age_seconds,
        )
    try:
        with open(path) as f:
            data = json.load(f)
    except Exception as e:  # noqa: BLE001
        return None, "ppp snapshot corrupt: %s" % e
    if not isinstance(data, dict) or "secrets" not in data or "active" not in data:
        return None, "ppp snapshot bad shape: %s" % filename
    return data, None


def build_ppp_indexes(secrets: list, active: list) -> dict:
    """Indexes the pilot scripts use: active by WAN MAC, LCI by MAC."""
    act_by_mac: dict[str, list[dict]] = defaultdict(list)
    for a in active:
        cid = (a.get("caller-id") or "").strip().lower()
        if MAC_RE.match(cid):
            act_by_mac[cid].append(a)
    lci_by_mac: dict[str, list[str]] = defaultdict(list)
    for s in secrets:
        last = (s.get("last-caller-id") or "").strip().lower()
        if MAC_RE.match(last):
            lci_by_mac[last].append(s["name"])
    sec_by_name = {s["name"]: s for s in secrets}
    return {
        "act_by_mac": dict(act_by_mac),
        "lci_by_mac": dict(lci_by_mac),
        "sec_by_name": sec_by_name,
    }


def load_static_snapshots(
    ppp_dir: str, region: str, max_age_seconds: int
) -> tuple[list | None, list | None, str | None]:
    """Load one region's ARP + queue snapshots; returns (arp, queues, error).

    Unlike the PPPoE snapshot, a missing/stale static snapshot is NOT
    fatal: it only disables the static-IP fallback for that region
    (PPPoE matching proceeds normally). The caller logs the error.
    """
    out: list = []
    for kind in ("arp", "queue"):
        filename = "%s-%s.json" % (kind, region)
        path = os.path.join(ppp_dir, filename)
        try:
            st = os.stat(path)
        except FileNotFoundError:
            return None, None, "static %s snapshot missing: %s" % (kind, path)
        except OSError as e:
            return None, None, "static %s snapshot unreadable: %s" % (kind, e)
        age = time.time() - st.st_mtime
        if age > max_age_seconds:
            return None, None, "static %s snapshot stale: %s (age %.0fs > %ds)" % (
                kind, filename, age, max_age_seconds,
            )
        try:
            with open(path) as f:
                data = json.load(f)
        except Exception as e:  # noqa: BLE001
            return None, None, "static %s snapshot corrupt: %s" % (kind, e)
        key = "arp" if kind == "arp" else "queues"
        if not isinstance(data, dict) or key not in data:
            return None, None, "static %s snapshot bad shape: %s" % (kind, filename)
        out.append(data[key])
    return out[0], out[1], None


def build_static_indexes(arp: list, queues: list) -> dict:
    """Indexes for the static-IP chain: MAC -> IPs, IP -> queue names.

    Rules (encoded, fail-closed):
    - ARP entries with no/invalid MAC are skipped (cannot match).
    - A queue is usable only when it is not disabled, its name is not a
      bypass/infra name, its name cleans to non-empty, and EVERY target
      is a /32 (PPPoE queues target <pppoe-...> interfaces, infra queues
      target subnets — both excluded).
    - An IP targeted by 2+ different queues is ambiguous (kept in the
      index; the matcher skips it). Same for a MAC mapping to 2+ IPs.
    """
    mac_to_ips: dict[str, list[str]] = defaultdict(list)
    arp_with_mac = arp_no_mac = 0
    for a in arp:
        mac = (a.get("mac-address") or "").strip().lower()
        ip = (a.get("address") or "").strip()
        if not MAC_RE.match(mac) or not ip:
            arp_no_mac += 1
            continue
        arp_with_mac += 1
        if ip not in mac_to_ips[mac]:
            mac_to_ips[mac].append(ip)
    ip_to_names: dict[str, list[str]] = defaultdict(list)
    stats = {
        "queues_total": len(queues),
        "queues_usable": 0,
        "queues_skipped_disabled": 0,
        "queues_skipped_bypass": 0,
        "queues_skipped_target": 0,
        "queues_skipped_empty_name": 0,
    }
    for q in queues:
        if str(q.get("disabled", "")).strip().lower() == "true":
            stats["queues_skipped_disabled"] += 1
            continue
        raw_name = q.get("name") or ""
        if QUEUE_BYPASS_RE.match(raw_name.strip()):
            stats["queues_skipped_bypass"] += 1
            continue
        cust = customer_from_queue_name(raw_name)
        if not cust:
            stats["queues_skipped_empty_name"] += 1
            continue
        ips = parse_queue_targets(q.get("target") or "")
        if ips is None:
            stats["queues_skipped_target"] += 1
            continue
        stats["queues_usable"] += 1
        for ip in ips:
            if cust not in ip_to_names[ip]:
                ip_to_names[ip].append(cust)
    return {
        "mac_to_ips": {k: sorted(v) for k, v in mac_to_ips.items()},
        "ip_to_names": {k: sorted(v) for k, v in ip_to_names.items()},
        "arp_with_mac": arp_with_mac,
        "arp_no_mac": arp_no_mac,
        "ip_multi_queue": sum(1 for v in ip_to_names.values() if len(v) > 1),
        "mac_multi_ip": sum(1 for v in mac_to_ips.values() if len(v) > 1),
        **stats,
    }

# ---------------------------------------------------------------------------
# Classifier — the proven pilot logic, adapted for the poller
# ---------------------------------------------------------------------------


def compute_matches(
    host: str,
    label: str,
    wan_macs: dict[tuple[int, int], list[str]],
    db_rows: list[dict],
    secrets: list,
    active: list,
    cache: dict,
    platform: str,
    static_idx: dict | None = None,
) -> dict:
    """Classify every ONU on one OLT; returns the pilot-style result dict.

    Statuses (same vocabulary as the manual pilots):
    - candidate: live PPPoE match, name resolved, no collision.
    - candidate-lci: resolved via last-caller-id (online ONU with no
      active session; T1-validated). The poller only renames ONLINE
      ONUs, so an LCI candidate is only ever used when the ONU is online.
    - candidate-static: resolved via the static-IP fallback (WAN MAC ->
      ARP IP -> /32 queue name). Only for ONUs with NO PPPoE match at
      all (PPPoE first, static second). static_idx=None disables it.
    - multi-user: one WAN MAC serves >1 PPPoE user (XPON stick) — skip.
    - no-pppoe-match / no-secret / no-comment / non-ascii — skip.
    - not-in-mac-table: ONU absent from the live PON table — skip
      (its WAN MAC is unknown, except via the cache for LCI).
    - skip-collision-same-name: two ONUs would get the same name —
      first kept, later ones skipped.
    Priority when two sources claim the same name: live PPPoE >
    LCI > static-IP. The cache (WAN MAC cache,
    ``<olt-ip>|<port>|<onu>|<mac>`` keys) is extended with every new
    live MAC and returned via ``cache_new_keys``; the caller persists
    it (best-effort).
    """
    idx = build_ppp_indexes(secrets, active)
    act_by_mac = idx["act_by_mac"]
    lci_by_mac = idx["lci_by_mac"]
    sec_by_name = idx["sec_by_name"]

    by_onu: dict[tuple[int, int], list[str]] = {}
    for key, macs in wan_macs.items():
        good = sorted({m.lower() for m in macs if MAC_RE.match(m)})
        if good:
            by_onu[key] = good
    db_by_onu = {(r["port"], r["onu_id"]): r for r in db_rows}

    new_keys = 0
    for (p, o), macs in by_onu.items():
        for mac in macs:
            k = "%s|%d|%d|%s" % (host, p, o, mac)
            if k not in cache:
                cache[k] = True
                new_keys += 1

    # T1 validation: for ONUs whose WAN MAC is known from the live table,
    # the secret last-caller-id must equal that WAN MAC. If T1 is bad,
    # LCI is untrusted for this OLT (but live matches still stand).
    t1_ok = t1_bad = 0
    for (p, o), macs in by_onu.items():
        for mac in macs:
            owners = lci_by_mac.get(mac, [])
            users = [a["name"] for a in act_by_mac.get(mac, [])]
            if users:
                if set(users) <= set(owners):
                    t1_ok += 1
                else:
                    t1_bad += 1
    t1_trusted = t1_bad == 0

    results: list[dict] = []
    for key in sorted(set(list(by_onu.keys()) + list(db_by_onu.keys()))):
        p, o = key
        dbrec = db_by_onu.get(key) or {}
        rec: dict[str, Any] = {
            "port_id": p,
            "onu_id": o,
            "slot": dbrec.get("slot", 0),
            "db_name": dbrec.get("name"),
            "db_status": status_str(dbrec.get("status")),
            "serial_number": dbrec.get("serial_number"),
        }
        if key not in by_onu:
            rec["status"] = "not-in-mac-table"
            results.append(rec)
            continue
        macs = by_onu[key]
        rec["wan_macs"] = macs
        users: set[str] = set()
        for m in macs:
            for a in act_by_mac.get(m, []):
                users.add(a["name"])
        if not users:
            rec["status"] = "no-pppoe-match"
            results.append(rec)
            continue
        if len(users) > 1:
            rec["status"] = "multi-user"
            rec["users"] = sorted(users)
            results.append(rec)
            continue
        user = next(iter(users))
        rec["user"] = user
        sec = sec_by_name.get(user)
        if not sec:
            rec["status"] = "no-secret"
            results.append(rec)
            continue
        cust = customer_from_comment(sec.get("comment") or "")
        if not cust:
            rec["status"] = "no-comment"
            results.append(rec)
            continue
        rec["customer"] = cust
        rec["customer_upper"] = cust.upper()
        t_name, t_desc, trunc = target_for_customer(cust, platform)
        rec["target_name"] = t_name
        rec["target_desc"] = t_desc
        rec["truncated"] = trunc
        if platform == "jl04l3" and JL04L3_UNSAFE_RE.search(t_name):
            rec["status"] = "skip-unsafe-chars"
            results.append(rec)
            continue
        if not t_name:
            # The platform cleaner stripped every char (e.g. a HIOSO
            # name made only of rejected chars) — nothing safe to send.
            rec["status"] = "skip-empty-name"
            results.append(rec)
            continue
        if not is_ascii(t_name) or not is_ascii(t_desc):
            rec["status"] = "non-ascii"
            results.append(rec)
            continue
        rec["status"] = "candidate"
        results.append(rec)

    # Collision dedup (live candidates): first kept, later ones skipped.
    groups: dict[str, list[dict]] = defaultdict(list)
    for r in results:
        if r["status"] == "candidate":
            groups[r["target_name"]].append(r)
    for name, g in groups.items():
        if len(g) > 1:
            for x in g:
                x["collision"] = True
            for x in g[1:]:
                x["status"] = "skip-collision-same-name"

    # LCI extension for the unresolved ones (only when T1 trusts it).
    lci_resolved = lci_ambiguous = lci_unresolved = 0
    if t1_trusted:
        for r in results:
            if r["status"] not in ("no-pppoe-match", "not-in-mac-table"):
                continue
            p, o = r["port_id"], r["onu_id"]
            macs = r.get("wan_macs") or sorted(
                {
                    k.split("|")[3]
                    for k in cache
                    if k.startswith("%s|%d|%d|" % (host, p, o))
                }
            )
            resolved_user = None
            ambiguous = False
            for mac in macs:
                owners = lci_by_mac.get(mac, [])
                if len(owners) == 1:
                    if resolved_user is None:
                        resolved_user = owners[0]
                    elif resolved_user != owners[0]:
                        ambiguous = True
                elif len(owners) > 1:
                    ambiguous = True
            if ambiguous:
                lci_ambiguous += 1
                r["lci"] = "ambiguous"
                continue
            if resolved_user:
                sec = sec_by_name.get(resolved_user)
                cust = customer_from_comment(sec.get("comment") or "") if sec else None
                if cust:
                    t_name, t_desc, trunc = target_for_customer(cust, platform)
                    if platform == "jl04l3" and JL04L3_UNSAFE_RE.search(t_name):
                        r["lci"] = "unsafe-chars"
                        lci_unresolved += 1
                        continue
                    if not t_name:
                        r["lci"] = "empty-name"
                        lci_unresolved += 1
                        continue
                    if not is_ascii(t_name) or not is_ascii(t_desc):
                        r["lci"] = "non-ascii"
                        lci_unresolved += 1
                        continue
                    r["lci_user"] = resolved_user
                    r["lci_customer"] = cust
                    r["target_name"] = t_name
                    r["target_desc"] = t_desc
                    r["truncated"] = trunc
                    r["status"] = "candidate-lci"
                    lci_resolved += 1
                else:
                    r["lci"] = "no-comment"
                    lci_unresolved += 1
            else:
                # T4-style: try the registration MAC (rarely matches).
                reg = (r.get("serial_number") or "").lower()
                owners = lci_by_mac.get(reg, []) if MAC_RE.match(reg or "") else []
                if len(owners) == 1:
                    sec = sec_by_name.get(owners[0])
                    cust = (
                        customer_from_comment(sec.get("comment") or "")
                        if sec
                        else None
                    )
                    if cust:
                        t_name, t_desc, trunc = target_for_customer(
                            cust, platform
                        )
                        r["lci_user"] = owners[0]
                        r["lci_customer"] = cust
                        r["lci_via"] = "reg-mac"
                        r["target_name"] = t_name
                        r["target_desc"] = t_desc
                        r["truncated"] = trunc
                        r["status"] = "candidate-lci"
                        lci_resolved += 1
                        continue
                r["lci"] = "no-match"
                lci_unresolved += 1
    else:
        for r in results:
            if r["status"] in ("no-pppoe-match", "not-in-mac-table"):
                r["lci"] = "t1-untrusted"
                lci_unresolved += 1

    # Static-IP fallback (PPPoE first): only for ONUs with NO PPPoE match
    # at all. Chain: WAN MAC -> ARP IP -> /32 queue name. Independent of
    # T1 (ARP + queue carry no PPPoE signal), so it runs even when LCI
    # was untrusted. static_idx=None disables it (snapshots unavailable).
    static_resolved = static_ambiguous = static_unresolved = 0
    static_unavailable = static_idx is None
    if static_idx is not None:
        mac_to_ips = static_idx["mac_to_ips"]
        ip_to_names = static_idx["ip_to_names"]
        for r in results:
            if r["status"] not in ("no-pppoe-match", "not-in-mac-table"):
                continue
            p, o = r["port_id"], r["onu_id"]
            macs = r.get("wan_macs") or sorted(
                {
                    k.split("|")[3]
                    for k in cache
                    if k.startswith("%s|%d|%d|" % (host, p, o))
                }
            )
            # WAN MAC -> IPs (a MAC mapping to 2+ IPs is ambiguous).
            ips: set[str] = set()
            mac_ambiguous = False
            used_mac = None
            for mac in macs:
                hit = mac_to_ips.get(mac, [])
                if len(hit) > 1:
                    mac_ambiguous = True
                    break
                if len(hit) == 1:
                    ips.add(hit[0])
                    used_mac = mac
            if mac_ambiguous:
                r["static"] = "mac-multi-ip"
                static_ambiguous += 1
                continue
            if len(ips) > 1:
                r["static"] = "multi-ip"
                static_ambiguous += 1
                continue
            if not ips:
                r["static"] = "no-arp"
                static_unresolved += 1
                continue
            ip = next(iter(ips))
            names = ip_to_names.get(ip, [])
            if len(names) > 1:
                r["static"] = "multi-queue"
                static_ambiguous += 1
                continue
            if not names:
                r["static"] = "no-queue"
                static_unresolved += 1
                continue
            cust = customer_from_queue_name(names[0])
            if not cust:
                r["static"] = "empty-name"
                static_unresolved += 1
                continue
            t_name, t_desc, trunc = target_for_customer(cust, platform)
            if platform == "jl04l3" and JL04L3_UNSAFE_RE.search(t_name):
                r["static"] = "unsafe-chars"
                static_unresolved += 1
                continue
            if not t_name:
                r["static"] = "empty-name"
                static_unresolved += 1
                continue
            if not is_ascii(t_name) or not is_ascii(t_desc):
                r["static"] = "non-ascii"
                static_unresolved += 1
                continue
            r["static_ip"] = ip
            r["static_mac"] = used_mac
            r["queue_name"] = names[0]
            r["customer"] = cust
            r["target_name"] = t_name
            r["target_desc"] = t_desc
            r["truncated"] = trunc
            r["status"] = "candidate-static"
            static_resolved += 1

    # Collision dedup again, now including LCI + static candidates
    # (priority: live PPPoE > LCI > static-IP).
    _prio = {"candidate": 0, "candidate-lci": 1, "candidate-static": 2}
    all_cands = [r for r in results if r["status"] in _prio]
    groups2: dict[str, list[dict]] = defaultdict(list)
    for r in all_cands:
        groups2[r["target_name"]].append(r)
    for name, g in groups2.items():
        if len(g) > 1:
            gs = sorted(
                g,
                key=lambda x: (
                    _prio[x["status"]],
                    x["port_id"],
                    x["onu_id"],
                ),
            )
            for x in gs:
                x["collision"] = True
            for x in gs[1:]:
                x["status"] = "skip-collision-same-name"
    all_cands = [r for r in results if r["status"] in _prio]

    return {
        "host": host,
        "label": label,
        "mac_table_rows": sum(len(v) for v in by_onu.values()),
        "mac_table_distinct_onu": len(by_onu),
        "db_rows": len(db_rows),
        "cache_new_keys": new_keys,
        "t1": {"ok": t1_ok, "bad": t1_bad, "trusted": t1_trusted},
        "lci": {
            "resolved": lci_resolved,
            "ambiguous": lci_ambiguous,
            "unresolved": lci_unresolved,
        },
        "static": {
            "resolved": static_resolved,
            "ambiguous": static_ambiguous,
            "unresolved": static_unresolved,
            "unavailable": static_unavailable,
        },
        "classification": dict(Counter(r["status"] for r in results)),
        "candidates": len(all_cands),
        "truncated": sum(1 for r in all_cands if r.get("truncated")),
        "results": results,
    }


def poller_eligible(results: list[dict]) -> list[dict]:
    """The poller's rename list: candidate/LCI/static + placeholder + ONLINE.

    This is where safety rules 1-3 are enforced. Everything else is
    reported as skipped (by reason) and never touched.
    """
    out = []
    for r in results:
        if r["status"] not in ("candidate", "candidate-lci", "candidate-static"):
            continue
        if not is_placeholder(r.get("db_name")):
            continue
        if r.get("db_status") != "online":
            continue
        out.append(r)
    out.sort(key=lambda x: (x["port_id"], x["onu_id"]))
    return out


# ---------------------------------------------------------------------------
# Rename + save paths (adapted from the proven batch scripts)
# ---------------------------------------------------------------------------


def rename_hsgq(
    web: HsgqWeb, port: int, onu: int, target_name: str, target_desc: str
) -> tuple[str, str]:
    """Rename one ONU via the HSGQ web API. Returns (result, detail).

    Steps (proven): base-info -> config (read fec_mode) -> POST with
    fec_mode INVERTED -> verify via base-info. fec_mode not in (0, 1)
    means the ONU is effectively offline/unreadable -> FAILED-bad-fec
    (safety rule 2's enforcement at the device level).
    """
    _st, jb, _ = web.call(
        "GET", "/onumgmt?form=base-info&port_id=%d&onu_id=%d" % (port, onu),
        timeout=20,
    )
    d0 = jb.get("data", {}) if isinstance(jb.get("data"), dict) else {}
    # Polish #14 (4 Des 2026): perangkat HSGQ mengembalikan nama yang
    # mengandung apostrof sebagai entitas HTML (mis. "D&#039;LAUNDRY" untuk
    # "D'LAUNDRY" — terbukti 3 baris di DB). Tanpa unescape, perbandingan
    # ini selalu gagal untuk nama seperti itu (FAILED-verify palsu /
    # rename berulang yang tidak perlu). Bandingkan setelah decode.
    if html.unescape(str(d0.get("onu_name") or "")) == target_name and html.unescape(str(d0.get("onu_desc") or "")) == target_desc:
        return "skipped-already-correct", ""
    _st2, jc, _ = web.call(
        "GET", "/onumgmt?form=config&port_id=%d&onu_id=%d" % (port, onu),
        timeout=20,
    )
    c0 = jc.get("data", {}) if isinstance(jc.get("data"), dict) else {}
    fec = c0.get("fec_mode")
    if fec not in (0, 1):
        return "FAILED-bad-fec", "fec_mode=%r" % (fec,)
    fec_send = 0 if fec == 1 else 1
    body = {
        "method": "set",
        "param": {
            "port_id": port,
            "onu_id": onu,
            "flags": 8,
            "fec_mode": fec_send,
            "onu_name": target_name,
            "onu_desc": target_desc,
        },
    }
    _st3, j3, _ = web.call("POST", "/onumgmt?form=config", body, timeout=60)
    if j3.get("code") != 1:
        return "FAILED-post", "resp %s" % (str(j3)[:200],)
    _st4, jb2, _ = web.call(
        "GET", "/onumgmt?form=base-info&port_id=%d&onu_id=%d" % (port, onu),
        timeout=20,
    )
    d2 = jb2.get("data", {}) if isinstance(jb2.get("data"), dict) else {}
    # Polish #14: decode entitas HTML dari jawaban perangkat (lihat atas).
    if html.unescape(str(d2.get("onu_name") or "")) == target_name and html.unescape(str(d2.get("onu_desc") or "")) == target_desc:
        return "renamed", ""
    return (
        "FAILED-verify",
        "after onu_name=%r onu_desc=%r" % (d2.get("onu_name"), d2.get("onu_desc")),
    )


def save_hsgq(web: HsgqWeb) -> tuple[int | None, str]:
    """Persist HSGQ names: single GET /system_save. Returns (code, message).

    code 1 = saved. code 1013 = seg-fail file block: DO NOT retry, DO NOT
    reboot, escalate to HSGQ support (see SKILL.md).
    """
    _st, js, _ = web.call("GET", "/system_save", allow_relogin=True, timeout=60)
    code = js.get("code") if isinstance(js, dict) else None
    msg = js.get("message", "") if isinstance(js, dict) else ""
    return code, str(msg)


# ---------------------------------------------------------------------------
# HIOSO web API client (proven by hioso-rename-test.py, 30 Nov 2026)
# ---------------------------------------------------------------------------


class HiosoWeb:
    """HIOSO web API session: Basic Auth + form-urlencoded goform calls.

    Stateless (Basic Auth sent preemptively on every request, no cookies
    or session). One instance per OLT per batch. Proven by the rename
    test: POST /goform/setOnu renames one ONU, GET
    /goform/saveConfiguration?savecfg= saves once per batch.
    """

    def __init__(self, host: str, port: int, user: str, pw: str):
        self.base = "http://%s:%d" % (host, port)
        self.host = host
        self.port = port
        self.user = user
        self.pw = pw
        token = base64.b64encode(("%s:%s" % (user, pw)).encode()).decode()
        self._auth = {"Authorization": "Basic " + token}

    def _req(
        self, path: str, method: str = "GET", body: dict | None = None,
        headers: dict | None = None, timeout: int = 30,
    ) -> tuple[int | None, str, str]:
        """One request; returns (status, final_url, body_text).

        Never logs or returns credentials.
        """
        hdrs = dict(self._auth)
        if headers:
            hdrs.update(headers)
        data = None
        if body is not None:
            data = urllib.parse.urlencode(body).encode()
            hdrs.setdefault(
                "Content-Type", "application/x-www-form-urlencoded"
            )
        req = urllib.request.Request(
            self.base + path, data=data, headers=hdrs, method=method
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return (
                    resp.status,
                    resp.geturl(),
                    resp.read().decode("utf-8", "replace"),
                )
        except urllib.error.HTTPError as e:
            return (
                e.code,
                e.geturl(),
                e.read().decode("utf-8", "replace"),
            )
        except Exception as e:  # noqa: BLE001 — connection errors are data
            return None, "", "ERROR %s: %s" % (type(e).__name__, e)

    def get_onu_names(self) -> tuple[dict, str | None]:
        """GET onuAllPonOnuList.asp -> {(port, onu): name} + error.

        Parses the 22-field onutable array (Name is field [1], Id is
        field [0] like "0/3:1"). This is the same page the collector
        reads, so verifying against it verifies what JOGO-MON will see.
        """
        status, _url, raw = self._req("/onuAllPonOnuList.asp", timeout=30)
        if status != 200:
            return {}, "onuAll fetch failed: HTTP %s" % status
        m = re.search(
            r"var\s+onutable\s*=\s*new Array\((.*?)\);\s*$", raw, re.S | re.M
        )
        if not m:
            m = re.search(r"var\s+onutable\s*=\s*new Array\((.*)\);", raw, re.S)
        if not m:
            return {}, "onutable array not found in page"
        toks = re.findall(r"'([^']*)'", m.group(1))
        out: dict[tuple[int, int], str] = {}
        for i in range(0, len(toks) - 21, 22):
            mm = re.match(r"(\d+)/(\d+):(\d+)", toks[i])
            if mm:
                # Polish #14 (4 Des 2026): halaman .asp ini HTML — nama yang
                # mengandung apostrof dikembalikan sebagai entitas
                # (mis. "FINA NI&#039;..."). Tanpa unescape, perbandingan
                # verify di rename_hioso selalu gagal untuk nama seperti itu
                # (FAILED-verify palsu) dan nama berentitas bisa lolos ke
                # tampilan. Decode di sini, sekali, di sumbernya.
                out[(int(mm.group(2)), int(mm.group(3)))] = html.unescape(toks[i + 1])
        return out, None


def fetch_wan_macs_hioso(hioso: HiosoWeb) -> tuple[dict, str | None]:
    """HIOSO FDB (oltMacFdb.asp) -> {(port, onu): [learned MACs]}.

    The FDB is the learned-MAC table — the HIOSO equivalent of HSGQ's
    /pon_mac_table. Rows are 5 fields: ObjectId (``ONU_<pon>:<onu>`` or
    ``NNI_<pon>``), LearnType (0=Dynamic), Vid, Aging, MacAddress. NNI
    (uplink) rows are excluded. Proven 30 Nov 2026: 25/30 ONUs have FDB
    entries; 19/25 learned MACs match live PPPoE caller-ids; T1 19/0
    (LCI trusted). An ONU with no FDB entry (MAC aged out, or offline)
    is simply absent — the poller skips it that cycle.
    """
    status, _url, raw = hioso._req("/oltMacFdb.asp", timeout=30)
    if status != 200:
        return {}, "FDB fetch failed: HTTP %s" % status
    m = re.search(
        r"var\s+olt_fdb\s*=\s*new Array\((.*?)\);\s*$", raw, re.S | re.M
    )
    if not m:
        m = re.search(r"var\s+olt_fdb\s*=\s*new Array\((.*)\);", raw, re.S)
    if not m:
        return {}, "olt_fdb array not found in page"
    toks = re.findall(r"'([^']*)'", m.group(1))
    out: dict[tuple[int, int], list[str]] = {}
    for i in range(0, len(toks) - 4, 5):
        obj = toks[i]
        mac = toks[i + 4]
        if obj.startswith("NNI_"):
            continue
        mm = re.match(r"ONU_(\d+)/(\d+):(\d+)", obj)
        if not mm:
            continue
        if not MAC_RE.match(mac):
            continue
        out.setdefault((int(mm.group(2)), int(mm.group(3))), []).append(mac)
    if not out:
        return {}, "FDB empty (no ONU entries)"
    return out, None


def rename_hioso(
    hioso: HiosoWeb, slot: int, port: int, onu: int, target_name: str
) -> tuple[str, str]:
    """Rename one ONU via POST /goform/setOnu. Returns (result, detail).

    Steps (proven by hioso-rename-test.py): pre-check via the ONU list
    (already-correct -> skipped) -> POST setOnu (onuId, onuName,
    onuOperation=nonOp — nonOp is MANDATORY; other values are reboot /
    factory / activate / deactivate) -> verify via re-GET of the ONU
    list (Name field [1] == target). A successful POST returns HTTP 200
    with a redirect to message.asp?msg=21 ("Configure Success!").
    """
    onu_id = "%d/%d:%d" % (slot, port, onu)
    pon = "%d/%d" % (slot, port)
    names, err = hioso.get_onu_names()
    if err:
        return "FAILED-verify", "list fetch failed: %s" % err
    if names.get((port, onu)) == target_name:
        return "skipped-already-correct", ""
    status, _url, _body = hioso._req(
        "/goform/setOnu",
        method="POST",
        body={
            "onuId": onu_id,
            "onuName": target_name,
            "onuOperation": "nonOp",
        },
        headers={
            "Referer": "%s/onuConfig.asp?onuno=%s&oltponno=%s"
            % (hioso.base, onu_id, pon)
        },
        timeout=30,
    )
    if status != 200:
        return "FAILED-post", "HTTP %s" % status
    names2, err2 = hioso.get_onu_names()
    if err2:
        return "FAILED-verify", "list fetch failed after POST: %s" % err2
    if names2.get((port, onu)) == target_name:
        return "renamed", ""
    return "FAILED-verify", "after Name=%r" % (names2.get((port, onu)),)


def save_hioso(hioso: HiosoWeb) -> tuple[int | None, str]:
    """Persist HIOSO names: single GET /goform/saveConfiguration?savecfg=.

    Returns (code, message). code 21 = "Configure Success!" (saved).
    Anything else = save failed -> the OLT is auto-disabled (rule 6).
    """
    status, url, body = hioso._req(
        "/goform/saveConfiguration?savecfg=", timeout=60
    )
    if status != 200:
        return None, "HTTP %s" % status
    if "msg=21" in url or "Configure Success" in body:
        return 21, "Configure Success!"
    return None, "no msg=21 in save response (url=%s)" % url


class Jl04l3Ssh:
    """JL04-L3 CLI over SSH (paramiko invoke_shell), one session per OLT.

    Proven by ngabean_batch_fase1.py: login is inconsistent — sometimes
    "Login:" (interactive), sometimes straight on the ``>`` prompt.
    """

    def __init__(self, host: str, user: str, pw: str):
        self.host = host
        self.user = user
        self.pw = pw
        self.client: paramiko.SSHClient | None = None
        self.ch = None
        self.buf = b""

    def connect(self) -> None:
        c = paramiko.SSHClient()
        c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        conn_kw: dict[str, Any] = {
            "username": self.user,
            "timeout": 15,
            "look_for_keys": False,
            "allow_agent": False,
        }
        conn_kw["password"] = self.pw
        c.connect(self.host, port=22, **conn_kw)
        self.client = c
        ch = c.invoke_shell(width=512, height=2000)
        ch.settimeout(20)
        self.ch = ch
        idx, _ = self._expect_any([b"Login:", b">"], 25)
        if idx is None:
            raise RuntimeError("no Login: prompt and no shell prompt")
        if idx == 0:
            self._send(self.user)
            if self._expect(b"Password:", 15) is None:
                raise RuntimeError("no Password: prompt after username")
            self._send(self.pw)
            if self._expect(b">", 20) is None:
                raise RuntimeError("login failed (no > prompt after password)")
        self._send("enable")
        b = self._expect(b"Password:", 15)
        if b is not None:
            self._send(self.pw)
            b = self._expect(b"#", 15)
        else:
            b = self._expect(b"#", 10)
        if b is None:
            raise RuntimeError("enable failed")
        self._send("configure terminal")
        if self._expect(b"(config)#", 15) is None:
            raise RuntimeError("configure terminal failed")

    def _send(self, line: str) -> None:
        # JL04-L3 needs CR-only line endings (CRLF fails at login).
        self.ch.send((line + "\r").encode())

    def _expect(self, needle: bytes, timeout: float = 15) -> bytes | None:
        end = time.time() + timeout
        while time.time() < end:
            if needle in self.buf:
                b, self.buf = self.buf, b""
                return b
            try:
                d = self.ch.recv(65536)
            except Exception:
                d = b""
            if d:
                self.buf += d
            else:
                time.sleep(0.2)
        return None

    def _expect_any(
        self, needles: list[bytes], timeout: float = 20
    ) -> tuple[int | None, bytes | None]:
        end = time.time() + timeout
        while time.time() < end:
            for i, n in enumerate(needles):
                if n in self.buf:
                    b, self.buf = self.buf, b""
                    return i, b
            try:
                d = self.ch.recv(65536)
            except Exception:
                d = b""
            if d:
                self.buf += d
            else:
                time.sleep(0.2)
        return None, None

    def _read_idle(self, idle: float = 2.0, deadline: float = 60.0) -> str:
        out = b""
        end = time.time() + deadline
        last = time.time()
        while time.time() < end:
            try:
                d = self.ch.recv(65536)
            except Exception:
                d = b""
            if d:
                out += d
                last = time.time()
                if b"--More--" in d:
                    self.ch.send(b" ")
            else:
                if time.time() - last > idle:
                    break
                time.sleep(0.2)
        if self.buf:
            out += self.buf
            self.buf = b""
        return clean_cli_output(out)

    def rename(self, port: int, onu: int, target_name: str) -> tuple[str, str]:
        """``onu <id> description <name>`` under ``interface epon 0/<port>``."""
        self._send("interface epon 0/%d" % port)
        self._read_idle(2, 20)
        self._send("onu %d description %s" % (onu, target_name))
        out = self._read_idle(1.5, 15)
        self._send("exit")
        self._read_idle(1.5, 10)
        if re.search(r"(?m)^\s*%\s", out) or "Invalid" in out or "Unknown command" in out:
            return "FAILED", out[-200:].replace("\n", " | ")
        return "renamed", ""

    def auth_info(self) -> dict[tuple[int, int], str]:
        """``show onu auth-info all`` -> {(port, onu): description}."""
        self._send("show onu auth-info all")
        txt = self._read_idle(3, 90)
        out: dict[tuple[int, int], str] = {}
        for line in txt.splitlines():
            m = re.match(r"\s*EPON0/(\d+):(\d+)\s+", line)
            if not m:
                continue
            parts = re.split(r"\s{2,}", line.strip())
            if len(parts) >= 6:
                out[(int(m.group(1)), int(m.group(2)))] = parts[5].strip()
        return out

    def save(self) -> tuple[bool, str]:
        """``write memory``. Returns (ok, tail)."""
        self._send("write memory")
        out = self._read_idle(3, 30)
        ok = "Configuration saved" in out
        return ok, out[-300:]

    def close(self) -> None:
        try:
            if self.ch is not None:
                self.ch.close()
            if self.client is not None:
                self.client.close()
        except Exception:
            pass


class Jl04l3Telnet:
    """JL04-L3 CLI over Telnet (raw socket, IAC-stripped), one session per OLT.

    Proven by klaten42_batch_rename.py (Wanglu .42, V1600D-MINI — no SSH
    at all). Telnet uses CRLF line endings.
    """

    def __init__(self, host: str, user: str, pw: str, port: int = 23):
        self.host = host
        self.user = user
        self.pw = pw
        self.port = port
        self.sock: socket.socket | None = None
        self.buf = b""

    @staticmethod
    def _strip_iac(data: bytes) -> bytes:
        out = bytearray()
        i = 0
        while i < len(data):
            b = data[i]
            if b == 0xFF:  # IAC: skip it + the next 1-2 bytes
                if i + 1 < len(data) and data[i + 1] in (251, 252, 253, 254):
                    i += 3
                elif i + 1 < len(data) and data[i + 1] == 250:
                    # subnegotiation: skip until IAC SE
                    j = data.find(b"\xff\xf0", i + 2)
                    i = len(data) if j < 0 else j + 2
                else:
                    i += 2
                continue
            out.append(b)
            i += 1
        return bytes(out)

    def connect(self) -> None:
        s = socket.create_connection((self.host, self.port), timeout=15)
        s.settimeout(20)
        self.sock = s
        if self._expect([b"Login:"], 10) is None:
            raise RuntimeError("no Login: prompt on Telnet")
        self._send(self.user)
        if self._expect([b"Password:"], 10) is None:
            raise RuntimeError("no Password: prompt after username")
        self._send(self.pw)
        if self._expect([b">"], 10) is None:
            raise RuntimeError("Telnet login failed (no > prompt)")
        self._send("enable")
        out = self._read_idle(2, 10)
        if "password:" in out.lower():
            self._send(self.pw)
            self._read_idle(2, 10)
        self._send("configure terminal")
        self._read_idle(2, 10)
        for cmd in ("terminal length 0", "screen-length 0 temporary", "no page"):
            self._send(cmd)
            self._read_idle(1, 8)

    def _send(self, line: str) -> None:
        assert self.sock is not None
        self.sock.sendall((line + "\r\n").encode())

    def _expect(self, needles: list[bytes], timeout: float = 10) -> bytes | None:
        end = time.time() + timeout
        while time.time() < end:
            low = self.buf.lower()
            for n in needles:
                if n.lower() in low:
                    b, self.buf = self.buf, b""
                    return b
            try:
                d = self.sock.recv(65536) if self.sock else b""
            except Exception:
                d = b""
            if d:
                self.buf += self._strip_iac(d)
            else:
                time.sleep(0.2)
        return None

    def _read_idle(self, idle: float = 2.0, deadline: float = 30.0) -> str:
        out = b""
        end = time.time() + deadline
        last = time.time()
        while time.time() < end:
            try:
                d = self.sock.recv(65536) if self.sock else b""
            except Exception:
                d = b""
            if d:
                d = self._strip_iac(d)
                out += d
                last = time.time()
                if b"--More--" in d:
                    self.sock.sendall(b" ")
            else:
                if time.time() - last > idle:
                    break
                time.sleep(0.2)
        if self.buf:
            out += self.buf
            self.buf = b""
        return clean_cli_output(out)

    def rename(self, port: int, onu: int, target_name: str) -> tuple[str, str]:
        self._send("interface epon 0/%d" % port)
        self._read_idle(1, 8)
        self._send("onu %d description %s" % (onu, target_name))
        out = self._read_idle(2, 15)
        self._send("exit")
        self._read_idle(1, 8)
        bad = (
            "unknown command" in out.lower()
            or "invalid" in out.lower()
            or "error" in out.lower()
        )
        if bad:
            return "FAILED", out[-200:].replace("\n", " | ")
        return "renamed", ""

    def auth_info(self) -> dict[tuple[int, int], str]:
        self._send("show onu auth-info all")
        txt = self._read_idle(3, 30)
        out: dict[tuple[int, int], str] = {}
        for line in txt.splitlines():
            m = re.match(r"\s*EPON0/(\d+):(\d+)\s+", line)
            if not m:
                continue
            parts = re.split(r"\s{2,}", line.strip())
            if len(parts) >= 6:
                out[(int(m.group(1)), int(m.group(2)))] = parts[5].strip()
        return out

    def save(self) -> tuple[bool, str]:
        self._send("write memory")
        out = self._read_idle(3, 30)
        ok = "Configuration saved" in out
        return ok, out[-300:]

    def close(self) -> None:
        try:
            if self.sock is not None:
                self.sock.close()
        except Exception:
            pass

# ---------------------------------------------------------------------------
# State (save-broken OLTs) + the main cycle
# ---------------------------------------------------------------------------


def _load_state(state_path: str) -> dict:
    try:
        with open(state_path) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_state(state_path: str, state: dict) -> None:
    try:
        state["updated_at"] = datetime.now(timezone.utc).isoformat()
        with open(state_path, "w") as f:
            json.dump(state, f, indent=1)
    except Exception as e:  # noqa: BLE001 — state loss is logged, not fatal
        logger.warning("auto-naming: cannot write state file %s: %s", state_path, e)


# Audit trail: candidate status -> audit `source` value.
_AUDIT_SOURCE_MAP = {
    "candidate": "pppoe",
    "candidate-lci": "lci",
    "candidate-static": "static-ip",
}


async def _log_audit_rows(rows: list[dict]) -> None:
    """Insert auto-naming audit rows (best-effort; NEVER raises).

    The audit trail must never break a rename/save or a cycle: any DB
    failure is logged as a warning and swallowed. Rows carry the cycle
    start, OLT identity (denormalized name/IP), PON/ONU, old -> new name,
    source, status, save result, and an optional error. The caller passes
    ``cycle_started_at`` as a datetime and ``olt_id`` as str/UUID.
    """
    if not rows:
        return
    try:
        async with async_session() as db:
            for r in rows:
                db.add(
                    AutoNamingAudit(
                        tenant_id=get_tenant_context() or DEFAULT_TENANT_ID,
                        cycle_started_at=r["cycle_started_at"],
                        olt_id=(
                            uuid.UUID(r["olt_id"])
                            if isinstance(r["olt_id"], str)
                            else r["olt_id"]
                        ),
                        olt_name=r["olt_name"],
                        olt_ip=r["olt_ip"],
                        pon_label=r["pon_label"],
                        onu_id=str(r["onu_id"]),
                        onu_serial=r.get("onu_serial"),
                        old_name=r.get("old_name"),
                        new_name=r["new_name"],
                        source=r["source"],
                        status=r["status"],
                        save_ok=r.get("save_ok"),
                        save_code=r.get("save_code"),
                        error=r.get("error"),
                        reconstructed=bool(r.get("reconstructed", False)),
                    )
                )
            await db.commit()
    except Exception as e:  # noqa: BLE001 — audit must never break the cycle
        logger.warning("auto-naming: audit insert failed (best-effort): %s", e)


async def _load_olts() -> list[dict]:
    """All OLT rows (id, name, vendor, firmware, ip, creds) — one query."""
    async with async_session() as db:
        rows = (await db.execute(select(OLT).where(OLT.tenant_id == (get_tenant_context() or DEFAULT_TENANT_ID)))).scalars().all()
        out = []
        for o in rows:
            out.append(
                {
                    "id": str(o.id),
                    "name": o.name,
                    "vendor": o.vendor,
                    "firmware": o.firmware or "",
                    "ip_address": o.ip_address,
                    "group": o.group,
                    "ssh_enabled": bool(o.ssh_enabled),
                    "telnet_enabled": bool(o.telnet_enabled),
                    "ssh_username": o.ssh_username or "",
                    "ssh_password": decrypt(o.ssh_password),
                    "web_username": o.web_username or "",
                    "web_password": decrypt(o.web_password) if o.web_password else "",
                    "web_port": o.web_port or 80,
                }
            )
        return out


async def _load_db_onus(olt_id: str) -> list[dict]:
    """DB ONU rows for one OLT: [{slot, port, onu_id, serial_number, name, status}]."""
    async with async_session() as db:
        pons = (
            await db.execute(select(PON).where(PON.olt_id == olt_id, PON.tenant_id == (get_tenant_context() or DEFAULT_TENANT_ID)))
        ).scalars().all()
        rows: list[dict] = []
        for p in pons:
            onus = (
                await db.execute(select(ONU).where(ONU.pon_id == p.id, ONU.tenant_id == (get_tenant_context() or DEFAULT_TENANT_ID)))
            ).scalars().all()
            for n in onus:
                rows.append(
                    {
                        "slot": p.slot,
                        "port": p.port,
                        "onu_id": n.onu_id,
                        "serial_number": n.serial_number,
                        "name": n.name,
                        "status": status_str(n.status),
                    }
                )
        return rows


def _fetch_wan_macs_for_olt(
    olt: dict, web: HsgqWeb | None
) -> tuple[dict, str | None, str]:
    """Pick the WAN MAC source for this OLT. Returns (mapping, error, source).

    source: "web" | "cli" | "macinfo" | "regmac+5" | "fdb".
    """
    fw = olt["firmware"]
    ip = olt["ip_address"]
    if is_hioso(fw, olt["vendor"]):
        hioso = HiosoWeb(
            ip, olt.get("web_port") or 8863,
            olt["web_username"], olt["web_password"],
        )
        mapping, err = fetch_wan_macs_hioso(hioso)
        return mapping, err, "fdb"
    if is_jl04l3(fw, olt["vendor"]):
        mapping, err = fetch_wan_macs_jl04l3(
            ip, olt["ssh_username"], olt["ssh_password"]
        )
        return mapping, err, "macinfo"
    # HSGQ: web table first; CLI fallback when it is empty/absent
    # (genuinely absent on V3.5.9ID / XE04ID V3.5.3ID / E04R V3.2.0C,
    # or transiently empty after a re-login). web may be None when the
    # caller fell back to CLI-only (web login failed) — then go
    # straight to the CLI.
    if web is not None:
        mapping, err = fetch_wan_macs_hsgq_web(web)
        if mapping:
            return mapping, None, "web"
    else:
        err = "web session unavailable (login failed)"
    mapping2, err2 = fetch_wan_macs_hsgq_cli(
        ip, olt["ssh_username"], olt["ssh_password"]
    )
    if mapping2:
        return mapping2, None, "cli"
    return {}, err2 or err or "no WAN MACs from web or CLI", "cli"


async def run_auto_naming_cycle(
    dry_run: bool = True,
    only_hosts: list[str] | None = None,
    max_per_olt: int | None = None,
    settings: AutoNamingSettings | None = None,
    tenant_id: uuid.UUID = DEFAULT_TENANT_ID,
) -> dict:
    with tenant_context(tenant_id):
        return await _run_auto_naming_cycle_tenant(
            dry_run=dry_run,
            only_hosts=only_hosts,
            max_per_olt=max_per_olt,
            settings=settings,
            tenant_id=tenant_id,
        )


async def _run_auto_naming_cycle_tenant(
    dry_run: bool = True,
    only_hosts: list[str] | None = None,
    max_per_olt: int | None = None,
    settings: AutoNamingSettings | None = None,
    tenant_id: uuid.UUID = DEFAULT_TENANT_ID,
) -> dict:
    """Run one auto-naming cycle across all OLTs. Returns a summary dict.

    dry_run=True (default): matching only — NO renames, NO saves, NO
    writes to any OLT. Reports what WOULD be renamed.
    dry_run=False: live renames + one save per OLT. Refused unless
    ``AUTO_NAMING_ENABLED=true`` (safety: the poller is opt-in).
    only_hosts: restrict to these OLT IPs (for testing / pilots).
    """
    cfg = settings or get_settings()
    limit = max_per_olt if max_per_olt is not None else cfg.max_per_olt
    started = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())
    # Datetime twin of `started` — used as cycle_started_at on audit rows.
    started_dt = datetime.now(timezone.utc)
    logger.info(
        "auto-naming cycle start dry_run=%s max_per_olt=%d", dry_run, limit
    )
    if not dry_run and not cfg.enabled:
        return {
            "started_at": started,
            "dry_run": False,
            "enabled": False,
            "error": (
                "AUTO_NAMING_ENABLED is not true — live renames refused. "
                "Set AUTO_NAMING_ENABLED=true to enable, or run dry_run=True."
            ),
            "olts": [],
        }

    if tenant_id != DEFAULT_TENANT_ID:
        # Belum ada snapshot PPPoE per tenant: jangan pakai snapshot
        # Joglonet, jangan sentuh device tenant ini. Skip aman.
        logger.info(
            "auto-naming tenant %s di-skip: belum ada snapshot PPPoE "
            "per tenant", tenant_id,
        )
        return {
            "started_at": started,
            "dry_run": dry_run,
            "enabled": cfg.enabled,
            "skipped": "no-pppoe-snapshot",
            "tenant_id": str(tenant_id),
            "olts": [],
            "totals": {},
        }
    state = _load_state(cfg.state_path)
    save_broken: set[str] = set(state.get("save_broken_ips", []))
    cache: dict = {}
    try:
        with open(cfg.cache_path) as f:
            cache = json.load(f)
        if not isinstance(cache, dict):
            cache = {}
    except Exception:
        cache = {}
    cache_before = len(cache)

    olts = await _load_olts()
    olts.sort(key=lambda o: o["ip_address"])
    summary: dict[str, Any] = {
        "started_at": started,
        "dry_run": dry_run,
        "enabled": cfg.enabled,
        "max_per_olt": limit,
        "olts": [],
    }
    totals = Counter()

    for olt in olts:
        ip = olt["ip_address"]
        name = olt["name"]
        entry: dict[str, Any] = {
            "ip": ip,
            "name": name,
            "vendor": olt["vendor"],
            "firmware": olt["firmware"],
        }
        if only_hosts is not None and ip not in only_hosts:
            entry["action"] = "skipped-not-in-only_hosts"
            summary["olts"].append(entry)
            continue
        # SAFETY rule 5: Sraten excluded entirely.
        if tenant_id == DEFAULT_TENANT_ID and (ip == SRATEN_IP or name == SRATEN_NAME):
            entry["action"] = "excluded-sraten"
            entry["reason"] = (
                "save broken (code 1013 seg-fail), saved config EMPTY — "
                "never rename, never save"
            )
            logger.warning("auto-naming: %s (%s) EXCLUDED (Sraten)", ip, name)
            summary["olts"].append(entry)
            totals["excluded-sraten"] += 1
            continue
        if ip in cfg.exclude_ips:
            entry["action"] = "excluded-env"
            summary["olts"].append(entry)
            totals["excluded-env"] += 1
            continue
        if ip in save_broken:
            entry["action"] = "excluded-save-broken"
            entry["reason"] = "a previous save failed on this OLT; auto-naming disabled until cleared"
            logger.warning("auto-naming: %s (%s) EXCLUDED (save-broken)", ip, name)
            summary["olts"].append(entry)
            totals["excluded-save-broken"] += 1
            continue
        fw = olt["firmware"]
        if any(s in fw for s in SKIP_FIRMWARE_SUBSTRINGS) or olt["vendor"] in SKIP_VENDORS:
            entry["action"] = "skipped-no-wan-mac"
            entry["reason"] = (
                "no WAN MAC anywhere in this vendor's API "
                "(G02ID CLI cannot rename; C-Data API has no WAN MAC)"
            )
            logger.info("auto-naming: %s (%s) SKIPPED (no WAN MAC)", ip, name)
            summary["olts"].append(entry)
            totals["skipped-no-wan-mac"] += 1
            continue

        region = region_for_ip(ip)
        if region is None:
            entry["action"] = "error"
            entry["error"] = "no PPPoE region mapping for IP %s" % ip
            summary["olts"].append(entry)
            totals["error"] += 1
            continue
        region_name, snapshot_file, _router = region

        # DB ONUs (live read; may lag one polling cycle — noted, not fatal).
        try:
            db_rows = await _load_db_onus(olt["id"])
        except Exception as e:  # noqa: BLE001
            entry["action"] = "error"
            entry["error"] = "DB read failed: %s: %s" % (type(e).__name__, e)
            summary["olts"].append(entry)
            totals["error"] += 1
            continue
        entry["db_onus"] = len(db_rows)

        # PPPoE snapshot (fail closed on missing/stale).
        ppp, ppp_err = load_ppp_snapshot(
            cfg.ppp_dir, snapshot_file, cfg.ppp_max_age_seconds
        )
        if ppp is None:
            entry["action"] = "error"
            entry["error"] = ppp_err
            logger.warning("auto-naming: %s (%s) SKIP: %s", ip, name, ppp_err)
            summary["olts"].append(entry)
            totals["error"] += 1
            continue

        if ip == NGAWEN_IP:
            platform = "ngawen"
        elif is_hioso(fw, olt["vendor"]):
            platform = "hioso"
        elif is_jl04l3(fw, olt["vendor"]):
            platform = "jl04l3"
        else:
            platform = "hsgq"
        entry["platform"] = platform

        # WAN MACs (read-only fetches from the OLT).
        web: HsgqWeb | None = None
        if ip == JL04L3_MINI_IP:
            wan_macs = wan_macs_from_regmac_plus5(db_rows)
            wan_source = "regmac+5"
            wan_err = None if wan_macs else "regmac+5: 0 MACs from DB serial_numbers"
        elif platform in ("hsgq", "ngawen"):
            web = HsgqWeb(ip, [("db-row", olt["ssh_username"], olt["ssh_password"])])
            if web.login():
                wan_macs, wan_err, wan_source = _fetch_wan_macs_for_olt(olt, web)
            else:
                # Web login failed: fall back to CLI for MATCHING (the
                # dry-run still works). Live rename needs the web session,
                # so it will be cleanly skipped for this OLT.
                wan_macs, wan_err = fetch_wan_macs_hsgq_cli(
                    ip, olt["ssh_username"], olt["ssh_password"]
                )
                wan_source = "cli"
                web = None
                if wan_macs:
                    entry["web_login_failed_but_cli_ok"] = True
                    logger.warning(
                        "auto-naming: %s (%s) web login failed, CLI MACs ok "
                        "(matching only; live rename needs web)",
                        ip, name,
                    )
        else:
            wan_macs, wan_err, wan_source = _fetch_wan_macs_for_olt(olt, web)
        entry["wan_mac_source"] = wan_source
        if not wan_macs:
            entry["action"] = "error"
            entry["error"] = wan_err or "no WAN MACs"
            logger.warning("auto-naming: %s (%s) SKIP: %s", ip, name, wan_err)
            summary["olts"].append(entry)
            totals["error"] += 1
            continue

        # Static-IP snapshots (NON-fatal: a missing/stale static snapshot
        # only disables the static-IP fallback for this region — PPPoE
        # matching proceeds normally).
        static_idx = None
        static_err = None
        _arp, _queues, static_err = load_static_snapshots(
            cfg.ppp_dir, region_name, cfg.ppp_max_age_seconds
        )
        if _arp is not None and _queues is not None:
            static_idx = build_static_indexes(_arp, _queues)
        else:
            logger.warning(
                "auto-naming: %s (%s) static-IP fallback OFF: %s",
                ip, name, static_err,
            )
        entry["static_available"] = static_idx is not None
        if static_err:
            entry["static_error"] = static_err

        comp = compute_matches(
            ip, name, wan_macs, db_rows,
            ppp["secrets"], ppp["active"], cache, platform,
            static_idx=static_idx,
        )
        entry["t1"] = comp["t1"]
        entry["lci"] = comp["lci"]
        entry["static"] = comp["static"]
        if static_idx is not None:
            entry["static_index"] = {
                k: static_idx[k] for k in (
                    "arp_with_mac", "arp_no_mac", "queues_total",
                    "queues_usable", "queues_skipped_disabled",
                    "queues_skipped_bypass", "queues_skipped_target",
                    "queues_skipped_empty_name", "ip_multi_queue",
                    "mac_multi_ip",
                )
            }
        entry["classification"] = comp["classification"]
        entry["candidates"] = comp["candidates"]

        eligible = poller_eligible(comp["results"])
        # Per-ONU skip reasons for the report (placeholder+online filter).
        skipped = Counter()
        for r in comp["results"]:
            if r["status"] in ("candidate", "candidate-lci", "candidate-static"):
                if not is_placeholder(r.get("db_name")):
                    skipped["already-named"] += 1
                elif r.get("db_status") != "online":
                    skipped["candidate-but-offline"] += 1
        entry["skipped_by_reason"] = dict(skipped)
        entry["eligible"] = len(eligible)
        entry["would_rename"] = [
            {
                "port": r["port_id"],
                "onu": r["onu_id"],
                "db_name": r.get("db_name"),
                "target": r["target_name"],
                "source": r["status"],
            }
            for r in eligible[:limit]
        ]
        entry["eligible_capped"] = max(0, len(eligible) - limit)
        totals["eligible"] += len(eligible)
        totals["would_rename"] += len(entry["would_rename"])
        totals["would_rename_static"] += sum(
            1 for w in entry["would_rename"] if w["source"] == "candidate-static"
        )
        totals["eligible_static"] += sum(
            1 for r in eligible if r["status"] == "candidate-static"
        )

        if dry_run:
            entry["action"] = "dry-run"
            logger.info(
                "auto-naming DRY-RUN %s (%s): eligible=%d would_rename=%d "
                "(static=%d) class=%s t1=%s static=%s",
                ip, name, len(eligible), len(entry["would_rename"]),
                sum(1 for w in entry["would_rename"]
                    if w["source"] == "candidate-static"),
                comp["classification"], comp["t1"], comp["static"],
            )
            summary["olts"].append(entry)
            continue

        # ---- LIVE MODE (only when AUTO_NAMING_ENABLED=true) ----
        entry["action"] = "live"
        targets = eligible[:limit]
        renamed: list[dict] = []
        failed: list[dict] = []
        skipped_correct = 0
        consec_fail = 0
        stopped_early = False
        jl_session = None
        # Full context per rename attempt, for the audit trail (written
        # after the save, so the save result can be attached to each row).
        audit_outcomes: list[dict] = []
        try:
            if platform in ("hsgq", "ngawen"):
                if web is None:
                    entry["live_skipped"] = (
                        "web login failed (CLI MACs only) — "
                        "live rename needs the web session"
                    )
                    logger.warning(
                        "auto-naming: %s (%s) live rename SKIPPED: %s",
                        ip, name, entry["live_skipped"],
                    )
                    targets = []
                for r in targets:
                    if consec_fail >= 3:
                        stopped_early = True
                        break
                    res, detail = rename_hsgq(
                        web, r["port_id"], r["onu_id"],
                        r["target_name"], r["target_desc"],
                    )
                    audit_outcomes.append(
                        {"rec": r, "result": res, "detail": detail}
                    )
                    if res == "renamed":
                        renamed.append(
                            {"port": r["port_id"], "onu": r["onu_id"],
                             "target": r["target_name"]}
                        )
                        consec_fail = 0
                    elif res == "skipped-already-correct":
                        skipped_correct += 1
                        consec_fail = 0
                    else:
                        failed.append(
                            {"port": r["port_id"], "onu": r["onu_id"],
                             "target": r["target_name"], "result": res,
                             "detail": detail}
                        )
                        consec_fail += 1
                    time.sleep(cfg.pace_seconds)
            elif platform == "hioso":
                # HIOSO: one web session per OLT. Live renames are gated
                # by AUTO_NAMING_HIOSO_ENABLED (separate pilot opt-in) —
                # the dry-run above still shows candidates when gated.
                if not cfg.hioso_enabled:
                    entry["live_skipped"] = (
                        "HIOSO live renames gated "
                        "(AUTO_NAMING_HIOSO_ENABLED not set — "
                        "pilot not approved)"
                    )
                    logger.warning(
                        "auto-naming: %s (%s) live rename SKIPPED: %s",
                        ip, name, entry["live_skipped"],
                    )
                    targets = []
                else:
                    hioso = HiosoWeb(
                        ip, olt.get("web_port") or 8863,
                        olt["web_username"], olt["web_password"],
                    )
                    for r in targets:
                        if consec_fail >= 3:
                            stopped_early = True
                            break
                        res, detail = rename_hioso(
                            hioso, r.get("slot", 0), r["port_id"],
                            r["onu_id"], r["target_name"],
                        )
                        audit_outcomes.append(
                            {"rec": r, "result": res, "detail": detail}
                        )
                        if res == "renamed":
                            renamed.append(
                                {"port": r["port_id"], "onu": r["onu_id"],
                                 "target": r["target_name"]}
                            )
                            consec_fail = 0
                        elif res == "skipped-already-correct":
                            skipped_correct += 1
                            consec_fail = 0
                        else:
                            failed.append(
                                {"port": r["port_id"], "onu": r["onu_id"],
                                 "target": r["target_name"], "result": res,
                                 "detail": detail}
                            )
                            consec_fail += 1
                        time.sleep(cfg.pace_seconds)
            else:
                # JL04-L3: one CLI session per OLT.
                if olt["telnet_enabled"] and not olt["ssh_enabled"]:
                    jl_session = Jl04l3Telnet(
                        ip, olt["ssh_username"], olt["ssh_password"]
                    )
                else:
                    jl_session = Jl04l3Ssh(
                        ip, olt["ssh_username"], olt["ssh_password"]
                    )
                jl_session.connect()
                for r in targets:
                    if consec_fail >= 3:
                        stopped_early = True
                        break
                    res, detail = jl_session.rename(
                        r["port_id"], r["onu_id"], r["target_name"]
                    )
                    audit_outcomes.append(
                        {"rec": r, "result": res, "detail": detail}
                    )
                    if res == "renamed":
                        renamed.append(
                            {"port": r["port_id"], "onu": r["onu_id"],
                             "target": r["target_name"]}
                        )
                        consec_fail = 0
                    else:
                        failed.append(
                            {"port": r["port_id"], "onu": r["onu_id"],
                             "target": r["target_name"], "result": res,
                             "detail": detail}
                        )
                        consec_fail += 1
                    time.sleep(cfg.pace_seconds)
        except Exception as e:  # noqa: BLE001 — one OLT must not kill the cycle
            entry["live_error"] = "%s: %s" % (type(e).__name__, e)
            logger.exception("auto-naming: %s (%s) live error", ip, name)
        finally:
            if jl_session is not None:
                jl_session.close()

        entry["renamed"] = renamed
        entry["failed"] = failed
        entry["skipped_already_correct"] = skipped_correct
        entry["stopped_early"] = stopped_early
        totals["renamed"] += len(renamed)
        totals["failed"] += len(failed)

        # Save ONCE per OLT if >= 1 rename succeeded.
        entry["save"] = None
        if renamed and not stopped_early:
            try:
                if platform in ("hsgq", "ngawen"):
                    assert web is not None
                    code, msg = save_hsgq(web)
                    entry["save"] = {"code": code, "message": msg}
                    if code == 1:
                        entry["save_ok"] = True
                        logger.info(
                            "auto-naming: %s (%s) SAVE OK (code 1, %d renamed)",
                            ip, name, len(renamed),
                        )
                    else:
                        # SAFETY rule 6: save failed -> disable this OLT.
                        entry["save_ok"] = False
                        save_broken.add(ip)
                        logger.error(
                            "auto-naming: %s (%s) SAVE FAILED code=%s msg=%r — "
                            "auto-naming DISABLED for this OLT (no retry). "
                            "Escalate to HSGQ support if code is 1013.",
                            ip, name, code, msg,
                        )
                elif platform == "hioso":
                    # HIOSO: one save per batch (msg 21 = success).
                    hioso2 = HiosoWeb(
                        ip, olt.get("web_port") or 8863,
                        olt["web_username"], olt["web_password"],
                    )
                    code, msg = save_hioso(hioso2)
                    entry["save"] = {"code": code, "message": msg}
                    if code == 21:
                        entry["save_ok"] = True
                        logger.info(
                            "auto-naming: %s (%s) SAVE OK (msg 21, %d renamed)",
                            ip, name, len(renamed),
                        )
                    else:
                        # SAFETY rule 6: save failed -> disable this OLT.
                        entry["save_ok"] = False
                        save_broken.add(ip)
                        logger.error(
                            "auto-naming: %s (%s) SAVE FAILED code=%s msg=%r — "
                            "auto-naming DISABLED for this OLT (no retry).",
                            ip, name, code, msg,
                        )
                else:
                    jl_session2 = None
                    try:
                        if olt["telnet_enabled"] and not olt["ssh_enabled"]:
                            jl_session2 = Jl04l3Telnet(
                                ip, olt["ssh_username"], olt["ssh_password"]
                            )
                        else:
                            jl_session2 = Jl04l3Ssh(
                                ip, olt["ssh_username"], olt["ssh_password"]
                            )
                        jl_session2.connect()
                        ok, tail = jl_session2.save()
                        entry["save"] = {"ok": ok, "tail": tail}
                        entry["save_ok"] = ok
                        if not ok:
                            save_broken.add(ip)
                            logger.error(
                                "auto-naming: %s (%s) WRITE MEMORY FAILED — "
                                "auto-naming DISABLED for this OLT (no retry).",
                                ip, name,
                            )
                    finally:
                        if jl_session2 is not None:
                            jl_session2.close()
            except Exception as e:  # noqa: BLE001
                entry["save"] = {"error": "%s: %s" % (type(e).__name__, e)}
                entry["save_ok"] = False
                save_broken.add(ip)
                logger.error(
                    "auto-naming: %s (%s) SAVE ERROR %s — auto-naming "
                    "DISABLED for this OLT.",
                    ip, name, e,
                )
        elif renamed and stopped_early:
            entry["save"] = {"skipped": "batch stopped early (3 consecutive failures)"}
            logger.warning(
                "auto-naming: %s (%s) save SKIPPED (batch stopped early)",
                ip, name,
            )

        # Audit trail (best-effort): one row per rename attempt, written
        # AFTER the save so the save result can be attached. Dry-run never
        # reaches here (it `continue`s above), so dry-runs log nothing.
        # `skipped-already-correct` is not a rename — no row for it.
        if audit_outcomes:
            _save = entry.get("save") or {}
            _save_ok = entry.get("save_ok")
            _save_code = _save.get("code") if isinstance(_save, dict) else None
            _save_msg = None
            if isinstance(_save, dict):
                _save_msg = _save.get("message") or _save.get("tail")
            _rows: list[dict] = []
            for _ao in audit_outcomes:
                _r = _ao["rec"]
                _res = _ao["result"]
                _det = _ao["detail"]
                if _res == "skipped-already-correct":
                    continue
                if _res == "renamed":
                    if _save_ok is True:
                        _st, _err = "renamed", None
                    elif isinstance(_save, dict) and _save.get("skipped"):
                        _st = "save_failed"
                        _err = "save skipped: %s" % _save["skipped"]
                    else:
                        _st = "save_failed"
                        _err = (
                            ("save failed: %s" % _save_msg)
                            if _save_msg
                            else "save did not succeed"
                        )
                else:
                    _st = "failed"
                    _err = (
                        ("%s: %s" % (_res, _det)) if _det else str(_res)
                    )
                _rows.append(
                    {
                        "cycle_started_at": started_dt,
                        "olt_id": olt["id"],
                        "olt_name": name,
                        "olt_ip": ip,
                        "pon_label": "%s/%s" % (_r.get("slot", 0), _r["port_id"]),
                        "onu_id": _r["onu_id"],
                        "onu_serial": _r.get("serial_number"),
                        "old_name": _r.get("db_name"),
                        "new_name": _r["target_name"],
                        "source": _AUDIT_SOURCE_MAP.get(
                            _r["status"], _r["status"]
                        ),
                        "status": _st,
                        "save_ok": _save_ok,
                        "save_code": _save_code,
                        "error": _err,
                        "reconstructed": False,
                    }
                )
            if _rows:
                await _log_audit_rows(_rows)
                entry["audit_rows"] = len(_rows)
        summary["olts"].append(entry)

    # Persist the extended WAN MAC cache (best-effort, never fatal).
    try:
        with open(cfg.cache_path, "w") as f:
            json.dump(cache, f)
        summary["cache_keys"] = len(cache)
        summary["cache_new_keys"] = len(cache) - cache_before
    except Exception as e:  # noqa: BLE001
        logger.warning("auto-naming: cannot write WAN MAC cache: %s", e)
        summary["cache_keys"] = len(cache)
        summary["cache_new_keys"] = len(cache) - cache_before

    # Persist save-broken state (so a failed OLT stays disabled).
    if save_broken != set(state.get("save_broken_ips", [])):
        state["save_broken_ips"] = sorted(save_broken)
        _save_state(cfg.state_path, state)
    summary["save_broken_ips"] = sorted(save_broken)
    summary["finished_at"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())
    summary["totals"] = dict(totals)
    logger.info(
        "auto-naming cycle done dry_run=%s totals=%s save_broken=%s",
        dry_run, dict(totals), sorted(save_broken),
    )
    return summary


async def main() -> int:
    """CLI: python -m app.services.auto_naming [--live] [--only IP,...]."""
    import argparse

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    ap = argparse.ArgumentParser(description="JOGO-MON ONU auto-naming poller")
    ap.add_argument("--live", action="store_true",
                    help="live renames (needs AUTO_NAMING_ENABLED=true)")
    ap.add_argument("--only", default="",
                    help="comma-separated OLT IPs to process")
    ap.add_argument("--max-per-olt", type=int, default=None)
    ap.add_argument("--tenant-id", default=str(DEFAULT_TENANT_ID))
    ap.add_argument("--report", default="",
                    help="write the JSON summary to this path")
    args = ap.parse_args()
    only = [x.strip() for x in args.only.split(",") if x.strip()] or None
    summary = await run_auto_naming_cycle(
        dry_run=not args.live, only_hosts=only, max_per_olt=args.max_per_olt,
        tenant_id=uuid.UUID(args.tenant_id),
    )
    cfg = get_settings()
    report_path = args.report or os.path.join(
        cfg.report_dir,
        "auto-naming-%s-%s.json"
        % ("live" if args.live else "dry-run",
           time.strftime("%Y%m%d-%H%M%S", time.localtime())),
    )
    try:
        with open(report_path, "w") as f:
            json.dump(summary, f, indent=1, ensure_ascii=False)
        print("report -> %s" % report_path)
    except Exception as e:  # noqa: BLE001
        print("report write FAILED: %s" % e)
    print("=" * 70)
    print("AUTO-NAMING %s  %s" % (
        "LIVE" if args.live else "DRY-RUN", summary.get("started_at", "")))
    print("totals: %s" % summary.get("totals"))
    print("save_broken_ips: %s" % summary.get("save_broken_ips"))
    for e in summary.get("olts", []):
        ip, name = e.get("ip"), e.get("name")
        action = e.get("action")
        if action == "dry-run":
            n_static = sum(
                1 for w in e.get("would_rename", [])
                if w.get("source") == "candidate-static"
            )
            print(
                "%-14s %-32s eligible=%-3d would_rename=%-3d "
                "(static=%-2d) class=%s"
                % (ip, (name or "")[:32], e.get("eligible", 0),
                   len(e.get("would_rename", [])), n_static,
                   e.get("classification"))
            )
        elif action == "live":
            print(
                "%-14s %-32s renamed=%-3d failed=%-3d save=%s"
                % (ip, (name or "")[:32], len(e.get("renamed", [])),
                   len(e.get("failed", [])), e.get("save"))
            )
        else:
            print(
                "%-14s %-32s %s: %s"
                % (ip, (name or "")[:32], action,
                   e.get("reason") or e.get("error") or "")
            )
    return 0


if __name__ == "__main__":
    import asyncio

    raise SystemExit(asyncio.run(main()))
