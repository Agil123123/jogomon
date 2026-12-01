"""Kolektor Web VSOL (V1600D-MINI / V1601E04-DP / JL04-L3 V2.03.xR dkk.).

Read-only, login dulu (POST /action/main.html, sesi IP-keyed — data pages
butuh sesi, GET tanpa login mengembalikan stub redirect login).
Dipakai sebagai FALLBACK web di scheduler — Telnet/SSH (dialek JL04-L3)
tetap yang utama; web hanya jalan kalau Telnet/SSH gagal (aturan break
scheduler yang sudah ada). WAN MAC unik web dipakai poller auto-naming
nanti lewat `VsolWebCollector.fetch_wan_macs()` / `fetch_mac_table()`.
"""

from __future__ import annotations

from app.collector.adapters.vsol.web import VsolWebCollector
from app.collector.base import Collector
from app.models import OLT

__all__ = ["VsolWebCollector", "build_collectors"]


def build_collectors(olt: OLT) -> list[Collector]:
    """Kolektor Web VSOL, atau [] kalau bukan VSOL / web mati.

    Dispatch terutama pada `vendor == "VSOL"` (setelah koreksi DB 1 Des
    2026). Jangan match "V1600D" polos — kode itu juga dipakai hardware
    JL04-L3 lain.
    """
    if olt.web_enabled and (olt.vendor or "").upper() == "VSOL":
        return [VsolWebCollector(olt)]
    return []
